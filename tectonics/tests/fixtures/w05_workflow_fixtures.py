"""Shared W05 crustal extension workflow test fixtures.
SPDX-License-Identifier: AGPL-3.0-only
"""
import math

import numpy as np

from atlas_tectonics import (ColumnGrid1D, ExtensionSupportPolicy, FlexureParameters,
    ListricGeometry, MaterialCohort, PreparedListricExtension)


POLICY = ExtensionSupportPolicy(FlexureParameters('synthetic-elastic', 'workflow control',
    12., 1., 0., 4., 1.), 2., .5, .2, 1e-5, 'synthetic-support')


def extension_motion(context, budget, **changes):
    args = dict(velocity_m_s=.2, density_kg_m3=2., width_m=2.,
        cohorts=(MaterialCohort('a', 'rock', 'source-a', -5.),
                 MaterialCohort('b', 'rock', 'source-b', None)), fractions=(.25, .75),
        time_s=0., epoch_id='test-epoch', datum_id='initial-flat-surface', source_id='test-extension',
        backend='reference', context=context, budget=budget)
    args.update(changes)
    return PreparedListricExtension(ColumnGrid1D(np.linspace(-16., 24., 81), frame_id='test-frame'),
        ListricGeometry(10., 3., math.atan(1.5), 0., 'test-geometry'), **args)
