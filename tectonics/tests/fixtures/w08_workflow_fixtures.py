"""Joined W08 finite-stock workflow fixtures.
SPDX-License-Identifier: AGPL-3.0-only
"""
from contextlib import contextmanager
import math

import numpy as np

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics.history.finite_stock_history import PreparedW08Workflow, RegimeInterval
from atlas_tectonics.history.finite_stock_inventory import W08Inventory
from atlas_tectonics.history.regional_stock_observations import W08Region
from atlas_tectonics.planet.geometry import PlanarGeometry

NODES = ('a-accretion','b-crust','c-deep','d-export','e-extrusion',
         'f-intrusion','g-mantle','h-melt','i-reservoir','j-solid')
KINDS = ('accretion','crust','deep-storage','export','extrusion','intrusion',
         'mantle','source-melt','reservoir','source-solid')


def fixture_inputs(*,parcels=8,partitions=1,case='joined',budget=None):
    owner = WorkBudget(128*1024**2) if budget is None else budget
    c = np.zeros((10,2)); c[1]=[8,2]; c[6]=[10,10]; c[7]=[7,3]; c[8]=[1,1]; c[9]=[2,3]
    inv = W08Inventory(NODES,KINDS,('A','B'),c,c.sum(axis=1)*10,
        formation_time_s=np.full(10,-1.),origin_ids=tuple('origin-'+n for n in NODES),
        source_id='initial-synthetic-stocks',enthalpy_source='synthetic-enthalpy',budget=owner)
    polygons = tuple(PlanarGeometry.polygon([(10*j/parcels,0),(10*(j+1)/parcels,0),
        (10*(j+1)/parcels,10),(10*j/parcels,10)],frame_id='xy-si',budget=owner) for j in range(parcels))
    ids = tuple('parcel-'+str(j).zfill(3) for j in range(parcels))
    region = W08Region(polygons,ids,(NODES[0],NODES[1],NODES[4],NODES[5],NODES[6]),
        [3,3,3,3,3],np.full((5,parcels),1/parcels),
        ('existing-column','existing-column','extrusive','underplating','existing-column'),
        source_id='synthetic-regional-placement',epoch_id='epoch-si',datum_id='datum-si',
        gravity_m_s2=10,budget=owner)
    retirement = dict(selected_node_ids=[NODES[1],NODES[6]],destination_ids=[NODES[0],NODES[2],NODES[3]],
        parameters=dict(epoch_id='epoch-si',density_kg_m3=[1,1],thickness_m=[3,1],
            material_velocity_m_s=[[1,0,0],[1,0,0]],boundary_velocity_m_s=[[0,0,0],[0,0,0]],
            outward_normal=[1,0,0],strike_direction=[0,1,0],section_width_m=1,
            frame_id='xy-si',section_policy='translation-invariant-along-strike',
            destination_fractions=[[.25,.5,.25],[.25,.5,.25]],flux_source='prescribed-flux',
            partition_source='prescribed-destinations'))
    selected = [NODES[i] for i in (3,4,5,7,8,9)]
    rates = np.zeros((6,6)); rates[3,4]=2; rates[4,1]=rates[4,2]=1
    magmatism = dict(selected_node_ids=selected,rates_kg_s=rates.tolist(),heat_w=None)
    if case=='A07':
        specs = [(1.5,'subduction',None,retirement,None),(3.,'cessation',None,None,None)]
    else:
        specs = [(1.,'shortening',dict(gradient_s=[[math.log(.8),0],[0,0]],velocity_m_s=[0,0],anchor_m=[0,0]),None,None),
            (2.,'transform',dict(gradient_s=[[0,.5],[0,0]],velocity_m_s=[0,0],anchor_m=[0,0]),None,None),
            (3.5,'subduction',None,retirement,None),(4.5,'magmatism',None,None,magmatism),
            (5.5,'cessation',None,None,None)]
    intervals=[];previous=None;start=0.
    for end,regime,motion,retire,magma in specs:
        transition = None if previous is None else dict(event_id='event-'+regime,
            from_regime=previous,to_regime=regime,boundary_id='declared-interface',geometry_policy='continuous',
            polarity='positive-x',coupling_source='prescribed-coupling',kinematics_source='prescribed-motion',
            thermal_source=inv.enthalpy_source)
        for part in range(partitions):
            t = start+(end-start)*(part+1)/partitions
            intervals.append(RegimeInterval(t,regime,'source-'+regime,transition=transition if part==0 else None,
                motion=motion,retirement=retire,magmatism=magma))
        previous,start=regime,end
    return inv,region,tuple(intervals),owner


@contextmanager
def make_workflow_fixture(*,store=None,budget=None,**kwargs):
    inv,region,intervals,owner = fixture_inputs(budget=budget,**kwargs)
    with PreparedW08Workflow(inv,region,intervals,source_id='joined-fixture',store=store,budget=owner) as plan:
        yield plan
