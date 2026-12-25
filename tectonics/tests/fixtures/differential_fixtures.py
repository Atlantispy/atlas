"""Shared differential-mesh test inputs: one octant exterior support beside one collar cell, as a start and as an END.

Authored test inputs only (no calibration); used by the pose-rounding, END-mesh, endpoint-carry, mesh-save and
selective-bounds tests.
SPDX-License-Identifier: AGPL-3.0-only
"""
from fractions import Fraction as Q
from hashlib import sha256
import json
import os
import re
import subprocess
import sys
from types import SimpleNamespace

from atlas_tectonics._private.codecs import partition_tables as P
from atlas_tectonics.integration.geometry import differential_geometry as D
from atlas_tectonics.integration.geometry import volume as V


def ident(text):
    return sha256(text.encode()).hexdigest()


def qenc(val):
    val = Q(val)
    return [hex(val.numerator), hex(val.denominator)]


def octant(budget, witness_bounds=None):
    """One exterior support over the octant shell r in [1/10, 9/10] beside one collar cell."""
    ext_box = V.CartesianCell((0, 0, 0), (1, 1, 1), budget=budget)
    collar_box = V.CartesianCell((-1, 0, 0), (0, 1, 1), budget=budget)
    layer = V.RadialLayer(2, Q(11, 10), Q(19, 10), budget=budget)
    support_row = dict(
        schema=P.SUPPORT, interval_id=None, current_geometry_id=ident('geom'),
        kind='inherited', plate_id='plate:A', source_key=['patch', 0],
        radial_layer=layer.record(), voxel=ext_box.record(),
        exclusion_ids=[], exclusion_cells=[], material_angular_velocity_rad_s=[qenc(0)] * 3,
        constraints={'px': dict(kind='fixed-plane', normal=[qenc(1), qenc(0), qenc(0)], offset=qenc(0))},
        components=[dict(logical_cell_id=ident('ext0'), partition_path=['inherited', 0, [1]],
                         owner_ray_ids=['vertex:a', 'fan:b'], constraints=[['px', 1]],
                         parent_cell_id=None, start_identity='same')],
        max_components=1000, work_units=1, start_time_s=qenc(0), end_time_s=qenc(0), duration_s=qenc(0),
        coverage='synthetic', grid_id=ident('grid'), voxel_index=[0, 0, 0], radial_band=0,
        chart=ident('chart'), source_chart_id=ident('chart'),
    )
    support = D._issue(D.DifferentialSupport, support_row, budget)
    bounds_row = dict(
        current_geometry_id=ident('geom'), time_s=qenc(0), support_id=support.support_id,
        grid_id=ident('grid'), grid_lines=[[qenc(-1), qenc(0), qenc(1)], [qenc(0), qenc(1)], [qenc(0), qenc(1)]],
        trajectory_id=ident('traj'), partition_id=ident('part'),
        cells=[
            dict(kind='collar', physical_cell_id=collar_box.cell_id, cell_id=ident('col0'), index=[0, 0, 0]),
            dict(kind='exterior', cell_id=ident('ext0'), **({} if witness_bounds is None else dict(
                support_id=support.support_id, volume_bounds_m3=list(map(qenc, witness_bounds)),
                positive_witness_m3=qenc(Q(1, 10))))),
        ],
    )
    bounds = D._issue(D.DifferentialInitialBounds, bounds_row, budget)
    funding = SimpleNamespace(
        funding_id=ident('fund'),
        _snapshot=SimpleNamespace(nbytes=64),
        descriptor=lambda: dict(source={'fixture_only': True}, volume_map_id=ident('map'),
                                cell_geometries=[collar_box.record()]),
    )
    return funding, bounds, support


def end_octant(budget):
    """The octant support as one interval's END: interval-bound support and ALE-shaped END bounds."""
    funding, initial, support = octant(budget)
    interval_id = ident('interval')
    row = dict(support.record(), interval_id=interval_id, current_geometry_id=None)
    support = D._issue(D.DifferentialSupport, row, budget)
    start = initial.record()
    record = dict(interval_id=interval_id, end_time_s=row['end_time_s'], end_support_id=support.support_id,
                  grid_id=start['grid_id'], grid_lines=start['grid_lines'], trajectory_id=start['trajectory_id'],
                  partition_id=start['partition_id'], parent_partition_id=ident('parent-part'),
                  cells=[cell for cell in start['cells'] if cell['kind'] == 'collar'] +
                        [dict(kind='exterior', cell_id=ident('ext0'))])
    encoded = json.dumps(record, sort_keys=True).encode()
    bounds = SimpleNamespace(_json=encoded, bounds_id=ident('ale-bounds'), record=lambda: json.loads(encoded))
    return funding, bounds, support


SEEDED = os.environ.get('PYTHONHASHSEED') == '0' and sys.flags.hash_randomization == 0


def assert_seeded_run(case, target, expected_count):
    """Run a seeded unittest target in a fresh PYTHONHASHSEED=0 subprocess and assert exact test count."""
    env = dict(os.environ, PYTHONHASHSEED='0',
               PYTHONPATH=os.pathsep.join(dict.fromkeys(p or os.getcwd() for p in sys.path)))
    done = subprocess.run([sys.executable, '-B', '-m', 'unittest', '-q', target],
                          env=env, capture_output=True, text=True, timeout=600)
    case.assertEqual(done.returncode, 0, done.stderr[-2000:])
    case.assertRegex(done.stderr, rf'\bRan {expected_count} tests?\b')
    case.assertNotIn('skipped=', done.stderr)
