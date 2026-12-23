"""Frozen A07 and bounded joined W08 conservation/restart controls."""
from concurrent.futures import CancelledError
import hashlib
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from atlas_tectonics._validation import TectonicsError
from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics.codecs.storage import ArrayStore,Compression,StoreLimits,StoreError
from tests.fixtures.workflow_store import InterruptingStore
from tests.fixtures.w08_workflow_fixtures import KINDS, NODES, fixture_inputs, make_workflow_fixture
from atlas_tectonics.history.finite_stock_history import PreparedW08Workflow,RegimeInterval,W08ExhaustionError


CASE_PATH = Path(__file__).resolve().parents[2]/'cases/w08_joined_r1.json'
CASE_SHA = '01269a9de5e3c94f7adf04f8aed5e970364af5f8af49889bd733e9f97d4395d4'
LIMITS = StoreLimits(65536,8*1024**2,64*1024**2)


def open_store(path,budget,cls=ArrayStore):
    return cls(Path(path)/'w08.sqlite',limits=LIMITS,compression=Compression(codec='raw',shuffle='none'),budget=budget)


def signature(out):
    return dict(output_id=out.output_id,components=out.inventory.component_mass_kg.tolist(),
        enthalpy=out.inventory.enthalpy_j.tolist(),geometry=[g.geometry_id for g in out.polygons],
        deformation=out.deformation_gradient.tolist(),regional_id=out.regional.view_id)


