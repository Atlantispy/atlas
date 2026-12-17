"""Private high-order heat controls on polygon-bearing native and compact meshes."""
from concurrent.futures import CancelledError
from fractions import Fraction as Q
import gc
import math
import unittest
from unittest.mock import patch

import numpy as np

from atlas_shared.execution.budgets import WorkBudget, MemoryLimitError, _drop_preserved_workspaces
from atlas_shared.execution.temp_arrays import temp_array
from atlas_tectonics._private.integration.heat import hho_k2_solver as core
from atlas_tectonics.integration.heat import mimetic_heat as MH
from . import test_heat_accuracy as uniform, test_heat_curved_sliver_accuracy as shell
from .test_mpq_hot_paths import _sheared_grid

DT = 1/3300


def _kinds(wall):
    return dict.fromkeys(wall,'temperature')


def _net(geo,F):
    result = [[] for _ in geo._cells]
    for linked,q in zip(geo._incidence,F,strict=True):
        result[linked[0][0]].append(q)
        if len(linked)==2:
            result[linked[1][0]].append(-q)
    return np.array(list(map(math.fsum,result)))


def _rms(v,w):
    return math.sqrt(np.average(np.square(v),weights=w))


class DirectHeat(unittest.TestCase):
    def test_panel_target_identity(self):
        H = core.closure
        g = H.g
        zero = H._target_bytes(g.mpfr(0,H.BITS))
        self.assertEqual(zero,H._target_bytes(g.mpfr(0,H.BITS)))
        self.assertNotEqual(zero,H._target_bytes(g.mpfr('-0',H.BITS)))
        I = H._Directed()
        z = I.down.div(I.zero,-1),I.up.div(I.zero,-1)
        self.assertEqual(math.copysign(1,I.pinch(z)),1.)
        self.assertEqual(math.copysign(1,I.pinch(I.point(g.mpq(-1,1<<1076)))),-1.)
        with self.assertRaises(H._Ambiguous):
            I.pinch((-I.one,I.one))

    def test_last_owner_exact_panel(self):
        H = core.closure
        grid,geo,_,_,_ = uniform._fixture(2,Q(1,4))
        j = next(j for j,row in enumerate(geo._incidence)
                 if len(row)==2 and H._point(grid['faces'][j]['area_vector_m2'])[2])
        raw = grid['faces'][j]
        I = H._Directed()
        ref = H._face(raw,j,geo._incidence[j],I,None)
        with patch.object(H,'_small',return_value=False):
            f = H._face(raw,j,geo._incidence[j],I,None)
        f.remaining = ref.remaining = 2
        for hp in (False,True):
            with H.g.context(precision=H.BITS if hp else 53):
                f.remaining -= 1
                ref.remaining -= 1
                if hp:
                    self.assertFalse(hasattr(f,'C'))
                    # The second owner needs a different precision after the raw borrow ended.
                    f.ic = (*f.ic[:-1],(I.zero,I.one))
                p = H._Basis(hp,None,I).quadrature(f)
                q = H._Basis(hp,None,I).quadrature(ref)
                for field in ('n','y','w','M','W','project'):
                    self.assertEqual(H._target_bytes(tuple(getattr(p,field).flat)),
                                     H._target_bytes(tuple(getattr(q,field).flat)))
        self.assertEqual(f.remaining,0)
        np.testing.assert_array_equal(f.C,H.F.face_second_moment(raw))

    def test_dyadic_box_and_forced_recovery(self):
        H = core.closure
        _,geo,_,_,budget = uniform._fixture(2,Q(0))
        def collect():
            with core.assemble(geo,1.,budget=budget) as a:
                return [(b.hp,*(v.tobytes() for v in (b.K,b.m,b.c,b.lo,b.mu))) for b in a.cells]
        entry = budget.reserved_bytes
        with patch.object(H,'_recover',side_effect=AssertionError), \
             patch.object(H,'_interval_face',side_effect=AssertionError), \
             patch.object(H,'_interval_cell',side_effect=AssertionError):
            expected = collect()
        with patch.object(H,'_small',return_value=False), \
             patch.object(H._Directed,'pinch',side_effect=H._Ambiguous) as pinch:
            self.assertEqual(collect(),expected)
            self.assertTrue(pinch.called)
        self.assertEqual(budget.reserved_bytes,entry)

    def test_region_order_disconnected(self):
        # A chain, a separate pair with two faces and an isolated wall cell.
        mesh = core.NS(cells=range(6), first=np.array([0, 3, 1, 5, 3]),
                       last=np.array([1, 4, 2, 5, 4]))
        order = core.region_order(mesh, None)
        np.testing.assert_array_equal(np.sort(order), np.arange(4))
        np.testing.assert_array_equal(core.region_order(mesh, None), order)
        np.testing.assert_array_equal(order[-2:], [1, 3])

    def test_region_order_cancels_inside_pair(self):
        from atlas_tectonics._private.integration.heat import hho_k2_order as ordering
        mesh = core.NS(cells=range(2), first=[0]*2049, last=[1]*2049)
        dissect = ordering.dissect_edge_order
        polls = None
        def cancel():
            nonlocal polls
            if polls is not None:
                polls += 1
            return polls == 2
        def ordered(*args, **kwargs):
            nonlocal polls
            pairs = dissect(*args, **kwargs)
            polls = 0
            return pairs
        with patch.object(ordering, 'dissect_edge_order', ordered):
            with self.assertRaises(CancelledError):
                core.region_order(mesh, cancel)

    def test_action_rounding_and_exception_order(self):
        K = np.ones((1, 2))
        u = np.array([[1., 0.], [2.**-53, 0.]])
        with np.errstate(under='ignore', over='raise', invalid='raise'):
            expected = core.dd_rows(*core.prod(K, u))
            counts = dict(compiled_calls=0, fallback_calls=0, status_fallbacks=0)
            np.testing.assert_array_equal(core.action(K, u, _counts=counts).view(np.uint64),
                                          expected.view(np.uint64))
            if core._compiled_action is not None:
                self.assertEqual(counts['compiled_calls'], 1)

            # The high products overflow before the low products cancel them.
            v = 2.**511
            for name, matrix, words, under, error in (
                ('ordered overflow', K * 2.**512, np.array([[v, -v], [v, -v]]),
                 'ignore', OverflowError),
                ('underflow', np.array([[2.**-600]]), np.array([[2.**-600, 0.]]),
                 'raise', FloatingPointError),
                ('empty split', np.empty((0, 1)), np.array([[1.35e300, 0.]]),
                 'ignore', FloatingPointError),
            ):
                with self.subTest(name=name), np.errstate(under=under):
                    with self.assertRaises(error) as reference:
                        core.dd_rows(*core.prod(matrix, words))
                    counts = dict.fromkeys(counts, 0)
                    with self.assertRaises(error) as actual:
                        core.action(matrix, words, _counts=counts)
                    self.assertEqual(actual.exception.args, reference.exception.args)
                    if core._compiled_action is not None:
                        self.assertEqual(counts['fallback_calls'], 1)
                        self.assertEqual(counts['status_fallbacks'], int(under == 'ignore'))

    def test_schur_back_chunks(self):
        from contextlib import ExitStack
        from scipy import sparse

        rng = np.random.default_rng(7)
        n = 1536
        # Revisit rows across an empty middle chunk and leave rows 3..n untouched.
        cols = np.r_[0:512, 1024:n]
        matrix = sparse.csc_matrix((rng.normal(size=len(cols)), (cols % 3, cols)), shape=(n,n))
        matrix.data[1] = -0.
        x = rng.normal(size=n)*np.exp(rng.uniform(-30,30,n))
        b = rng.normal(size=n)
        b[5:7] = (0., -0.)
        den = abs(b)
        for j in range(0,n,512):
            den += abs(matrix[:,j:j+512]) @ abs(x[j:j+512])
        with patch.object(core, '_compiled_schur_acc', None):
            bw, residual = core.schur_back(matrix,x,b)
        kernel = core._compiled_schur_acc
        if kernel is None:
            self.assertEqual(core.schur_back(matrix,x,b)[0], bw)
            return

        for index in (np.int32,np.int64):
            for mapped in (False,True):
                with self.subTest(index=index, mapped=mapped), ExitStack() as stack:
                    S = matrix.copy()
                    # Assign after construction so SciPy cannot downcast the int64 fixture.
                    for name in ('data','indices','indptr'):
                        src = getattr(matrix,name)
                        dest = temp_array(stack, len(src), np.float64 if name == 'data' else index,
                                          threshold_bytes=1 if mapped else 1 << 24)
                        dest[:] = src
                        setattr(S,name,dest)
                        self.assertEqual(isinstance(dest,np.memmap),mapped)
                        self.assertTrue(dest.flags.writeable)
                    self.assertEqual(S.indptr.dtype,index)
                    self.assertEqual(S.indices.dtype,index)
                    def capture(*args):
                        status = kernel(*args)
                        self.assertEqual(status,0)
                        np.testing.assert_array_equal(args[-1].view(np.uint64),den.view(np.uint64))
                        return status
                    with patch.object(core,'_compiled_schur_acc',side_effect=capture) as call, \
                            patch.object(type(S),'__abs__',side_effect=AssertionError):
                        got, vector = core.schur_back(S,x,b)
                        call.assert_called_once()
                    self.assertEqual(got.hex(),bw.hex())
                    np.testing.assert_array_equal(vector.view(np.uint64),residual.view(np.uint64))
                    del S, dest, call

    def test_windowed_schur(self):
        from contextlib import ExitStack
        from scipy import sparse

        rng = np.random.default_rng(37)
        n = 1031
        cols = np.repeat(np.arange(n),3)
        rows = (cols+np.tile([0,3,11],n))%n
        # The first column spans three physical windows.
        cols = np.r_[cols,np.zeros(n,dtype=int)]
        rows = np.r_[rows,np.arange(n)]
        S = sparse.csc_matrix((rng.normal(size=len(rows)),(rows,cols)),shape=(n,n))
        x,b = rng.normal(size=(2,n))
        with patch.object(core,'_compiled_schur_acc',None):
            bw,residual = core.schur_back(S,x,b)
        for index in (np.int32,np.int64):
            for ram in ('rows','values','neither'):
                with self.subTest(index=index,ram=ram), ExitStack() as stack:
                    def store(array,name):
                        owner = core.BoundedMappedArray(stack,len(array),array.dtype,window_bytes=4096,
                                                        threshold_bytes=array.nbytes if name==ram else 1)
                        owner.write_slice(0,array)
                        return owner
                    T = core._WindowedCSC(S.indptr.astype(index),store(S.indices.astype(index),'rows'),
                                          store(S.data,'values'))
                    self.assertEqual((T@x).tobytes(),(S@x).tobytes())
                    for kernel in (None,core._compiled_schur_acc):
                        with patch.object(core,'_compiled_schur_acc',kernel):
                            got,vector = core.schur_back(T,x,b)
                        self.assertEqual((got.hex(),vector.tobytes()),(bw.hex(),residual.tobytes()))
                    self.assertIsNone(T.idx._active)
                    self.assertIsNone(T.values._active)

    def test_schur_back_reference_replay(self):
        import warnings
        from scipy import sparse

        duplicate = sparse.csc_matrix(([1.,-1.,2.],[0,0,1],[0,2,3]),shape=(2,2))
        x, b = np.array([3.,1.]), np.ones(2)
        with patch.object(core,'_compiled_schur_acc',side_effect=AssertionError):
            self.assertEqual(core.schur_back(duplicate,x,b)[0],1/3)
            core.schur_back(duplicate.tocsr(),x,b)
            eye = sparse.eye(2,format='csc')
            core.schur_back(eye,x[:,None],b[:,None])
            with np.errstate(under='raise'):
                core.schur_back(eye,x,b)

        # Row 1 has already flushed when column 700 fails.
        S = sparse.csc_matrix(([1.,1.,1.,1.e308],([0,1,1,0],[0,1,600,700])),shape=(1024,1024))
        x, b = np.ones(1024), np.ones(1024)
        def outcome(kernel,matrix):
            with warnings.catch_warnings(record=True) as seen, patch.object(core,'_compiled_schur_acc',kernel):
                warnings.simplefilter('always')
                with self.assertRaises((core.Refused,FloatingPointError)) as caught:
                    core.schur_back(matrix,x,b)
                return type(caught.exception),caught.exception.args,[(w.category,str(w.message)) for w in seen]
        for value, factor in ((1.e308,10.), (0.,np.inf)):
            S.data[-1], x[700] = value, factor
            for mode in ('raise','warn','ignore'):
                with self.subTest(value=value,mode=mode), np.errstate(over=mode,invalid=mode,under='ignore'):
                    from contextlib import ExitStack
                    expected = outcome(None,S)
                    self.assertEqual(outcome(core._compiled_schur_acc,S),expected)
                    with ExitStack() as stack:
                        idx = core.BoundedMappedArray(stack,S.nnz,S.indices.dtype,threshold_bytes=1,window_bytes=16)
                        data = core.BoundedMappedArray(stack,S.nnz,threshold_bytes=1,window_bytes=16)
                        idx.write_slice(0,S.indices)
                        data.write_slice(0,S.data)
                        T = core._WindowedCSC(S.indptr,idx,data)
                        self.assertEqual(outcome(core._compiled_schur_acc,T),expected)
                        self.assertEqual(outcome(None,T),expected)

    def check_result(self,r,geo,old,cap,source,dt):
        self.assertLessEqual(r.local_dd_bw,1e-30)
        self.assertLessEqual(r.max_pair_J,1e-14)
        self.assertLessEqual(max(r.schur_back,r.original_bw,r.g2_bw),1e-11)
        self.assertIn(r.k_used,range(1,5))
        load = np.asarray(old)+dt*np.asarray(source)
        np.testing.assert_allclose((load-_net(geo,r.F))/cap,r.linear_T,rtol=0,atol=1e-12)

    def test_sheared_reuse_and_oriented_transfers(self):
        shear = Q(1,4)
        for n in (2,4):
            grid,compact,cap,walls,budget = uniform._fixture(n,shear)
            grid['faces'][0]['vertices_m'].reverse()
            initial,end,faces,_ = uniform._reference(grid,n,shear,DT)
            wall = {fid:value for fid,(_,value) in walls.items()}
            source = np.zeros(len(cap))
            gradient = np.asarray(initial,float)-300.
            flux = np.array([float(f['energy']) for f in faces.values()])
            area = np.array([f['area'] for f in faces.values()])
            for geo in (compact,MH.MimeticGeometry(grid,budget=budget)):
                entry = budget.reserved_bytes
                with core.assemble(geo,1.,budget=budget) as a:
                    if n == 4:
                        # Two translated interior boxes with different temperatures.
                        left,right = (a.cells[np.ravel_multi_index((1,j,1),(n,n,n))] for j in (1,2))
                        self.assertTrue(np.shares_memory(left.K,right.K))
                        self.assertFalse(left.K.flags.writeable)
                        self.assertFalse(np.array_equal(left.c,right.c))
                        self.assertFalse(np.array_equal(left.ids,right.ids))
                    def run(p,slope):
                        state = (300.+slope*gradient)*cap
                        boundary = {key:300.+slope*(v-300.) for key,v in wall.items()}
                        with core.solve(p,state,source,boundary) as r:
                            self.check_result(r,geo,state,cap,source,DT)
                            truth = 300.+slope*(np.array(end,float)-300.)
                            np.testing.assert_allclose(r.linear_T,truth,rtol=0,atol=1e-12)
                            self.assertLessEqual(max(abs(r.F-slope*flux)/area/DT),1e-12)
                            return r.F.tobytes(),r.linear_T.tobytes()
                    with core.prepare(a,cap,DT,_kinds(wall)) as p:
                        same = {s:run(p,s) for s in (1,-1)}
                    for s in same:
                        with core.prepare(a,cap,DT,_kinds(wall)) as fresh:
                            self.assertEqual(run(fresh,s),same[s])
                self.assertEqual(budget.reserved_bytes,entry)

    def test_split_shell(self):
        budget = WorkBudget(2<<30)
        cells,faces,compact,_ = shell._geometry(shell._fixture(4,True,budget),Q(25),budget)
        shell._polynomials(cells,faces)
        shell._radial_cells(cells,faces)
        cap = np.array([float(shell._decode(c['volume_m3'])) for c in cells])
        area = np.array([f['area'] for f in faces.values()])
        zero = np.zeros(len(cap))
        refs = {name:shell._radial_reference(cells,faces,name,DT) for name in ('steady','mode')}
        native = MH.MimeticGeometry(compact.legacy_record().value,budget=budget)
        for geo in (compact,native):
            with core.assemble(geo,1.,budget=budget) as a:
                exposed = [k for k,f in faces.items() if f['second'] is None]
                with core.prepare(a,cap,DT,_kinds(exposed)) as p:
                    for field in ('affine','quadratic'):
                        truth = np.array([float(c[field]) for c in cells])
                        wall = {k:float(300+faces[k][field]) for k in exposed}
                        q = np.array([float(f[field+'_power']) for f in faces.values()])/area
                        with core.solve(p,truth*cap,zero,wall) as r:
                            self.check_result(r,geo,truth*cap,cap,zero,DT)
                            t_max = max(abs(r.linear_T-truth))
                            q_max = max(abs(r.F/DT/area-q))
                            with self.subTest(field=field,compact=geo is compact):
                                self.assertLessEqual(t_max,1e-12)
                                self.assertLessEqual(q_max,1e-12 if field=='affine' else 1e-9*max(abs(q)))
                wall = {k:float(faces[k]['physical']) for k in exposed if faces[k]['role']!='symmetry'}
                insulated = [j for j,f in enumerate(faces.values()) if f['role']=='symmetry']
                with core.prepare(a,cap,DT,_kinds(wall)) as p:
                    for name,(start,end,energy,_) in refs.items():
                        initial = np.array(list(map(float,map(shell._mid,start))))
                        old = initial*cap
                        with core.solve(p,old,zero,wall) as r:
                            self.check_result(r,geo,old,cap,zero,DT)
                            self.assertTrue(insulated)
                            self.assertTrue(np.all(r.F[insulated]==0.))
                            groups = self.physical(name,r,initial,end,energy,faces,area,cap)
                            self.assertLessEqual(groups['temperature'],.001)

    def physical(self,name,r,initial,end,energy,faces,area,cap):
        # A single coarse mesh cannot certify convergence. Include reference
        # widths and report any group outside the physical target explicitly.
        def interval(pair):
            return float(shell._mid(pair)),float((pair[1]-pair[0])/2)
        T,U = np.array(list(map(interval,end))).T
        F,W = np.array([interval(energy[k]) for k in faces]).T
        ref = F/(DT*area)
        err = (abs(r.F-F)+W)/(DT*area)
        roles = np.array([f['role'] for f in faces.values()])
        groups = {'temperature':_rms(abs(r.linear_T-T)+U,cap)/np.ptp(initial)}
        for key in ('interior','wall','inner','outer'):
            take = roles==key if key!='wall' else roles!='interior'
            lower = np.maximum(0.,abs(ref[take])-W[take]/(DT*area[take]))
            groups[key] = _rms(err[take],area[take])/_rms(lower,area[take])
        self.assertTrue(all(math.isfinite(v) for v in groups.values()))
        print(name,'n=4 coarse flux diagnostic, relative RMS including uncertainty',groups,
              'outside 0.1%',[k for k,v in groups.items() if v>.001],
              'peak density error',float(err.max()),flush=True)
        return groups

    def test_thin_cell_and_closed_source(self):
        grid = _sheared_grid(1,Q(0),indexed=True)
        cell = grid['cells'][0]
        thin = Q(1,4096)
        def compress(point):
            point[2] = MH._enc(thin*MH._q(point[2]))
        compress(cell['centroid_m'])
        cell['volume_m3'] = MH._enc(thin)
        for f in grid['faces']:
            compress(f['centroid_m'])
            for v in f['vertices_m']:
                compress(v)
            for axis in (0,1):
                f['area_vector_m2'][axis] = MH._enc(thin*MH._q(f['area_vector_m2'][axis]))
        budget = WorkBudget(1<<28)
        geo = MH.MimeticGeometry(grid,budget=budget)
        with core.assemble(geo,1.,budget=budget) as a:
            self.assertTrue(a.cells[0].hp)
            with core.prepare(a,[1.],.5,{}) as p:
                with core.solve(p,[300.],[2.],{}) as r:
                    self.check_result(r,geo,[300.],np.ones(1),[2.],.5)
                    self.assertTrue(np.all(r.F==0.))
                    self.assertAlmostEqual(r.linear_T[0],301.,places=12)

    def test_role_isolation_and_load_jump(self):
        grid = _sheared_grid(4,indexed=True)
        # One distinct planar face has no same-role wall neighbours.
        grid['faces'][0].update(geometry_kind='cartesian',boundary_role='separate')
        budget = WorkBudget(1<<30)
        geo = MH.MimeticGeometry(grid,budget=budget)
        with core.assemble(geo,1.,budget=budget) as a:
            wall = {a.face_ids[j]:300. for j in a.walls}
            with core.prepare(a,np.ones(len(a.cells)),DT,_kinds(wall)) as p:
                v = p.stencils[0]
                self.assertEqual(v.route,'fcell2')
                self.assertTrue(np.all(v.ids>=len(a.first)))
                self.assertFalse(any(0 in s.ids for j,s in p.stencils.items() if j and s))
                old = np.full(len(a.cells),300.)
                with core.solve(p,old,np.zeros_like(old),wall) as result:
                    self.assertEqual(result.routes[0],'fcell2')
                # Force a resolvable jump by perturbing one donor, outside the
                # span of the fitted columns, without changing the geometry.
                for route,threshold in (('fcell2',.05),('p2',.25)):
                    for j,s in p.stencils.items():
                        if not s or s.route!=route or s.detector is None:
                            continue
                        residual = np.eye(len(s.support))-s.detector.X@s.detector.A
                        if abs(residual).max()>threshold:
                            donor = s.support[np.unravel_index(abs(residual).argmax(),residual.shape)[1]]
                            break
                    else:
                        self.fail('missing jump control '+route)
                    data = np.full(len(a.first)+len(old),300.)
                    data[donor] += 100.
                    jumped = {a.face_ids[t]:data[t] for t in a.walls}
                    with core.solve(p,data[len(a.first):],np.zeros_like(old),jumped) as result:
                        self.assertEqual(result.routes[j],'mean')

    def test_planar_fallback_and_overshoot(self):
        grid,geo,cap,_,budget = uniform._fixture(2,Q(1,4))
        # Three untagged faces on the lower z plane give a determined
        # tangential slope with no extra faces to use for a residual test.
        keys = [c['faces'][4][0] for c in grid['cells'] if c['index'][2]==0][:3]
        old = np.asarray(cap)*300.
        source = np.arange(len(cap),dtype=float)
        with core.assemble(geo,1.,budget=budget) as a:
            j = a.face_ids.index(keys[0])
            with core.prepare(a,cap,DT,_kinds(keys)) as p:
                self.assertEqual(p.stencils[j].route,'p1')
                self.assertIsNone(p.stencils[j].detector)
                with self.assertRaisesRegex(core.Refused,'missing temperature') as caught:
                    with core.solve(p,old,source,{}):
                        self.fail('missing temperature accepted')
                _drop_preserved_workspaces(caught.exception)
                wall = dict.fromkeys(keys,300.)
                with core.solve(p,old,source,wall) as r:
                    self.check_result(r,geo,old,cap,source,DT)
                    self.assertEqual(r.routes[j],'p1')
                # The two unit rises extrapolate below the central face by
                # more than half the observed span at its far corner.
                wall[keys[1]] = wall[keys[2]] = 301.
                with core.solve(p,old,source,wall) as r:
                    self.check_result(r,geo,old,cap,source,DT)
                    self.assertEqual(r.routes[j],'mean')

    def test_mapped_assembly_escape(self):
        _,geo,cap,_,budget = uniform._fixture(2,Q(1,4))
        entry = budget.reserved_bytes
        files = []
        temporary = core.TemporaryFile
        def opened():
            files.append(temporary())
            return files[-1]
        with patch.object(core,'TemporaryFile',opened), patch.object(core,'_K_THRESHOLD',1):
            try:
                with core.assemble(geo,1.,budget=budget,cancel=lambda:bool(files)):
                    self.fail('cancelled assembly yielded')
            except CancelledError as error:
                self.assertGreater(budget.reserved_bytes,entry)
                self.assertFalse(files[0].closed)
                _drop_preserved_workspaces(error)
            self.assertTrue(files[0].closed)
            try:
                with core.assemble(geo,1.,budget=budget) as a:
                    store = a.K_store
                    with core.prepare(a,cap,DT,{},cancel=lambda:store._active is not None):
                        self.fail('cancelled preparation yielded')
            except CancelledError as error:
                mm = store._active._mapping
                self.assertFalse(files[1].closed or mm.closed)
                _drop_preserved_workspaces(error)
            self.assertTrue(files[1].closed and mm.closed)
        self.assertEqual(budget.reserved_bytes,entry)

    def test_split_stiffness_blocks(self):
        _,geo,cap,_,budget = uniform._fixture(2,Q(1,4))
        entry = budget.reserved_bytes
        def solve(limit,window,stage=512):
            from contextlib import ExitStack
            with ExitStack() as stack:
                for key,value in (('_K_THRESHOLD',limit),('_MAP_BYTES',limit),('_K_WINDOW',window),
                                  ('_S_WINDOW',window),('_FILL_STAGE_BYTES',stage)):
                    stack.enter_context(patch.object(core,key,value))
                a = stack.enter_context(core.assemble(geo,1.,budget=budget))
                self.assertEqual(a.K_store.is_ram,limit>1)
                cells = [cell.K.tobytes() for cell in a.cells]
                gather = stack.enter_context(patch.object(a.K_store,'copy_into',wraps=a.K_store.copy_into))
                factor = stack.enter_context(patch.object(core,'splu',wraps=core.splu))
                p = stack.enter_context(core.prepare(a,cap,DT,{}))
                self.assertIsNone(a.K_store._active)
                if window == 4096:
                    self.assertEqual(gather.call_count,len(cap))
                gather.reset_mock()
                if limit == 1:
                    self.assertIsInstance(p.S,core._WindowedCSC)
                    data = p.S.values.read_slice(0,p.S.nnz,max_copy_bytes=8*p.S.nnz)
                else:
                    data = p.S.data
                C = factor.call_args.args[0]
                old = np.arange(len(cap),dtype=float)
                with core.solve(p,old,np.zeros_like(old),{}) as result:
                    self.assertIsNone(a.K_store._active)
                    if limit == 1:
                        self.assertIsNone(p.S.idx._active)
                        self.assertIsNone(p.S.values._active)
                    if window == 4096:
                        # The overlap correction reuses the preparation pass.
                        self.assertEqual(gather.call_count,(3+result.k_used)*len(cap))
                    return (cells,data.tobytes(),p.d.tobytes(),C.data.tobytes(),C.indices.tobytes(),
                            C.indptr.tobytes(),result.F.tobytes(),result.linear_T.tobytes(),result.k_used)
        baseline = solve(1<<25,1<<20)
        for window in (4096, 1<<16):
            self.assertEqual(solve(1,window),baseline)
        for key in ('_FILL_STAGE_BYTES','_COARSE_STAGE_BYTES'):
            with patch.object(core,key,1):
                try:
                    solve(1,4096,1 if key == '_FILL_STAGE_BYTES' else 512)
                except core.Refused as error:
                    self.assertIn('staging',str(error))
                    _drop_preserved_workspaces(error)
                else:
                    self.fail('oversize stage accepted')
        self.assertEqual(budget.reserved_bytes,entry)

    def test_leases_masks_and_refusals(self):
        _,geo,cap,walls,budget = uniform._fixture(2,Q(1,4))
        entry = budget.reserved_bytes
        with core.assemble(geo,1.,budget=budget) as a:
            charged = budget.reserved_bytes
            self.assertGreater(charged,entry)
            with patch.object(core,'splu',wraps=core.splu) as factor:
                for dt,c,kinds in ((DT,cap,{}),(DT,cap,_kinds(walls)),(2*DT,cap,{}),
                                   (DT,np.asarray(cap)*2,{})):
                    with core.prepare(a,c,dt,kinds) as p:
                        self.assertGreater(budget.reserved_bytes,charged)
                        # Only the projected matrix is factored. Its columns use
                        # the common sorted support of all modes of each pair.
                        size = p.factors.offsets[-1]
                        self.assertLess(size,p.top.n)
                        self.assertEqual(factor.call_args.args[0].shape,(size,size))
                        covered = np.concatenate([eg for eg,*_ in p.factors.blocks])
                        np.testing.assert_array_equal(np.sort(covered),np.arange(p.top.n))
                        for eg,_,_,_ in p.factors.blocks:
                            rows = p.S.indices[p.S.indptr[eg[0]]:p.S.indptr[eg[0]+1]]
                            self.assertTrue(np.all(np.diff(rows)>0))
                            for col in eg[1:]:
                                np.testing.assert_array_equal(
                                    p.S.indices[p.S.indptr[col]:p.S.indptr[col+1]],rows)
                self.assertEqual(factor.call_count,4)
            self.assertEqual(budget.reserved_bytes,charged)
            with budget.reserve(budget.max_bytes-charged):
                with self.assertRaises(MemoryLimitError):
                    with core.prepare(a,cap,DT,{}):
                        self.fail('over-budget preparation')
            with core.prepare(a,cap,DT,{}) as p:
                before = budget.reserved_bytes
                with budget.reserve(budget.max_bytes-before):
                    with self.assertRaises(MemoryLimitError):
                        with core.solve(p,np.zeros(len(cap)),np.zeros(len(cap)),{}):
                            self.fail('over-budget solve')
                self.assertEqual(budget.reserved_bytes,before)
                def refuse(kind,prepared=p,wall=None,**kw):
                    try:
                        with core.solve(prepared,np.arange(len(cap),dtype=float),np.zeros(len(cap)),
                                        wall or {},**kw):
                            self.fail('expected refusal')
                    except kind as exc:
                        _drop_preserved_workspaces(exc)
                    self.assertEqual(budget.reserved_bytes,before)
                refuse(core.Refused,wall={next(iter(walls)):1.})
                polls = iter((False,True))
                refuse(CancelledError,cancel=lambda:next(polls,True))
                with patch.object(core,'_local',side_effect=lambda b,r:np.zeros_like(r)):
                    # Exercise the actual DD refusal apart from the initial Schur solve.
                    block = p.top.blocks[0]
                    job = core.NS(off=np.ones(len(cap)))
                    with self.assertRaisesRegex(core.Refused,'local_dd_bw'):
                        core.local_recover(block,np.zeros((len(block.E),2)),job,0,None)
        self.assertEqual(budget.reserved_bytes,entry)
        small = WorkBudget(1)
        with self.assertRaises(MemoryLimitError):
            with core.assemble(geo,1.,budget=small):
                self.fail('unexpected admission')
        self.assertEqual(small.reserved_bytes,0)
        del geo,a,p,factor,block
        gc.collect()
        self.assertEqual(budget.reserved_bytes,0)
