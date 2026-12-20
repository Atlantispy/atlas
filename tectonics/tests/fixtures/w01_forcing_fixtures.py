"""Synthetic Stage-6 regional forcing and store limits.
SPDX-License-Identifier: AGPL-3.0-only
"""
import itertools
import math

from atlas_tectonics import (BoundaryRegion, PlanarGeometry, RegionalGrid1D,
    SphericalChart, SphericalFrame, SphericalPatch, build_boundary_network,
    build_spherical_atlas)
from atlas_tectonics.codecs.storage import StoreLimits
from atlas_tectonics.history.geological_records import GeologySource
from atlas_tectonics.regional.forcing import (PlanarRegionalSection,
    PrescribedPlateMotion, RegionalMotionDefinition, RegionalReduction,
    SphericalRegionalSection)

SOURCE = GeologySource('s6-control', 'synthetic', 'Explicit synthetic prescribed velocities and interval, not a force law')
UNITS = dict(length_unit='m', velocity_unit='m/s', angular_velocity_unit='rad/s')


def box(x0=0., y0=0., x1=10., y1=10., frame='plane'):
    return PlanarGeometry.polygon(((x0,y0),(x1,y0),(x1,y1),(x0,y1)), frame_id=frame)


def network(split=False, same_plate=False):
    domain = box()
    regions = (BoundaryRegion('whole', 'A', domain),) if not split else (
        BoundaryRegion('west', 'A', box(x1=5.)),
        BoundaryRegion('east', 'A' if same_plate else 'B', box(x0=5.)))
    return build_boundary_network(domain, regions)


def motion(plate='A', *, frame='plane', mode='planar-rigid', translation=(1.,0.,0.),
           omega=(0.,0.,0.), pivot=(0.,0.,0.), time=0., epoch='epoch'):
    return PrescribedPlateMotion(plate, frame, epoch, time, mode, translation, omega, pivot, SOURCE, **UNITS)


def planar(**changes):
    d = dict(section_id='section', frame_id='plane', epoch_id='epoch', time_s=0.,
             origin_m=(0.,5.,0.), direction_xy=(1.,0.), length_m=10.,
             frame_velocity_m_s=(0.,0.,0.), frame_angular_velocity_rad_s=(0.,0.,0.), source=SOURCE, **UNITS)
    d.update(changes)
    return PlanarRegionalSection(**d)


def definition(net=None, motions=None, **changes):
    net = network() if net is None else net
    d = dict(topology=net, motions=tuple(motion(p) for p in sorted(set(net.plate_ids))) if motions is None else motions,
             epoch_id='epoch', start_time_s=0., duration_s=.25, time_unit='s', source=SOURCE)
    d.update(changes)
    return RegionalMotionDefinition(**d)


def reduction(spherical=False):
    return RegionalReduction('great-circle-columns' if spherical else 'planar-columns', 'frozen-at-start', SOURCE, 1.)


def faces(plan, grid=None, **changes):
    kw = dict(frame_id=plan.section.frame_id, epoch_id=plan.definition.epoch_id,
              start_time_s=plan.definition.start_time_s, duration_s=plan.definition.duration_s)
    kw.update(changes)
    return plan.faces(grid or RegionalGrid1D(10, plan.section.length_m), **kw)


def atlas(sphere=None, one=True, rotation=None):
    # Independent octahedral ownership: east/west depends on the sign of X.
    sphere = sphere or SphericalFrame(2., 'world')
    vertices={'px':(1.,0.,0.),'nx':(-1.,0.,0.),'py':(0.,1.,0.),'ny':(0.,-1.,0.),'pz':(0.,0.,1.),'nz':(0.,0.,-1.)}
    patches=[]
    for sx,sy,sz in itertools.product((-1,1),repeat=3):
        ids=[('p' if sx>0 else 'n')+'x',('p' if sy>0 else 'n')+'y',('p' if sz>0 else 'n')+'z']
        if sx*sy*sz<0: ids[1],ids[2]=ids[2],ids[1]
        plate='A' if one else 'E' if sx>0 else 'W'
        centre=(sx,sy,sz) if rotation is None else tuple(rotation.apply([sx,sy,sz]))
        patches.append(SphericalPatch(f'{sx}{sy}{sz}',plate,plate,tuple(ids),SphericalChart(sphere,centre)))
    if rotation is not None: vertices={k:tuple(rotation.apply(v)) for k,v in vertices.items()}
    return build_spherical_atlas(sphere, vertices, tuple(patches))


def spherical(net=None, *, omega=(0.,0.,1.), frame_omega=(0.,0.,0.), start=(1.,0.,0.), pole=(0.,0.,1.), length=None):
    net=atlas() if net is None else net
    sphere=net.sphere if hasattr(net,'sphere') else net.domain.chart.sphere
    s=SphericalRegionalSection('arc',sphere,'epoch',0.,start,pole,
        sphere.radius_m*math.pi*.75 if length is None else length, frame_omega,SOURCE,**UNITS)
    mm=tuple(motion(p,frame=sphere.frame_id,mode='spherical-euler',translation=(0.,0.,0.),omega=omega) for p in sorted(set(net.plate_ids)))
    return definition(net,mm),s


def store_limits():
    return StoreLimits(4096, 8*1024**2, 32*1024**2, decoded_cache_bytes=65536,
                       max_manifest_bytes=1024**2, verified_cache_entries=32, sqlite_cache_bytes=65536)