def mutate_metadata(store,key,mutate):
    row=store._db.execute('SELECT body,digest FROM snapshots WHERE id=?',(key,)).fetchone()
    manifest=json.loads(row[0]);m=manifest['metadata'];mutate(m)
    encode=lambda x:json.dumps(x,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    m['content_id']=hashlib.sha256(encode({k:v for k,v in m.items() if k!='content_id'})).hexdigest()
    body=encode(manifest)
    store._db.execute('UPDATE snapshots SET body=?,digest=? WHERE id=?',(body,hashlib.sha256(body).hexdigest(),key))


class W08WorkflowTests(unittest.TestCase):
    def test_frozen_fixture_and_A07_cessation(self):
        self.assertEqual(hashlib.sha256(CASE_PATH.read_bytes()).hexdigest(),CASE_SHA)
        with make_workflow_fixture(case='A07') as p:
            out=p.run();m=out.inventory.mass_kg
            np.testing.assert_allclose(m[[0,2,3]],[1.5,3,1.5],rtol=0,atol=1e-13)
            np.testing.assert_array_equal(m[[7,8,9]],[10,2,5])
            self.assertEqual(out.descriptor()['event_id'],'event-cessation')

    def test_joined_five_regimes_and_physical_views(self):
        with make_workflow_fixture() as p:
            out=p.run();m=out.inventory.mass_kg
            np.testing.assert_allclose(m[[1,6,7,8,5,4]],[5.5,18.5,8,2,1,1],rtol=0,atol=1e-13)
            np.testing.assert_allclose(out.deformation_gradient,np.broadcast_to([[.8,.5],[0,1]],(8,2,2)),rtol=0,atol=1e-13)
            self.assertAlmostEqual(sum(g.area_m2 for g in out.polygons),80)
            self.assertEqual(out.regional.descriptor()['heat_source_j'],0.)
            self.assertAlmostEqual(sum(out.regional.enthalpy_j.flat),275.)
            self.assertEqual((out.descriptor()['transfer'],out.descriptor()['event_id']),(None,'event-cessation'))
            self.assertEqual(p.statistics()['computed_intervals'],5)
            self.assertIs(p.run(),out)

    def test_partition_and_spatial_invariance(self):
        reference=None
        for n,parts in ((8,1),(16,2),(32,4)):
            with make_workflow_fixture(parcels=n,partitions=parts) as p:
                out=p.run();values=(out.inventory.component_mass_kg,out.inventory.enthalpy_j)
                if reference is None:reference=tuple(a.copy() for a in values)
                for a,b in zip(values,reference, strict=True):np.testing.assert_allclose(a,b,rtol=1e-13,atol=1e-13)
                self.assertAlmostEqual(sum(g.area_m2 for g in out.polygons),80,places=10)

    def test_exact_restart_no_replayed_transfers(self):
        with TemporaryDirectory() as path:
            inv,region,intervals,owner=fixture_inputs()
            # Three heated intervals. The stop falls before the last, which cancels all but what rounding hid.
            schedule=list(intervals[:3])
            for end,heat in ((3.75,[0.,0.,0.,0.,1.,1e-17]),(4.,[0.,0.,0.,0.,.5,1e-17]),(4.5,[0.,0.,0.,0.,-.75,0.])):
                spec=intervals[3].descriptor();spec['end_time_s']=end
                if len(schedule)>3:spec['transition']=None
                spec['magmatism']=dict(spec['magmatism'],heat_w=heat);schedule.append(RegimeInterval(**spec))
            schedule=(*schedule,intervals[4])
            workflow=lambda store=None:PreparedW08Workflow(inv,region,schedule,source_id='joined-fixture',store=store,budget=owner)
            with workflow() as p:expected=signature(p.run())
            with open_store(path,owner) as store:
                with workflow(store) as p:p.run(through=4)
                with workflow(store) as p:
                    out=p.run();self.assertEqual(signature(out),expected)
                    self.assertEqual(p.statistics()['computed_intervals'],2)
                    self.assertEqual(p.statistics()['restored_outputs'],1)
                    self.assertEqual(signature(p.load(6)),expected)
                    entries,running=[],0.
                    for i,interval in enumerate(schedule):
                        record=p.load(i).descriptor();spec=interval.descriptor();transition=spec['transition']
                        self.assertEqual(record['event_id'],None if transition is None else transition['event_id'])
                        self.assertEqual(record['transfer'] is None,spec['retirement'] is None and spec['magmatism'] is None)
                        heat=[] if record['transfer'] is None else record['transfer']['external_heat_j']
                        entries+=heat;running=math.fsum([running,*heat])
                        self.assertEqual(record['cumulative_external_heat_j'],math.fsum(entries))
                        self.assertEqual(record['cumulative_absolute_heat_j'],math.fsum(map(abs,entries)))
                    # Carrying the rounded published total instead would have lost this remainder.
                    self.assertEqual(running,0.);self.assertGreater(math.fsum(entries),0.)

    def test_atomic_interruption_before_and_after_commit(self):
        for after in (False,True):
            with self.subTest(after_commit=after),TemporaryDirectory() as path:
                owner=WorkBudget(128*1024**2)
                with open_store(path,owner,InterruptingStore) as store:
                    with make_workflow_fixture(store=store,budget=owner) as p:
                        first=p.run(through=1)
                        store.after_commit=after;store.fail=not after
                        with self.assertRaises(CancelledError):p.run(through=2)
                        self.assertEqual(p._current.output_id,first.output_id)
                        out=p.run()
                        np.testing.assert_allclose(out.inventory.mass_kg[[0,2,3]],[1.5,3,1.5],rtol=0,atol=1e-13)

    def test_declared_interval_end_is_published_for_inexact_clock_pairs(self):
        # R1: the kernels labelled start+(end-start), one ulp below 0.3, and the
        # workflow refused its own output as 'mid-event'.
        inv, region, intervals, owner = fixture_inputs(case='A07')
        retirement = intervals[0].descriptor()['retirement']
        t0, t1 = 0.020301896609317943, 0.3
        self.assertNotEqual(t0+(t1-t0), t1)
        schedule = (RegimeInterval(t0, 'subduction', 'r1-a', retirement=retirement),
                    RegimeInterval(t1, 'subduction', 'r1-b', retirement=retirement))
        with PreparedW08Workflow(inv, region, schedule, source_id='r1-clock', budget=owner) as plan:
            out = plan.run()
        self.assertEqual(out.inventory.time_s, t1)
        self.assertEqual(out.descriptor()['end_time_s'], t1)

    def test_exhaustion_whose_derived_end_rounds_onto_the_declared_end(self):
        # Verification findings: E-S is one ulp longer than the exhaustion
        # duration, the kernel raises exhaustion, and S+exhaustion rounds to E.
        # The workflow first refused its own exact event, then blocked the rest
        # of the schedule. It now completes the interval, as an exhaustion whose
        # duration equals E-S does, and the declared next interval runs.
        from atlas_tectonics.history.finite_stock_inventory import W08Inventory
        inv0, region, intervals, owner = fixture_inputs(case='A07')
        c = inv0.component_mass_kg
        outcomes = []
        for start, end in ((0.0, 10/3), (1.0, 4.333333333333334)):
            inv = W08Inventory(NODES, KINDS, ('A','B'), c, c.sum(axis=1)*10, formation_time_s=np.full(10,-1.),
                origin_ids=tuple('origin-'+n for n in NODES), source_id='initial-synthetic-stocks',
                enthalpy_source='synthetic-enthalpy', time_s=start, budget=owner)
            first = dict(intervals[0].descriptor()); first['end_time_s'] = end
            second = dict(intervals[1].descriptor()); second['end_time_s'] = 6.
            with PreparedW08Workflow(inv, region, (RegimeInterval(**first), RegimeInterval(**second)),
                                     source_id='exh-ulp', budget=owner) as plan:
                interval = plan.run(through=0)
                self.assertEqual(interval.inventory.time_s, end)
                self.assertFalse(interval.descriptor()['stopped_at_exhaustion'])
                outcomes.append(interval.inventory.mass_kg.tolist())
                self.assertEqual(plan.run().inventory.time_s, 6.)
        self.assertEqual(outcomes[0], outcomes[1])

    def test_partial_history_and_mid_event_refusal(self):
        for mode in ('gap','phase','time','owner'):
            with self.subTest(mode=mode),TemporaryDirectory() as path:
                owner=WorkBudget(128*1024**2)
                with open_store(path,owner) as store:
                    with make_workflow_fixture(store=store,budget=owner) as p:
                        p.run(through=1);key=p.checkpoint_id(1)
                        if mode=='gap':store._db.execute('DELETE FROM snapshots WHERE id=?',(p.checkpoint_id(0),))
                        else:
                            def mutate(m):
                                r=m['receipt']
                                if mode=='phase':r['phase']='mid-event'
                                if mode=='time':r['end_time_s']=1.75
                                if mode=='owner':r['owners']['material']='another-owner'
                            mutate_metadata(store,key,mutate)
                        with self.assertRaises((TectonicsError,StoreError)):p.load(1)

    def test_corrupt_array_and_explicit_stale_checkpoint(self):
        with TemporaryDirectory() as path:
            owner=WorkBudget(128*1024**2)
            with open_store(path,owner) as store:
                with make_workflow_fixture(store=store,budget=owner) as p:
                    p.run(through=0)
                    store._db.execute("UPDATE chunks SET payload=zeroblob(length(payload))")
                    with self.assertRaises((TectonicsError,StoreError)):p.load(0)

    def test_exhaustion_commits_exact_endpoint_and_refuses_continuation(self):
        inv,region,history,owner=fixture_inputs(case='A07')
        d=history[0].descriptor();d['end_time_s']=10.
        with PreparedW08Workflow(inv,region,(RegimeInterval(**d),),source_id='exhaustion',budget=owner) as p:
            with self.assertRaises(W08ExhaustionError) as stopped:p.run()
            self.assertIs(p._current,stopped.exception.output)
            self.assertEqual(p._current.inventory.time_s,10/3)
            self.assertEqual(p._current.inventory.mass_kg[1],0.)
            before=p._current.output_id
            with self.assertRaises(W08ExhaustionError):p.run()
            self.assertEqual(p._current.output_id,before)


if __name__=='__main__':unittest.main()
