"""Next same-parent force driver from one candidate interval's component masks.

The first proposal of an accepted clock uses the current geometry: its Q2 trace
is constrained by every component mask AS IT IS at the start. Where the two
plate fields are discontinuous on a prescribed native wall, that trace cannot
equal either rigid field pointwise, and material first exposed during the
interval has no start mask at all. ``PreparedDifferentialIteration`` therefore
admits a later driver built from the PRECEDING proposal's time-integrated
masks. This factory builds exactly that driver with the same accepted-start
pressure, authored force, exterior balance and angular subspace; nothing is
fitted to a result and no FE error enters a volume or stream bound.
SPDX-License-Identifier: AGPL-3.0-only
"""
from contextlib import contextmanager, nullcontext
from fractions import Fraction as Q

from atlas_tectonics.integration.geometry import differential_geometry as G
from atlas_tectonics.integration.geometry import differential_trace as T
from atlas_tectonics.integration.coupling import regional_driving as R
from atlas_tectonics.integration.geometry import volume as V
from atlas_tectonics.integration.geometry import wall_measures as W
from atlas_tectonics._private.integration.coupling.initial_pressure_force import trace_moment_width


def interval_predictor(case, *, network, current, prototype, forcing, exterior, prepared, pressure,
                       plates, boundary, basis, global_basis, force_control, endpoint_checkpoints=None):
    """Return ``build(interval, partition, stream_width)``, a driver context.

    Moment width, leaf ceiling, FE error/work bounds and map/constraint sources
    are those of the current-geometry driver. ``stream_width`` is the candidate
    interval's own predeclared stream allowance, as for the final trace.
    """
    budget = case['budget']

    def predictor_trace(interval, partition, stream_width, *, _interval_record=None):
        """The predictor's trace; its inputs are retained first and a refusal keeps its query."""
        from atlas_tectonics._private.integration.runtime_continuation_control import _retain_trace_failure, _retain_trace_inputs
        with (nullcontext((_interval_record, lambda: None)) if _interval_record is not None
              else G._OwnedDecode(interval, budget, category='predictor-interval-record')) as (record, _):
            dt = W._decode(record['duration_s'])
            moment_width = trace_moment_width(case['native'], duration_s=dt)
            _retain_trace_inputs(None, partition,
                case['volume_map'], dict(plate_ids=list(plates), endpoint=None, open_side='z0',
                max_moment_width=V._encoded(moment_width), max_volume_width=V._encoded(Q(stream_width)), max_leaves=64,
                interval_predictor=True), budget, name='predictor-trace-inputs',
                scope='inputs of a same-parent interval-predictor trace over one candidate interval')
            try:
                return T.PreparedDifferentialTrace(prototype, case['volume_map'], interval,
                    V.RadialLayer(*case.get('radial_layer', (10, 0, 3)), budget=budget), network=network, plate_ids=plates,
                    endpoint=None, open_side='z0', max_moment_width=moment_width,
                    max_volume_width=stream_width, max_leaves=64, component_partition=partition,
                    interval_predictor=True, force_geometry=current, budget=budget,
                    geometry_record=record, endpoint_checkpoints=endpoint_checkpoints)
            except Exception as error:
                _retain_trace_failure(error, 'predictor-component-moment-failure')
                raise

    @contextmanager
    def build(interval, partition, stream_width, *, _interval_record=None):
        trace = predictor_trace(interval, partition, stream_width, _interval_record=_interval_record)
        _interval_record = None
        with trace, \
             T.DifferentialPlateBoundaryLift(network, prototype, case['volume_map'], trace,
                boundary.boundary_id, angular_rate_basis=basis,
                map_source='actual complete material component masks',
                constraint_source=force_control.constraint_source,
                **T.REPORT_ONLY_TRACE_LIMITS, budget=budget) as lift, \
             R.PreparedRegionalDriving(network, forcing, exterior, prepared, lift, budget=budget,
                differential_pressure=pressure, pressure_native=prototype,
                global_angular_rate_basis=global_basis,
                global_constraint_source=force_control.constraint_source) as driver:
            yield driver
    return build
