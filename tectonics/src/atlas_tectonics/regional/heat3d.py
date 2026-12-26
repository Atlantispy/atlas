"""The regional heat plan recorded in saved runs, and the cancel check heat code shares.

SPDX-License-Identifier: AGPL-3.0-only

Joined heat operators do the conduction. This module keeps the plan's definition,
because saved plan IDs contain it.
"""
from __future__ import annotations

import math

import numpy as np

from atlas_tectonics._validation import TectonicsError, scalar
from . import execution3d as mechanics3d
from .separable3d import separable_bytes
from atlas_tectonics.integration.resources import check_event_or_callable, select_budget
from atlas_tectonics.integration.reuse import content_record
from atlas_tectonics.mechanics.stokes_execution import _factored_scale


def _cancel(cancel):
    check_event_or_callable(cancel, '3D regional heat advance cancelled')


class PreparedRegionalHeat3D:
    """Heat grid, properties and memory booking; it solves nothing.

    The booking still covers the solver this plan once held. The memory left over
    decides which mechanics solvers a plan admits, and saved plan IDs record that.
    """

    def __init__(self, cells, lengths_m, heat_capacity_j_m3_k,
                 conductivity_w_m_k, *, budget=None):
        if (type(cells) not in (tuple, list) or len(cells) != 3
                or any(type(n) is not int or n < 1 for n in cells)):
            raise TectonicsError('3D heat grid needs three integer cell counts of at least 1')
        lengths = tuple(scalar(v, 'length', positive=True) for v in lengths_m)
        capacity = scalar(heat_capacity_j_m3_k, 'volumetric heat capacity', positive=True)
        conductivity = scalar(conductivity_w_m_k, 'conductivity', positive=True)
        self._closed = False
        self._guard = None
        self._resource = select_budget(budget)
        guard = self._resource.reserve(2*1024**2+2048*math.prod(cells)+separable_bytes(cells),
                                       category='regional-heat3d-plan')
        guard.__enter__()
        self._guard = guard
        try:
            spacing = tuple(_factored_scale(np.asarray([v]), (), (float(n),), 'cell spacing').item()
                            for v, n in zip(lengths, cells))
            volume = _factored_scale(np.asarray([1.]), spacing, (), 'cell volume').item()
            self._definition = dict(schema='atlas.regional-heat3d-plan.v1',
                cells=list(cells), lengths_m=list(lengths),
                heat_capacity_j_m3_k=capacity, conductivity_w_m_k=conductivity,
                cell_volume_m3=volume,
                # Saved plan IDs include this text and the limits below; the step they described is gone.
                method='cell-centred finite volume; backward Euler; sparse LU',
                boundary_convention='positive outward flux; face temperature at half-cell distance',
                enthalpy_convention='constant volumetric capacity times cell volume times kelvin',
                linear_relative_tolerance=1e-11, energy_relative_tolerance=1e-11,
                automatic_substeps=False)
            self.plan_id = mechanics3d._hash(content_record(self._definition))
            self._verify()
        except BaseException:
            self.close()
            raise

    def _verify(self):
        if self._closed:
            raise TectonicsError('3D heat plan is closed')

    def descriptor(self):
        self._verify()
        # Reuse the same canonical JSON representation as the regional solver.
        import json
        return json.loads(mechanics3d._json(self._definition))

    def statistics(self):
        return dict(budget=self._resource.statistics())

    def close(self):
        if getattr(self, '_closed', True):
            return
        self._closed = True
        if self._guard is not None:
            self._guard.__exit__(None, None, None); self._guard = None

    def __enter__(self):
        self._verify()
        return self

    def __exit__(self, *_):
        self.close()
