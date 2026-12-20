"""Shared W04 finite-region flexure policy and exterior-load test fixtures.
SPDX-License-Identifier: AGPL-3.0-only
"""
from atlas_tectonics import (FlexureParameters, FlexureBoundary1D, W04ExteriorLoads,
    W04SupportPolicy)

SOURCE = 'synthetic finite-region integration control'
ELASTIC = FlexureParameters('regional-control', SOURCE, 1584000., 1., 0., 3300., 10.)  # alpha=2m
CONTINUOUS = W04SupportPolicy(SOURCE, 'continuous-plate', 'flexure', 0., 100., .1, .01,
    ELASTIC, FlexureBoundary1D('continuous', 'continuous', SOURCE), 0.)


def exterior(state, left=(), right=(), far=(0.,0.), bounds=(0.,0.), source=SOURCE):
    return W04ExteriorLoads(state,left,right,far_left_pa=far[0],far_right_pa=far[1],
        omitted_left_bound_pa=bounds[0],omitted_right_bound_pa=bounds[1],source_id=source)
