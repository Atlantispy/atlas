"""Shared seeded-world settings builder for pre-mechanics and save/Stokes tests.
SPDX-License-Identifier: AGPL-3.0-only
"""
from atlas_shared.execution.world_spec import RULES


def world(plates=3, radius=100.0, **changes):
    raw = dict(kind='seeded-planetary-partition', radius_m=radius, seed=42, plate_count=plates,
               collar_cells=[2, 2, 2], boundary_classification_rule=RULES[plates])
    raw.update(changes)
    return raw
