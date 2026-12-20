"""Euler plate mapping and analytical twist inputs for 3D regional tests.
SPDX-License-Identifier: AGPL-3.0-only
"""
import numpy as np

from atlas_tectonics.history.geological_records import GeologySource
from atlas_tectonics.regional.execution3d import SIDES
from atlas_tectonics.regional.forcing import PrescribedPlateMotion

Q = np.array([[0., 0., 1.], [1., 0., 0.], [0., 1., 0.]])
Q.setflags(write=False)


def options(p):
    xyz = p.coordinates('velocity')
    owners = np.full(len(xyz),-1,dtype=int)
    owners[xyz[:,2] == 4.] = 0
    return dict(global_frame_id='planet-centred',origin_m=Q@np.array([-1.,-1.5,10.]),
        local_axes_global=Q,plate_ids=('plate-a',),node_plate_index=owners,
        geometry_source='synthetic-embedded-box',max_work_bytes=4*1024**2)


def motion(rate=(.5,0.,0.)):
    return PrescribedPlateMotion('plate-a','planet-centred','instant',0.,
        'spherical-euler',(0.,0.,0.),tuple(rate),(0.,0.,0.),
        GeologySource('analytical','synthetic','Analytical rotating boundary.'),'m','m/s','rad/s')


def request():
    return dict(parent_state_id='same-material',epoch_id='instant',time_s=0.,
                force_source='analytical-zero-body',boundary_source='analytical-twist')


def twisting_tractions(p, omega=.5):
    fields = {s:np.zeros_like(p.coordinates(s)) for s in SIDES}
    # eta=2, H=4. Manufactured sigma_xz=-eta*omega*Y/H,
    # sigma_yz=eta*omega*X/H; lateral work vanishes (u_z=0).
    for s,coord,centre,sign in [('x0',1,1.5,1),('x1',1,1.5,-1),
                               ('y0',0,1.,-1),('y1',0,1.,1)]:
        fields[s][...,2] = sign*2.*omega/4.*(p.coordinates(s)[...,coord]-centre)
    return fields
