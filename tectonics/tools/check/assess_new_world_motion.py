"""Read-only, length-weighted diagnostics of retained initial plate motion.

SPDX-License-Identifier: AGPL-3.0-only
These diagnostics describe WORKING NON-CANON kinematics, not realism acceptance.
No world, Euler fit, time evolution or absolute-arrow comparison is produced.
"""
from __future__ import annotations

if __name__ == '__main__' and not __package__:
    import sys as _script_sys
    from pathlib import Path as _ScriptPath

    _script_sys.path.insert(0, str(_ScriptPath(__file__).resolve().parents[3]))

import argparse
import json
import math

import numpy as np

from tectonics.tools.run.new_world_contract import ContractError
from tectonics.tools.run.new_world_motion import (
    YEAR, _arc, _opening_breaks, _opening_uncertainty,
    _speed_integral, _speed_parts,
)

SCHEMA = 'atlas.initial-motion-assessment.v1'
def _fail(message):
    raise ContractError('MOTION_ASSESSMENT_REFUSED', message)


def assess_motion(atlas, motion, *, validation='in-memory-motion'):
    """Assess an existing atlas and WorldMotion without solving or changing either.

    Fractions derive from Euler differences, not unchecked saved regime labels.
    Stationary length is included in unresolved and excluded from obliquity.
    """
    record = motion.descriptor()
    radius = atlas.sphere.radius_m
    edges = {}
    normal_terms, shear_terms, full_terms, angles = [], [], [], []
    totals = {key: [] for key in ('extension', 'shortening', 'unresolved')}
    try:
        angular = record['angular_velocities_rad_s']
        angular = {p: np.asarray(w, dtype=float) for p, w in angular.items()}
        for index in atlas.interplate_edges:
            index = int(index)
            edge = atlas.edge(index)
            a, b = atlas.vertex_directions[atlas.edge_vertices[index]]
            u, left, angle = _arc(a, b)
            delta = angular[edge.right_plate_id]-angular[edge.left_plate_id]
            basis, weights = _speed_parts(a, u, 0., angle)
            # Positive terms avoid cancellation when normal motion is tiny.
            normal_terms.append(math.fsum(w*float(delta @ v)**2
                                          for v, w in zip(basis[:2], weights[:2])))
            shear_terms.append(angle*float(delta @ left)**2)
            full_terms.append(_speed_integral(delta, a, u, 0., angle))
            angles.append(angle)
            A, B = radius*float(delta @ u), -radius*float(delta @ a)
            # A relative-rotation envelope is independent of a common frame
            # rotation. It is numerical ambiguity, not a transform speed gate.
            uncertainty = _opening_uncertainty(np.zeros(3), delta, radius, angle)
            if math.hypot(A, B) <= uncertainty:
                totals['unresolved'].append(angle)
            else:
                breaks = [0.] + _opening_breaks(A, B, angle) + [angle]
                for lo, hi in zip(breaks, breaks[1:]):
                    mid = .5*(lo+hi)
                    key = 'extension' if A*math.cos(mid)+B*math.sin(mid) > 0. else 'shortening'
                    totals[key].append(hi-lo)
            edges[index] = (edge, a, u, left, angle, delta)
        segments = record['segments']
        sampled, stationary, zero_midpoint = [], [], []
        for segment in segments:
            index = segment['edge_index']
            lo, hi = segment['start_fraction'], segment['end_fraction']
            edge, a, u, left, angle, delta = edges[index]
            is_stationary = bool(np.all(delta == 0.))
            span_angle = (hi-lo)*angle
            if is_stationary:
                stationary.append(span_angle)
                continue
            mid = .5*(lo+hi)*angle
            normal = float(delta @ u)*math.cos(mid)-float(delta @ a)*math.sin(mid)
            shear = float(delta @ left)
            if math.hypot(normal, shear) == 0.:
                zero_midpoint.append(span_angle)
                continue
            sampled.append((span_angle, math.degrees(math.atan2(abs(shear), abs(normal)))))
        total_angle = math.fsum(angles)
        factor = radius*YEAR*100.
        rms = {name: factor*math.sqrt(math.fsum(values)/total_angle)
               for name, values in (('normal', normal_terms), ('shear', shear_terms), ('relative', full_terms))}
        sample_angle = math.fsum(w for w, _ in sampled)
        result = dict(schema=SCHEMA, status='WORKING NON-CANON',
            scientific_status='DIAGNOSTICS_NOT_REALISM_ACCEPTANCE', motion_id=motion.motion_id,
            atlas_id=atlas.atlas_id, geometry_id=atlas.geometry_id, validation=validation,
            interplate_edge_count=len(edges), segment_count=len(segments),
            boundary_length_m=radius*total_angle,
            boundary_length_fractions={key: math.fsum(values)/total_angle for key, values in totals.items()},
            fractions_method='Exact Euler-derived normal zero crossings weighted by spherical arc length; unresolved includes stationary.',
            unresolved_method='Normal amplitude within the relative-rotation round-off envelope; not a physical transform threshold.',
            boundary_rms_cm_year=rms,
            rms_method='Analytic great-circle integrals of squared relative normal, shear and full speed; all boundary length.',
            obliquity=dict(method='MIDPOINT_APPROXIMATION_LENGTH_WEIGHTED',
                convention='0 degrees is normal motion; 90 degrees is shear; sign is discarded.',
                mean_degrees=None if not sampled else math.fsum(w*v for w, v in sampled)/sample_angle,
                sample_count=len(sampled), included_length_m=radius*sample_angle,
                excluded_stationary_segment_count=len(stationary),
                excluded_stationary_length_m=radius*math.fsum(stationary),
                excluded_zero_speed_midpoint_count=len(zero_midpoint),
                excluded_zero_speed_midpoint_length_m=radius*math.fsum(zero_midpoint)),
            limitations=[
                'Midpoint obliquity can change with segmentation; exact RMS is subdivision invariant.',
                'Saved regime and opening labels are not used; numerical unresolved classification uses relative rotation only.',
                'Only relative motion is compared; a common reference-frame rotation cancels.',
                'Descriptive initial kinematics do not establish geological realism or finite-time stability.'])
        return result
    except (KeyError, TypeError, ValueError, IndexError, OverflowError) as exc:
        if isinstance(exc, ContractError):
            raise
        _fail('Invalid or non-finite motion assessment inputs.')


def assess_project(path):
    """Reopen one saved native project read-only; never repeat generation."""
    from tectonics.tools.run.new_world_project import load_project
    project = load_project(path)
    if project.motion is None:
        _fail('The saved project has no initial motion.')
    return assess_motion(project.atlas, project.motion, validation='saved-project')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', help='Existing saved native world project; opened read-only.')
    args = parser.parse_args(argv)
    print(json.dumps(assess_project(args.project), sort_keys=True, indent=2, allow_nan=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
