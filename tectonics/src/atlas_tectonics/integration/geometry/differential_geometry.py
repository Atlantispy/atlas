"""Certified differential rigid-plate ownership and physical wall measures.

This is geometry, not an I03 material advance.  Actual material moves with its
own plate; ridge, overriding and transform-carrier boundaries have separate
trajectories.  Named vertices and an orientation-certified spherical fan give
the instantaneous ownership partition.  A material patch is clipped by that
partition, never replaced by the moving sampling face's average inventory.

The first supported family has exactly coaxial angular velocities (arbitrary
axis, including tilted axes), rigid boundary paths, and no topology events.
The restriction preserves the existing I03 finite ridge rule exactly in the
mathematical rotation group.  Noncommuting paths are not silently averaged.
All curved/time measurement error is enclosed and caller-budgeted.  No stock,
constitutive field, source reservoir or native velocity is changed here.
SPDX-License-Identifier: AGPL-3.0-only
"""
from atlas_shared.exact.accounting import work_bytes as _wp23_work_bytes
from atlas_shared.exact.exact_arithmetic import reduced_fraction as _wp23_fraction
from atlas_shared.execution.budgets import _preserve_workspace, _workspace
from atlas_shared.execution.memo import BoundedLRUMemo
from atlas_shared.formulas import counting as _counting
from atlas_shared.formulas import geometry_pose as _geometry_pose
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from atlas_shared.execution.profiling import inclusive_timing
from fractions import Fraction as Q
import hashlib
import heapq
import json
import marshal
import math
import sys
import threading
import weakref
from time import perf_counter
from typing import Any, cast
from atlas_tectonics._exact_runtime import selected as _exact_backend
from atlas_tectonics._private.integration.geometry import live_spatial_patch as LIVE_SPATIAL
from itertools import chain, pairwise, product
from contextlib import ExitStack, closing, contextmanager, nullcontext

import numpy as np

from . import sphere as S
from atlas_tectonics.integration import transfer as T
from . import volume as V
from . import volume_overlap as O
from . import volume_bounds as B
from . import sphere_quadrature as SQ
from atlas_tectonics.integration.geometry.cone_intervals import (
    _cone_cross_bounds as _cross_bounds,
    _cone_dot_bounds as _dot_bounds,
    _cone_product as _product,
)
from . import wall_measures as W
from atlas_tectonics.planet.geometry import _limits
from atlas_shared.execution.budgets import MemoryLimitError, WorkBudget
from atlas_tectonics.integration.resources import canonical_json, json_sha256
from atlas_tectonics._validation import effort_paths as _paths, without_effort as _without
from atlas_tectonics.integration.reuse import content_record


SCHEMA = 'atlas.differential-physical-geometry.v1'
MEASURE_SCHEMA = 'atlas.differential-physical-wall.v1'
TRACE_SAVE_SCHEMA = 'private.completed-trace-measure.v1'
TRACE_SAVE_CONTRACT = 'atlas.trace-measure-save.v1'
PSUP_SAVE_SCHEMA = 'private.completed-partition-physical-support.v1'
PSUP_SAVE_CONTRACT = 'atlas.partition-physical-support-save.v1'
MAX_PSUP_PAYLOAD = 16 << 20
_EMPTY_PSUP = object()


def _canonical_polys(declarations):
    return [[[i, j, _qtext(q)] for (i, j), q in sorted(poly.items())] for poly in _polynomials(declarations)]


def _saved_trace_measure(saves, request, inputs, budget, compute):
    """Look up a completed trace DifferentialMeasure before integrating; hold met misses for a grouped save."""
    if saves is None:
        return compute()
    from atlas_tectonics.integration import endpoint_checkpoints as EC
    # #115: published in groups, not one synced write a measure; the stage that asks flushes at its end
    trace_log = saves.family_log('trace', TRACE_SAVE_SCHEMA, TRACE_SAVE_CONTRACT, hold_entries=EC.HOLD_ENTRIES)
    limits = EC._ledger_limits(budget)

    def _restore(payload):
        with ExitStack() as held:
            held.enter_context(budget.reserve(EC.validation_capacity(payload), category='trace-checkpoint-validation'))
            record = json.loads(payload)
            work = record['work_units']
            if budget.max_predicate_work_units is None:
                held.enter_context(budget.reserve(32*work, category='trace-checkpoint-work-envelope'))
            else:
                held.enter_context(budget.reserve_predicate_work(work, category='trace-checkpoint-work-envelope'))
            return _issue(DifferentialMeasure, record, budget, _encoded=payload)

    hit = trace_log.get(request, budget, inputs=inputs, ledger_ancestry=limits, restore=_restore)
    if hit is not None:
        return hit
    measure = compute()
    if getattr(measure, '_met', None) is True:
        trace_log.put(request, measure._json, inputs=inputs, ledger_ancestry=limits,
                      work_units=measure._work_units, budget=budget)
    return measure


def _restore_psup_row(payload, budget):
    if payload == b'{"empty":true}':
        return _EMPTY_PSUP
    from atlas_tectonics.integration import endpoint_checkpoints as EC
    from atlas_tectonics.integration.parallel import results as RS
    from atlas_tectonics._private.integration.geometry.live_partition_patch import owned_support
    decoded = RS.decoded_capacity(payload)
    with budget.reserve(RS._validation_bytes(len(payload), decoded), category='psup-checkpoint-validation'):
        row = json.loads(payload)
    if type(row) is not dict or type(row.get('components')) is not list or not row['components']:
        raise EC.CheckpointRefused('saved partition support row is malformed')
    return owned_support(row, budget, decoded=decoded)


def _restore_scratch(*records, widest=0):
    """Peak codec work, not another reservation of caller-owned parsed graphs.

    Restore hashes/encodes one body or support at a time. Four times its input
    width covers the canonical ASCII string/bytes, encoder pieces and sorting
    work (including JSON escaping); descriptors' other parsed supports remain
    the caller's live input, not eight new object graphs created here.
    ``widest`` is the already measured width of a record the caller left out.
    """
    from atlas_tectonics.integration.coupling.regional_inventory import _width
    return 65536+4*max(widest, max(map(_width, records), default=0))


def _record_hash(record):
    """Canonical identity without retaining a second full encoded record."""
    digest = hashlib.sha256()
    encoder = json.JSONEncoder(sort_keys=True, separators=(',', ':'), allow_nan=False)
    for chunk in encoder.iterencode(record):
        digest.update(chunk.encode())
    return digest.hexdigest()


def _vec(value):
    return tuple(W._q(v) for v in value)


def _store_vec(value):
    return [V._encoded(v) for v in value]


def _load_vec(value):
    return tuple(W._decode(v) for v in value)


def _scale_ray(value):
    value = _vec(value)
    scale = max(map(abs, value))
    return tuple(v/scale for v in value)


def _effort_hash(record, listed, encoded, budget=None):
    filtered = _without(record, listed)
    if LIVE_SPATIAL._CODE_KEYS.search(encoded) is not None:
        filtered = content_record(filtered)
    if budget is not None and len(encoded) <= 262144:
        # The encoder briefly holds a string and bytes. A tight ledger keeps the streaming path.
        with budget.try_reserve(65536 + 6*len(encoded), category='differential-effort-encoding') as funded:
            if funded:
                return hashlib.sha256(canonical_json(filtered)).hexdigest()
    return _record_hash(filtered)


_WORKER_MEASURE = threading.local()


@contextmanager
def _defer_worker_measure_id():
    """A worker returns a measure's bytes only: leave its id to whoever adopts them (_effort_id makes it on demand)."""
    before, _WORKER_MEASURE.on = getattr(_WORKER_MEASURE, 'on', False), True
    try:
        yield
    finally:
        _WORKER_MEASURE.on = before


def _issue(cls, record, budget, endpoint=None, *, _encoded=None, _supports=None):
    encoded = canonical_json(record) if _encoded is None else _encoded
    # The issued object retains ONE immutable byte buffer, not four decoded
    # copies. Codec/input work belongs to the issuing operation; fixed capacity
    # covers the small handle, byte header, finalizer and reservation metadata.
    # Direct partitions also own one tuple slot per issued support, including on restore.
    slots = 8*len(_supports) if _supports is not None else 0
    lease = budget.reserve(8192+len(encoded)+slots, category='differential-geometry-retained')
    lease.__enter__()
    try:
        result = object.__new__(cls)
        object.__setattr__(result, '_json', encoded)
        object.__setattr__(result, '_resource', budget)
        effort = getattr(cls, '_EFFORT', None)
        if effort is not None and not (cls is DifferentialMeasure and getattr(_WORKER_MEASURE, 'on', False)):
            object.__setattr__(result, effort[0], _effort_hash(record, effort[1], encoded, budget))
        if cls is DifferentialMeasure and type(record.get('work_units')) is int and type(record.get('met')) is bool:
            object.__setattr__(result, '_work_units', record['work_units'])
            object.__setattr__(result, '_met', record['met'])
        if cls is DifferentialInterval:
            object.__setattr__(result, '_endpoint', endpoint)
        if _supports is not None:
            object.__setattr__(result, '_supports', tuple(_supports))
        weakref.finalize(result, lease.__exit__, None, None, None)
        return result
    except BaseException:
        lease.__exit__(None, None, None)
        raise


def _effort_id(obj, decoded=None):
    """A-15: sha256 of the record without its counts of work (cls._EFFORT); the stored bytes keep them. Made once."""
    slot, listed = obj._EFFORT
    try:
        return getattr(obj, slot)
    except AttributeError:
        # A routing caller may already hold this issued measure's decoded row.
        with obj._resource.reserve(65536+4*len(obj._json), category='differential-effort-id'):
            if decoded is None:
                decoded = json.loads(obj._json)
            value = _effort_hash(decoded, listed, obj._json, obj._resource)
        object.__setattr__(obj, slot, value)
        return value


def _memo_id(obj, slot):
    # _json is immutable and set once at issue, so its digest never changes.
    try:
        return getattr(obj, slot)
    except AttributeError:
        value = hashlib.sha256(obj._json).hexdigest()
        object.__setattr__(obj, slot, value)
        return value


def _decoded_capacity(obj):
    """Cached non-identity decoded-graph capacity for an immutable _json record."""
    try:
        return obj._decoded_capacity
    except AttributeError:
        from atlas_tectonics.integration.coupling.routing_views import _decoded_json_capacity
        value = _decoded_json_capacity(obj._json)
        object.__setattr__(obj, '_decoded_capacity', value)
        return value


def _attach_failure_owner(error, stack):
    """Append a live ExitStack owner to an escaping error without overwriting prior owners."""
    from atlas_tectonics.integration.coupling.routing_views import _FailureOwner
    owners = getattr(error, '_face_read_owners', ())
    error._face_read_owners = (*owners, _FailureOwner(stack))


class _OwnedDecode:
    """Decode geometry.record() with transient workspace + one retained graph lease.

    Never retains a reference to the decoded record. Returns (record, release) from __enter__;
    after release() closes the lease early, a later error attaches nothing. On an escaping error
    while still open, appends RV._FailureOwner to error._face_read_owners (never overwriting
    existing owners).
    """
    __slots__ = ('_geometry', '_budget', '_category', '_stack')

    def __init__(self, geometry, budget, category='geometry-record'):
        self._geometry = geometry
        self._budget = budget
        self._category = category
        self._stack = None

    def __enter__(self):
        from atlas_tectonics.integration.coupling.routing_views import _decode_workspace
        stack = ExitStack()
        geometry, budget, category = self._geometry, self._budget, self._category
        self._geometry = self._budget = self._category = None
        with budget.reserve(_decode_workspace(geometry._json), category='geometry-decode'):
            stack.enter_context(budget.reserve(geometry.decoded_capacity, category=category))
            try:
                record = geometry.record()
            except BaseException as error:
                _attach_failure_owner(error, stack.pop_all())
                raise
        self._stack = stack
        return record, self.release

    def release(self):
        stack = self._stack
        if stack is not None:
            self._stack = None
            stack.close()

    def __exit__(self, kind, error, tb):
        stack = self._stack
        if stack is None:
            return False
        self._stack = None
        if error is None:
            stack.close()
        else:
            _attach_failure_owner(error, stack.pop_all())
        return False


@dataclass(frozen=True, slots=True, weakref_slot=True, init=False)
class DifferentialInterval:
    _json: bytes = field(repr=False)
    _resource: object = field(repr=False, compare=False)
    _endpoint: object = field(repr=False, compare=False)
    _interval_id: str = field(repr=False, compare=False)
    _decoded_capacity: int = field(repr=False, compare=False)
    _EFFORT = ('_interval_id', _paths('orientation_work_units'))

    def __init__(self, *args, **kwargs):
        raise TypeError('DifferentialInterval is issued by prepare_differential_interval')

    @property
    def interval_id(self):
        return _effort_id(self)

    @property
    def decoded_capacity(self):
        return _decoded_capacity(self)

    @property
    def endpoint_network(self):
        """Validated I03 GEOMETRY ONLY; no stale source material accompanies it."""
        return self._endpoint

    def record(self):
        return json.loads(self._json)

    def descriptor(self):
        return dict(interval_id=self.interval_id, **self.record())

    @classmethod
    def restore(cls, record, endpoint_network, *, budget):
        """Restore trusted source-bound CAS evidence, without advancing motion.

        The endpoint is separately restored by S.restore_network, including its
        original arrays/topology checks. This is not an authoring/certification
        route for arbitrary JSON: the workflow's immutable CAS/source binding
        authenticates the retained interval and endpoint bytes.
        """
        with budget.reserve(_restore_scratch(record), category='differential-interval-restore'):
            body = {k: v for k, v in record.items() if k != 'interval_id'}
            segments = body.get('trajectory', {}).get('segments')
            if (type(segments) is not list or not segments or W._hash(segments) != body.get('trajectory_id') or
                    W._hash(segments[:-1]) != body.get('prior_trajectory_id') or
                    body.get('endpoint_network_id') != endpoint_network.network_id or
                    W._decode(body['end_time_s']) != Q(endpoint_network.time_s) or
                    W._decode(body['radius_m']) != Q(endpoint_network.sphere.radius_m)):
                raise V.VolumeError('stored differential endpoint or trajectory prefix differs')
            return _issue(cls, body, budget, endpoint_network)


@dataclass(frozen=True, slots=True, weakref_slot=True, init=False)
class DifferentialMeasure:
    _json: bytes = field(repr=False)
    _resource: object = field(repr=False, compare=False)
    _received_decode_size: int = field(repr=False, compare=False)
    _measure_id: str = field(repr=False, compare=False)
    _work_units: int = field(repr=False, compare=False)
    _met: bool = field(repr=False, compare=False)
    _EFFORT = ('_measure_id', _paths('work_units', 'leaves', 'segments.*.leaves', 'moving_interface_moments.attempt_leaves'))

    def __init__(self, *args, **kwargs):
        raise TypeError('DifferentialMeasure is issued by a differential physical query')

    @property
    def measure_id(self):
        return _effort_id(self)

    def record(self):
        return json.loads(self._json)


@dataclass(frozen=True, slots=True, weakref_slot=True, init=False)
class DifferentialBoundaryPose:
    """One actual rigid boundary pose, not an averaged global material pose."""
    _json: bytes = field(repr=False)
    _resource: object = field(repr=False, compare=False)
    _pose_id: str = field(repr=False, compare=False)
    _EFFORT = ('_pose_id', _paths('work_units'))

    def __init__(self, *args, **kwargs):
        raise TypeError('boundary poses are issued by posed_boundary')

    @property
    def pose_id(self):
        return _effort_id(self)

    def record(self):
        return json.loads(self._json)


@dataclass(frozen=True, slots=True, weakref_slot=True, init=False)
class DifferentialSupport:
    """Issued convex angular components, not unlocated or surrogate stock."""
    _json: bytes = field(repr=False)
    _resource: object = field(repr=False, compare=False)
    _compact_ref: object = field(repr=False, compare=False)
    _support_id: str = field(repr=False, compare=False)
    _decoded_capacity: int = field(repr=False, compare=False)
    _v2_memo_key: object = field(repr=False, compare=False)

    def __init__(self, *args, **kwargs):
        raise TypeError('DifferentialSupport is issued by partition_physical_support')

    @property
    def support_id(self):
        return _memo_id(self, '_support_id')

    @property
    def decoded_capacity(self):
        return _decoded_capacity(self)

    def record(self):
        return json.loads(self._json)


@dataclass(frozen=True, slots=True, weakref_slot=True, init=False)
class CurrentGeometry:
    """One instantaneous owned geometry; declares NO material velocity."""
    _json: bytes = field(repr=False)
    _resource: object = field(repr=False, compare=False)
    _geometry_id: str = field(repr=False, compare=False)
    _decoded_capacity: int = field(repr=False, compare=False)

    def __init__(self, *args, **kwargs):
        raise TypeError('CurrentGeometry is issued by prepare_current_geometry')

    @property
    def geometry_id(self):
        return _memo_id(self, '_geometry_id')

    @property
    def decoded_capacity(self):
        return _decoded_capacity(self)

    def record(self):
        return json.loads(self._json)

    def descriptor(self):
        return dict(geometry_id=self.geometry_id, **self.record())

    @classmethod
    def restore(cls, record, *, budget):
        """Restore immutable CAS geometry, not arbitrary new physical authoring."""
        with budget.reserve(_restore_scratch(record), category='differential-current-restore'):
            return _issue(cls, {k: v for k, v in record.items() if k != 'geometry_id'}, budget)


@dataclass(frozen=True, slots=True, weakref_slot=True, init=False)
class DifferentialPartition:
    """Complete source-owned spatial partition and its exact native contacts.

    Individual DifferentialSupports do not assert coverage. This issuer binds
    their disjoint source charts, complete owner/layer coverage and the aligned
    Cartesian subdivision. No stock or constitutive field is reconstructed.
    """
    _json: bytes = field(repr=False)
    _resource: object = field(repr=False, compare=False)
    _supports: tuple = field(repr=False, compare=False)
    _compact: object = field(repr=False, compare=False)
    _stream_query_counts: tuple = field(repr=False, compare=False)

    def __init__(self, *args, **kwargs):
        raise TypeError('DifferentialPartition is issued by prepare_differential_partition')

    @property
    def partition_id(self):
        compact = getattr(self, '_compact', None)
        return compact.partition_id if compact is not None else hashlib.sha256(self._json).hexdigest()

    @property
    def supports(self):
        return self._supports

    def record(self):
        return json.loads(self._json)

    def compact_view(self):
        from atlas_tectonics._private.integration.geometry.partition_native_patch import compact_view
        return compact_view(self)

    def legacy_record(self):
        from atlas_tectonics._private.integration.geometry.partition_native_patch import partition_fields
        compact = self.compact_view()
        return partition_fields(self, ()) if compact is None else compact.legacy_record()

    @classmethod
    def from_compact(cls, view, funding, collar, geometry, *, budget, _runtime_transfer=None):
        from atlas_tectonics._private.integration.geometry.partition_native_patch import admit_partition
        return admit_partition(cls, view, funding, collar, geometry, budget=budget, _runtime_transfer=_runtime_transfer)

    def descriptor(self):
        return dict(partition_id=self.partition_id, **self.record(),
                    supports=[s.record() for s in self.supports])

    @classmethod
    def restore(cls, record, funding, collar, geometry, *, budget, _runtime_transfer=None):
        """Restore source-bound CAS evidence; no geometry is re-integrated."""
        # The shallow header and support tuple contain references only. The
        # caller retains ownership/accounting of its decoded descriptor. Each
        # canonical support is issued sequentially and charged by _issue.
        raw_supports = record.get('supports')
        with budget.reserve(128+64*len(record)+16*len(raw_supports),
                            category='differential-partition-restore-containers'):
            body = {k: v for k, v in record.items() if k not in ('partition_id', 'supports')}
            with budget.reserve(_restore_scratch(body, *raw_supports), category='differential-partition-restore-codec'):
                supports = tuple(_issue(DifferentialSupport, r, budget) for r in raw_supports)
                return _issue(cls, body, budget, _supports=supports)


@dataclass(frozen=True, slots=True, weakref_slot=True, init=False)
class DifferentialInitialBounds:
    """Measured initial material geometry, before any future force or motion."""
    _json: bytes = field(repr=False)
    _resource: object = field(repr=False, compare=False)
    _bounds_id: str = field(repr=False, compare=False)
    _EFFORT = ('_bounds_id', _paths('cells.*.initial_accuracy.queries.*.work_units', 'cells.*.initial_accuracy.queries.*.leaves',
        'cells.*.initial_accuracy.query_count', 'cells.*.initial_accuracy.cumulative_leaf_units',
        'cells.*.initial_accuracy.cumulative_work_units'))

    def __init__(self, *args, **kwargs):
        raise TypeError('DifferentialInitialBounds is issued by enclose_initial_partition')

    @property
    def bounds_id(self):
        return _effort_id(self)

    def record(self):
        return json.loads(self._json)


def prepare_current_geometry(network, *, budget):
    """Initial/current geometry for the force lift before angular velocity exists.

    No future Motion, future clock or guessed zero physical rate is created.
    Zero in a ray's evaluator denotes fixed evaluation of THIS pose only.
    """
    points = {name: _scale_ray(tuple(float(q) for q in point))
              for name, point in zip(network.vertex_ids, network.vertex_direction)}
    rays = {'vertex:'+name: (point, (Q(0),)*3) for name, point in points.items()}
    fans = []
    with B._Arena(budget) as arena:
        for face in network.faces:
            ring = tuple(points[name] for name in face.vertex_ids)
            centre_id = 'face-centre:'+face.face_id
            rays[centre_id] = _scale_ray(tuple(sum(p[j] for p in ring) for j in range(3))), (Q(0),)*3
            for a, b in zip(face.vertex_ids, face.vertex_ids[1:]+face.vertex_ids[:1]):
                triangle = (centre_id, 'vertex:'+a, 'vertex:'+b)
                if not _orientation(triangle, rays, Q(0), Q(0), 0, arena):
                    raise V.VolumeError('current face needs a non-star-shaped exact ownership decomposition')
                fans.append(dict(face_id=face.face_id, plate_id=face.plate_id, ray_ids=triangle))
        record = dict(schema='atlas.differential-current-geometry.v1', network_id=network.network_id,
            sphere=network.sphere.descriptor(), time_s=_qtext(Q(network.time_s)),
            start_time_s=_qtext(Q(network.time_s)), end_time_s=_qtext(Q(network.time_s)),
            duration_s=_qtext(Q(0)), radius_m=_qtext(Q(network.sphere.radius_m)),
            plate_ids=list(network.plate_ids), rays={key: dict(direction=_store_vec(p),
                angular_velocity_rad_s=_store_vec(w)) for key, (p, w) in sorted(rays.items())},
            ownership_fans=fans, authority='instantaneous geometry only; no physical velocity or future interval')
    return _issue(CurrentGeometry, record, budget)


def current_geometry_from_interval(interval, *, budget):
    """Actual accepted endpoint with retained ray history and NO future rate.

    Sampling the rounded endpoint network anew would change the physical
    support. Instead, append the accepted current ray step to its exact symbolic
    prefix. A zero evaluator rate freezes that endpoint only; it is expressly
    not a declaration of future material velocity.
    """
    row = interval.record()
    duration = W._decode(row['duration_s'])
    rays = {}
    for key, ray in row['rays'].items():
        history = _history(ray.get('prior_rotations', ()))+((_load_vec(ray['angular_velocity_rad_s']), duration),)
        rays[key] = dict(direction=ray['direction'], angular_velocity_rad_s=_store_vec((Q(0),)*3),
                         prior_rotations=_history_record(history))
    boundaries = []
    for boundary in row['boundary_paths']:
        history = _history(boundary.get('prior_rotations', ()))+(
            (_load_vec(boundary['angular_velocity_rad_s']), duration),)
        boundaries.append(dict(boundary, prior_rotations=_history_record(history),
                               angular_velocity_rad_s=_store_vec((Q(0),)*3)))
    result = dict(schema='atlas.differential-current-geometry.v1', network_id=row['endpoint_network_id'],
        sphere=interval.endpoint_network.sphere.descriptor(), time_s=row['end_time_s'],
        start_time_s=row['end_time_s'], end_time_s=row['end_time_s'], duration_s=_qtext(Q(0)),
        radius_m=row['radius_m'], plate_ids=list(row['plate_angular_velocity_rad_s']), rays=rays,
        ownership_fans=row['ownership_fans'], accepted_interval_id=interval.interval_id,
        accepted_support_id=row['end_support_id'], accepted_trajectory_id=row['trajectory_id'],
        trajectory=row['trajectory'], boundary_paths=boundaries,
        authority='accepted physical ray prefix only; no future material velocity or resampling')
    return _issue(CurrentGeometry, result, budget)


def _sum(values):
    values = tuple(values)
    return sum(v[0] for v in values), sum(v[1] for v in values)


# Histories decoded in the current query: id(rows) -> (rows, tuple). Emptied by _unpack, or reset to an assembly's
# ray entries; the held rows keep ids unique.
_history_rows = {}
_history_lock = threading.Lock()


def _history(value, *, retain=True):
    entry = _history_rows.get(id(value))
    if entry is not None and entry[0] is value:
        return entry[1]
    history = tuple((_load_vec(row['angular_velocity_rad_s']), W._decode(row['duration_s'])) for row in value)
    if not retain:
        return history
    with _history_lock:
        _history_rows[id(value)] = (value, history)
        W._register_history(history, value)
    return history


def _history_record(value):
    return [dict(angular_velocity_rad_s=_store_vec(w), duration_s=_qtext(dt)) for w, dt in value]


def _ray_parts(value):
    return value[0], value[1], value[2] if len(value) > 2 else ()


def _ray_key(ray):
    """Canonical exact-rational key for a moving ray record."""
    return (_load_vec(ray['direction']),
            _load_vec(ray['angular_velocity_rad_s']),
            _history(ray.get('prior_rotations', ())))


_replay = W._replay


class _ComponentOwnerCache:
    """Bounded owner-lifetime pose, ray and rigid-plane reuse for one isolated support."""

    def __init__(self, budget):
        self.budget = budget
        self.poses, self.pose_bytes = {}, 0
        self.rays, self.ray_bytes = {}, 0
        self.planes = {}
        self.reserved_bytes = 0
        self.stack = ExitStack()

    def _admit(self, size):
        with ExitStack() as admission:
            if admission.enter_context(self.budget.try_reserve(size, category='component-owner-ray-cache')):
                self.stack.enter_context(admission.pop_all())
                self.reserved_bytes += size
                return True
        return False

    def admit_ray(self, key, answer, charges, query_size, owner_size, max_bytes):
        if owner_size > max_bytes-self.ray_bytes or not self._admit(owner_size):
            return False
        self.rays[key] = (key, answer, charges, query_size)
        self.ray_bytes += owner_size
        return True

    def admit_pose(self, key, answer, charges, ray_deps, query_size, owner_size, max_entries, max_bytes):
        if len(self.poses) >= max_entries:
            return False
        if owner_size > max_bytes-self.pose_bytes or not self._admit(owner_size):
            return False
        self.poses[key] = (answer, charges, ray_deps, query_size)
        self.pose_bytes += owner_size
        return True

    def keep_plane(self, name, plane):
        """Keep one cut's (decoded key, its scalars, rigid path) if there's room: components mostly share their cuts."""
        _, scalars, path = plane
        values = (*scalars, *(q for vector in path or () for q in vector))
        if name not in self.planes and self._admit(V._keep_bytes(values, 4+len(values))):
            self.planes[name] = plane

    def plane_path(self, name, constraint):
        plane = self.planes.get(name)
        if plane is None:
            from atlas_tectonics.integration.geometry.cone_zero import _key_scalars
            key = _constraint_key(constraint)
            plane = key, tuple(_key_scalars(key)), _rigid_plane_path(constraint, decoded_key=key)
            self.keep_plane(name, plane)
        return plane[2]

    def close(self):
        # Idempotent: called on normal __exit__ and again by the owner's ExitStack.
        self.rays.clear()
        self.poses.clear()
        self.planes.clear()
        self.ray_bytes = self.pose_bytes = 0
        self.stack.close()
        self.reserved_bytes = 0


class _ComponentRayCache:
    """Bounded exact-input poses retained only by one component-query arena."""
    MAX_ENTRIES = 256
    MAX_BYTES = 2 << 20

    def __init__(self, arena, *, _shared=None):
        self.owner, self.values, self.retained_bytes = arena, {}, 2048
        self.poses, self.pose_bytes = {}, 0
        self._shared = _shared
        # Fixed 64-bit metadata inside the existing 2048-byte allowance.
        # No operands/proof graph; levels >= 64 always recompute.
        self.declined_cone_levels = 0
        # Two bits only, within existing 2048-byte query metadata.
        self.impossible_pair_families = 0
        # At most129 bits, inside the original2048-byte metadata.
        self.split_axis_bits = 0
        self.stack = ExitStack()
        arena.stack.callback(self.close)
        self.stack.enter_context(arena.resource.reserve(2048, category='component-ray-cache'))

    def close(self):
        # Drop cached objects before returning their retained-capacity leases.
        self.values.clear()
        self.poses.clear()
        self._shared = None
        self.declined_cone_levels = 0
        # Two bits only, within existing 2048-byte query metadata.
        self.impossible_pair_families = 0
        # At most129 bits, inside the original2048-byte metadata.
        self.split_axis_bits = 0
        self.owner = None
        self.stack.close()

    def key(self, ray, omega, a, b, level, arena, prior):
        return (tuple(ray), tuple(omega), a, b, level,
                W._history_digest(prior) or tuple((tuple(w), duration) for w, duration in prior))

    def _ray_size(self, key, answer, prior):
        ray, omega, a, b, level = key[:5]
        point, error, boxes = answer
        values = (*ray, *omega, a, b, level,
                  *(v for w, duration in prior for v in (*w, duration)),
                  *point, error, *(v for pair in boxes for v in pair))
        return V._keep_bytes(values, 12+3*len(prior))

    def _mirror_ray(self, key, answer, query_size):
        if len(self.values) >= self.MAX_ENTRIES or query_size > self.MAX_BYTES-self.retained_bytes:
            return False
        self.values[key] = answer
        self.retained_bytes += query_size
        return True

    def retain(self, key, answer, prior, *, _size=None):
        if len(self.values) >= self.MAX_ENTRIES:
            return False
        size = self._ray_size(key, answer, prior) if _size is None else _size
        if size > self.MAX_BYTES-self.retained_bytes:
            return False
        self.stack.enter_context(self.owner.resource.reserve(size, category='component-ray-cache'))
        self.values[key] = answer
        self.retained_bytes += size
        return True

    def _replay_pose(self, arena, charges, ray_deps, shared):
        if ray_deps:
            rays = shared.rays
            for dep in ray_deps:
                if dep not in self.values:
                    canon_key, ray_answer, ray_charges, ray_size = rays[dep]
                    _replay(arena, ray_charges)
                    self._mirror_ray(canon_key, ray_answer, ray_size)
        _replay(arena, charges)

    def pose(self, name, constraint, time, level, arena):
        original = _constraint_pose is _ORIGINAL_CONSTRAINT_POSE
        fixed_plane = (original
                       and type(constraint) is dict
                       and constraint.get('kind') == 'fixed-plane'
                       and type(name) is str)
        key = name if fixed_plane else (name, time, level)
        shared = self._shared if original else None
        hit = self.poses.get(key)
        if hit is not None:
            if len(hit) == 3:
                answer, charges, ray_deps = hit
                self._replay_pose(arena, charges, ray_deps, self._shared)
            else:
                answer, charges = hit[0], hit[1]
                _replay(arena, charges)
            return answer
        if shared is not None:
            shared_hit = shared.poses.get(key)
            if shared_hit is not None:
                answer, charges, ray_deps, query_size = shared_hit
                self._replay_pose(arena, charges, ray_deps, shared)
                if len(self.poses) < self.MAX_ENTRIES and query_size <= self.MAX_BYTES-self.pose_bytes:
                    self.poses[key] = (answer, charges, ray_deps)
                    self.pose_bytes += query_size
                return answer
        if len(self.poses) >= self.MAX_ENTRIES:
            return _constraint_pose(constraint, time, time, level, arena)
        recorded = W._Charges(arena)
        recorded._component_ray_cache = self
        if shared is not None:
            recorded._ray_deps = []
            recorded._cacheable = True
        answer = _constraint_pose(constraint, time, time, level, recorded)
        normal, error, offset = answer
        values = (*normal, error, offset) if fixed_plane else (time, level, *normal, error, offset)
        charges = tuple(recorded.counts)
        query_size = V._keep_bytes(values, len(charges)+4)+4*len(name)
        if shared is not None and recorded._cacheable:
            ray_deps = tuple(recorded._ray_deps)
            owner_size = query_size + 128*(len(ray_deps)+1)
            if shared.admit_pose(key, answer, charges, ray_deps, query_size, owner_size, self.MAX_ENTRIES, self.MAX_BYTES):
                if query_size <= self.MAX_BYTES-self.pose_bytes:
                    self.poses[key] = (answer, charges, ray_deps)
                    self.pose_bytes += query_size
                return answer
        if query_size <= self.MAX_BYTES-self.pose_bytes:
            with ExitStack() as admission:
                if admission.enter_context(arena.resource.try_reserve(query_size, category='component-ray-cache')):
                    self.stack.enter_context(admission.pop_all())
                    self.poses[key] = (answer, charges)
                    self.pose_bytes += query_size
        return answer


def _component_point_pose(name, constraint, time, level, arena):
    cache = getattr(arena, '_component_ray_cache', None)
    if cache is None:
        return _constraint_pose(constraint, time, time, level, arena)
    return cache.pose(name, constraint, time, level, arena)


def _ray_box(ray, omega, a, b, level, arena, prior=()):
    cache = getattr(arena, '_component_ray_cache', None)
    recording = isinstance(arena, W._Charges)
    deps = getattr(arena, '_ray_deps', None) if recording else None
    shared = None if cache is None or (recording and deps is None) else cache._shared
    key = None if cache is None else cache.key(ray, omega, a, b, level, arena, prior)
    if cache is not None:
        if key in cache.values:
            if shared is not None and deps is not None:
                shared_hit = shared.rays.get(key)
                if shared_hit is not None:
                    canon_key = shared_hit[0]
                    if canon_key not in deps:
                        deps.append(canon_key)
                else:
                    arena._cacheable = False
            return cache.values[key]
        if shared is not None:
            shared_hit = shared.rays.get(key)
            if shared_hit is not None:
                canon_key, answer, ray_charges, query_size = shared_hit
                if deps is not None:
                    if canon_key not in deps:
                        deps.append(canon_key)
                    if cache._mirror_ray(canon_key, answer, query_size):
                        _replay(arena.arena, ray_charges)
                    else:
                        arena._cacheable = False
                        _replay(arena, ray_charges)
                else:
                    _replay(arena, ray_charges)
                    cache._mirror_ray(canon_key, answer, query_size)
                return answer
    counts = arena.counts if recording else None
    start = len(counts) if counts is not None else 0
    can_admit_ray = (shared is not None and len(shared.rays) < cache.MAX_ENTRIES
                     and shared.ray_bytes < cache.MAX_BYTES)
    ray_rec = W._Charges(arena) if can_admit_ray and not recording else None
    point, error = W._pose_vector(ray, omega, a, b, level, arena if ray_rec is None else ray_rec, prior)
    answer = point, error, tuple((v-error, v+error) for v in point)
    if cache is not None:
        if can_admit_ray:
            ray_charges = tuple(counts[start:]) if recording else tuple(ray_rec.counts)
            query_size = cache._ray_size(key, answer, prior)
            owner_size = query_size + 128*(1+len(ray_charges))
            if shared.admit_ray(key, answer, ray_charges, query_size, owner_size, cache.MAX_BYTES):
                if cache._mirror_ray(key, answer, query_size):
                    if deps is not None:
                        deps.append(key)
                        del counts[start:]
                elif deps is not None:
                    arena._cacheable = False
                return answer
            if deps is not None:
                arena._cacheable = False
            if cache.retain(key, answer, prior, _size=query_size) and counts is not None:
                del counts[start:]
            return answer
        if cache.retain(key, answer, prior):
            if counts is not None:
                del counts[start:]
        if deps is not None:
            arena._cacheable = False
    return answer


def _orientation(triangle, rays, a, b, level, arena):
    items = tuple(_ray_parts(rays[key]) for key in triangle)
    # A shared rigid rotation preserves the determinant and hemisphere exactly.
    if all((w, prior) == (items[0][1], items[0][2]) for _, w, prior in items):
        boxes = tuple(tuple((q, q) for q in ray) for ray, _, _ in items)
    else:
        boxes = tuple(_ray_box(ray, w, a, b, level, arena, prior)[2] for ray, w, prior in items)
    determinant = _dot_bounds(boxes[0], _cross_bounds(boxes[1], boxes[2]))[0]
    centre = tuple(_sum(box[j] for box in boxes) for j in range(3))
    hemisphere = min(_dot_bounds(box, centre)[0] for box in boxes)
    arena.work(256)
    return determinant > 0 and hemisphere > 0


def _pose_binding(rotation, omega, duration, arena):
    """Outward bound between true exponential and the stored I03 operator.

    This is tested against the existing I03 attachment band, not a new fitted
    tolerance.  It is retained separately from physical swept-volume bounds.
    """
    stored = rotation.apply(np.eye(3))
    error = Q(0)
    for j in range(3):
        axis = tuple(Q(k == j) for k in range(3))
        point, tail = W._pose_vector(axis, omega, duration, duration, 24, arena)
        error = max(error, sum(abs(q-Q(float(v))) for q, v in zip(point, stored[j]))+tail)
    if error > Q(S.ATTACHMENT_BAND_RAD):
        raise V.VolumeError('actual angular velocity does not represent the I03 endpoint within its unchanged attachment band')
    return error


def prepare_differential_interval(parent_network, motion, *, end_time_s,
                                  angular_velocity_by_plate_rad_s, max_leaves,
                                  budget, limits=None, prior_interval=None):
    """Issue the geometry-only coaxial successor and all-time ownership proof.

    `max_leaves` limits the common time partition used to prove positive fan
    orientation.  Exhaustion refuses; no event, gap, overlap or tiny face is
    discarded.  The original I03 endpoint validation is also required.
    """
    start, end = W._q(parent_network.time_s), W._q(end_time_s)
    duration = end-start
    omegas = {p: _vec(angular_velocity_by_plate_rad_s[p]) for p in parent_network.plate_ids}
    prior_record = None
    if prior_interval is not None:
        prior_record = prior_interval.record()
    limits = _limits(limits)
    moved = T._moved(parent_network, motion, None, limits, budget)
    endpoint = T._issued(parent_network, moved, float(end), motion.end_step, limits, budget, None)
    points = {name: _scale_ray(tuple(float(v) for v in point))
              for name, point in zip(parent_network.vertex_ids, parent_network.vertex_direction)}
    boundary_rows, boundary_omega, uses = [], {}, {}
    supplies = {(s.boundary_id, s.side): s.record() for s in motion.supplies}
    sinks = {s.boundary_id: s.record() for s in motion.sinks}
    stage = dict(motion.rotations)
    status = {name: (kind, q) for name, kind, q in moved.status}
    with B._Arena(budget) as arena:
        bindings = {p: _pose_binding(stage[p], omega, duration, arena) for p, omega in omegas.items()}
        for boundary in parent_network.boundaries:
            left, right = omegas[boundary.left_plate_id], omegas[boundary.right_plate_id]
            if boundary.kind == S.RIDGE:
                f = Q(boundary.accretion_fraction)
                w = tuple((1-f)*a+f*b for a, b in zip(left, right))
                rule = 'coaxial-existing-I03-relative-exponential-ridge'
            elif boundary.kind == S.TRENCH:
                w = right if boundary.subducting_side == 'left' else left
                rule = 'overriding-plate'
            elif left == right:
                w, rule = left, 'shared-plate-rotation'
            elif boundary.carrier_side is not None:
                w = left if boundary.carrier_side == 'left' else right
                rule = 'declared-transform-carrier'
            else:
                raise V.VolumeError('differential transform needs its original explicit carrier side')
            # `_moved` already validates the original C6 transform rule.
            from atlas_tectonics.kinematics import _restore_rotation
            binding = _pose_binding(_restore_rotation(status[boundary.boundary_id][1]), w, duration, arena)
            boundary_omega[boundary.boundary_id] = w
            for name in boundary.vertex_ids:
                uses.setdefault(name, []).append(w)
            boundary_rows.append(dict(boundary_id=boundary.boundary_id, kind=boundary.kind,
                left_plate_id=boundary.left_plate_id, right_plate_id=boundary.right_plate_id,
                subducting_side=boundary.subducting_side, carrier_side=boundary.carrier_side,
                vertex_ids=list(boundary.vertex_ids), closed=boundary.closed,
                angular_velocity_rad_s=_store_vec(w), rule=rule,
                endpoint_operator_error_bound=_qtext(binding),
                supplies={side: supplies[(boundary.boundary_id, side)] for side in S.SIDES
                          if (boundary.boundary_id, side) in supplies},
                sink=sinks.get(boundary.boundary_id)))
        owners = {}
        for face in parent_network.faces:
            for name in face.vertex_ids:
                owners.setdefault(name, set()).add(face.plate_id)
        rays = {}
        for name, point in points.items():
            candidates = uses.get(name, [omegas[next(iter(owners[name]))]])
            if all(w == candidates[0] for w in candidates):
                w = candidates[0]
            elif all(not any(O._cross(w, point)) for w in candidates):
                w = (Q(0),)*3   # exact stationary common-axis point, not a snapped junction
            else:
                raise V.VolumeError('junction needs a non-rigid intersection trajectory; endpoint agreement alone is not a path')
            rays['vertex:'+name] = point, w
        fans = []
        for face in parent_network.faces:
            ring = tuple(points[name] for name in face.vertex_ids)
            centre = _scale_ray(tuple(sum(p[j] for p in ring) for j in range(3)))
            centre_id = 'face-centre:'+face.face_id
            rays[centre_id] = centre, omegas[face.plate_id]
            for a, b in zip(face.vertex_ids, face.vertex_ids[1:]+face.vertex_ids[:1]):
                triangle = (centre_id, 'vertex:'+a, 'vertex:'+b)
                if not _orientation(triangle, rays, Q(0), Q(0), 24, arena):
                    raise V.VolumeError('original face needs a non-star-shaped exact ownership decomposition')
                fans.append(dict(face_id=face.face_id, plate_id=face.plate_id, ray_ids=triangle))
        if prior_record is not None:
            # Retain the physical fan, not the endpoint's newly sampled face
            # geometry. Its symbolic ray trajectories grow by one shared step.
            old_boundaries = {r['boundary_id']: r for r in prior_record['boundary_paths']}
            current_boundaries = {r['boundary_id']: r for r in boundary_rows}
            previous_duration = W._decode(prior_record['duration_s'])
            old_uses = {}
            for key, old in old_boundaries.items():
                current = current_boundaries[key]
                current['sampling_vertex_ids'] = current['vertex_ids']
                current['vertex_ids'] = old['vertex_ids']
                history = _history(old.get('prior_rotations', ()))+((_load_vec(old['angular_velocity_rad_s']), previous_duration),)
                current['prior_rotations'] = _history_record(history)
                for name in old['vertex_ids']:
                    old_uses.setdefault('vertex:'+name, []).append(boundary_omega[key])
            owner_of = {}
            for fan in prior_record['ownership_fans']:
                for name in fan['ray_ids']:
                    owner_of.setdefault(name, fan['plate_id'])
            rays = {}
            for name, old in prior_record['rays'].items():
                point = _load_vec(old['direction'])
                history = _history(old.get('prior_rotations', ()))+((_load_vec(old['angular_velocity_rad_s']), previous_duration),)
                candidates = old_uses.get(name, [omegas[owner_of[name]]])
                if all(w == candidates[0] for w in candidates):
                    w = candidates[0]
                elif all(not any(O._cross(w, point)) for w in (*candidates, *(w for w, _ in history))):
                    w = (Q(0),)*3
                else:
                    raise V.VolumeError('continued junction needs its actual non-rigid path, not endpoint retimestamping')
                rays[name] = point, w, history
            fans = prior_record['ownership_fans']
        todo, proved, leaves = [(Q(0), duration, 0)], [], 1
        while todo:
            a, b, level = todo.pop()
            if all(_orientation(fan['ray_ids'], rays, a, b, level, arena) for fan in fans):
                proved.append((a, b))
                continue
            if leaves >= max_leaves:
                raise V.VolumeError('all-time differential ownership orientation was not certified within the declared work bound')
            middle = (a+b)/2
            todo.extend(((a, middle, level+1), (middle, b, level+1)))
            leaves += 1
        record = dict(schema=SCHEMA, method='coaxial-physical-ownership-fan-v1',
            parent_network_id=parent_network.network_id, endpoint_network_id=endpoint.network_id,
            motion_id=motion.motion_id, motion=motion.record(), geometry_only=True,
            start_time_s=_qtext(start), end_time_s=_qtext(end), duration_s=_qtext(duration),
            radius_m=_qtext(Q(parent_network.sphere.radius_m)),
            plate_angular_velocity_rad_s={p: _store_vec(w) for p, w in omegas.items()},
            plate_endpoint_operator_error_bounds={p: _qtext(e) for p, e in bindings.items()},
            endpoint_binding_limit_rad=S.ATTACHMENT_BAND_RAD,
            boundary_paths=boundary_rows,
            rays={key: dict(direction=_store_vec(_ray_parts(value)[0]), angular_velocity_rad_s=_store_vec(_ray_parts(value)[1]),
                           prior_rotations=_history_record(_ray_parts(value)[2]))
                  for key, value in sorted(rays.items())}, ownership_fans=fans,
            certified_time_partition_s=[[_qtext(a), _qtext(b)] for a, b in sorted(proved)],
            orientation_max_leaves=max_leaves, orientation_work_units=arena.work_units,
            material_account_authority='none: current carried fields and finite reservoirs belong to the material owner')
        previous_segments = [] if prior_record is None else prior_record['trajectory']['segments']
        segment = dict(start_time_s=record['start_time_s'], end_time_s=record['end_time_s'],
            parent_network_id=record['parent_network_id'], endpoint_network_id=record['endpoint_network_id'],
            motion_id=motion.motion_id, plate_angular_velocity_rad_s=record['plate_angular_velocity_rad_s'],
            boundary_angular_velocity_rad_s={row['boundary_id']: row['angular_velocity_rad_s'] for row in boundary_rows})
        record['trajectory'] = dict(segments=previous_segments+[segment])
        epoch = record['parent_network_id'] if prior_record is None else prior_record['trajectory']['segments'][0]['parent_network_id']
        trajectory, support, record['prior_trajectory_id'] = _trajectory_hashes(prior_record, previous_segments, epoch)
        record['start_support_id'] = support.id()
        trajectory.append(segment); support.append(segment)
        record['trajectory_id'], record['end_support_id'] = trajectory.id(), support.id()
        with _trajectory_lock:
            _trajectory_states[record['trajectory_id']] = (trajectory, support)
            while len(_trajectory_states) > 2:
                del _trajectory_states[next(iter(_trajectory_states))]
    return _issue(DifferentialInterval, record, budget, endpoint)


# Running segment-list hashes of the last issued intervals, keyed by trajectory id (ids bind the lists).
_trajectory_states = {}
_trajectory_lock = threading.Lock()


def _trajectory_hashes(prior_record, previous_segments, epoch):
    # Returns copies of the prior list's trajectory and support hash states, and the prior list id.
    if prior_record is not None:
        with _trajectory_lock:
            states = _trajectory_states.get(prior_record['trajectory_id'])
        if states is not None:
            return states[0].copy(), states[1].copy(), prior_record['trajectory_id']
    trajectory = W.TrajectoryHash()
    support = W.TrajectoryHash('{"epoch_network_id":'+W._text(epoch)+',"segments":', '}')
    trajectory.extend(previous_segments); support.extend(previous_segments)
    return trajectory, support, trajectory.id()


def _qtext(value):
    return V._encoded(value)


def posed_boundary(interval, record, boundary, *, endpoint, max_operator_error, budget):
    """Rational orthogonal representative of the actual accumulated boundary.

    Taylor quaternion remainders and orthogonal normalisation use the existing
    proved operator bound. The requested dimensionless error is explicit; no
    geometric/force acceptance constant is introduced here. Original radial
    side rays plus this ONE rigid pose support the established wall-strip
    enclosure, including a continued interval's complete prior trajectory.
    """
    from atlas_tectonics.integration.coupling import exterior_mesh as E
    goal = W._q(max_operator_error)
    static = type(interval) is CurrentGeometry
    boundary_id = boundary['boundary_id']
    history = list(_history(boundary.get('prior_rotations', ()), retain=False))
    if endpoint == 'end' and not static:
        history.append((_load_vec(boundary['angular_velocity_rad_s']), W._decode(record['duration_s'])))
    steps = [dict(angular_velocity_rad_s=_store_vec(w), start_time_s=_qtext(Q(0)), end_time_s=_qtext(dt))
             for w, dt in history if dt and any(w)]
    with B._Arena(budget) as arena:
        quaternion, error = E._representative_pose(steps, goal, arena)
        basis = V.CartesianCell((0, 0, 0), (1, 1, 1), budget=budget).rotated(quaternion, budget=budget).basis
        chain = boundary['vertex_ids']
        if boundary['closed']:
            chain = chain+[chain[0]]
        original = {name: record['rays']['vertex:'+name]['direction'] for name in chain}
        result = dict(schema='atlas.differential-boundary-pose.v1',
            interval_id=record.get('accepted_interval_id') if static else interval.interval_id,
            boundary_id=boundary_id, boundary_kind=boundary['kind'], endpoint=endpoint,
            time_s=record[endpoint+'_time_s'], radius_m=record['radius_m'],
            left_plate_id=boundary['left_plate_id'], right_plate_id=boundary['right_plate_id'],
            subducting_side=boundary['subducting_side'], carrier_side=boundary['carrier_side'],
            trajectory_id=record['accepted_trajectory_id'] if static else record['trajectory_id' if endpoint == 'end' else 'prior_trajectory_id'],
            support_id=record['accepted_support_id'] if static else record[endpoint+'_support_id'], original_rays=original,
            segments=[dict(vertex_ids=[a, b], original_rays=[original[a], original[b]]) for a, b in zip(chain, chain[1:])],
            boundary_rotations=steps, representative_quaternion=_store_vec(quaternion[1:]),
            representative_quaternion_scalar=_qtext(quaternion[0]),
            rotation_matrix=[_store_vec(row) for row in basis],
            pose_operator_error_bound=_qtext(error), requested_operator_error=_qtext(goal),
            rule='actual boundary history only; source material uses its own plate trajectory', work_units=arena.work_units)
        # Keep the familiar complete quaternion key used by existing geometry
        # consumers; no rounded ENU frame or nonorthogonal matrix is introduced.
        result['representative_quaternion'] = list(map(_qtext, quaternion))
        result.pop('representative_quaternion_scalar')
        if static:
            result['current_geometry_id'] = interval.geometry_id
            result['network_id'] = record['network_id']
    return _issue(DifferentialBoundaryPose, result, budget), result


def _multiply(first, second):
    out = {}
    for (i, j), a in first.items():
        for (k, l), b in second.items():
            key = i+k, j+l
            out[key] = out.get(key, Q(0))+a*b
    return out


def _polynomials(declarations):
    out = []
    for terms in declarations:
        polynomial = {}
        for term in terms:
            i, j, value = term
            polynomial[i, j] = polynomial.get((i, j), Q(0))+W._q(value)
        out.append({key: value for key, value in polynomial.items() if value})
    return tuple(out)


_SIMPLEX_WEIGHTS = tuple(tuple(Q(math.factorial(k)*math.factorial(l), math.factorial(k+l+2))
                               for l in range(9-k)) for k in range(9))


def _simplex_weight(k, l, operand):
    if k+l <= 8 and type(operand) in (Q, int):
        return _SIMPLEX_WEIGHTS[k][l]
    return Q(math.factorial(k)*math.factorial(l), math.factorial(k+l+2))


def _polynomial_integral(poly, polynomial, arena):
    """Exact monomial integration; s^i t^j on a unit triangle is i!j!/(i+j+2)!."""
    if not poly or not polynomial:
        return Q(0)
    total, a = Q(0), poly[0]
    for b, c in zip(poly[1:-1], poly[2:]):
        determinant = (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
        up = {(0, 0): a[0], (1, 0): b[0]-a[0], (0, 1): c[0]-a[0]}
        vp = {(0, 0): a[1], (1, 0): b[1]-a[1], (0, 1): c[1]-a[1]}
        powers_u, powers_v = [{(0, 0): Q(1)}], [{(0, 0): Q(1)}]
        for _ in range(4):
            powers_u.append(_multiply(powers_u[-1], up))
            powers_v.append(_multiply(powers_v[-1], vp))
        for (i, j), coefficient in polynomial.items():
            terms = _multiply(powers_u[i], powers_v[j])
            total += determinant*coefficient*sum(value*_simplex_weight(k, l, value)
                                               for (k, l), value in terms.items())
            arena.work(16+16*len(terms))
    return total


def _power_bounds(pair, exponent):
    if not exponent:
        return Q(1), Q(1)
    a, b = pair
    values = (a**exponent, b**exponent)
    return (Q(0) if exponent % 2 == 0 and a <= 0 <= b else min(values), max(values))


def _polynomial_range(polynomial, bounds):
    terms = []
    for (i, j), value in polynomial.items():
        pair = _product(_power_bounds(bounds[0], i), _power_bounds(bounds[1], j))
        terms.append(tuple(value*q for q in pair) if value >= 0 else tuple(value*q for q in reversed(pair)))
    return _sum(terms)


def _bernstein_hull(polynomial, bounds):
    """Exact tensor Bernstein coefficient range of a polynomial on a rectangle.

    A polynomial lies in the convex hull of its Bernstein coefficients, so
    their extremes enclose its range. Unlike the termwise sum above, the hull
    keeps the cancellation between monomials: beside a zero curve of a native
    normal trace the termwise range has the size of one coefficient times the
    rectangle, while the hull has the size of the trace itself.
    """
    (a, b), (c, d) = bounds
    degree = (max((i for i, _ in polynomial), default=0), max((j for _, j in polynomial), default=0))
    unit = {}
    for (i, j), value in polynomial.items():
        for k in range(i+1):
            for l in range(j+1):
                unit[k, l] = unit.get((k, l), Q(0))+value*math.comb(i, k)*a**(i-k)*(b-a)**k*math.comb(j, l)*c**(j-l)*(d-c)**l
    coefficients = [sum((value*Q(math.comb(k, i), math.comb(degree[0], i))*Q(math.comb(l, j), math.comb(degree[1], j))
                         for (i, j), value in unit.items() if i <= k and j <= l), Q(0))
                    for k in range(degree[0]+1) for l in range(degree[1]+1)]
    return min(coefficients), max(coefficients)


def _reset_history(_rays=None):
    with _history_lock:
        # A query starts here; a dropped entry is only a miss (the identity tests refuse a reused id).
        _history_rows.clear()
        W._history_digests.clear()
        if _rays:
            # Reset to the assembly's ray entries; the held objects keep ids unique.
            _history_rows.update(_rays[1][0])
            W._history_digests.update(_rays[1][1])


def _unpack(interval, plate_id, budget, *, _record=None, _rays=None, _plate=None):
    """_rays: one assembly's list, empty until its first call stores (rays, base) in it; those rays are read only.

    base is the two history tables as they stand right after the rays are decoded.
    _plate: the assembly's (angular velocity, ownership fans) of this plate, as the two decoders below give them,
    then its _earlier_turn.
    """
    _reset_history(_rays)
    # The assembly already owns this decoded record; borrowing it avoids another JSON parse.  The plate decoders
    # below still run; with a filled _rays the ray and history decoders do not.  The issued-object and
    # shared-budget checks above are never bypassed.
    record = interval.record() if _record is None else _record
    if _plate is None:
        omega = (_load_vec(record['plate_angular_velocity_rad_s'][plate_id]) if type(interval) is DifferentialInterval
                 else (Q(0),)*3)
    if _rays:
        rays = _rays[0]
    else:
        rays = {key: (_load_vec(row['direction']), _load_vec(row['angular_velocity_rad_s']), _history(row.get('prior_rotations', ())))
                for key, row in record['rays'].items()}
        if _rays is not None:
            with _history_lock:
                _rays[:] = rays, (dict(_history_rows), dict(W._history_digests))
    if _plate is not None:
        return record, _plate[0], rays, _plate[1]
    fans = tuple(tuple(row['ray_ids']) for row in record['ownership_fans'] if row['plate_id'] == plate_id)
    return record, omega, rays, fans


def _fan_planes(fan, rays, a, b, level, arena):
    posed = tuple(_ray_box(rays[key][0], rays[key][1], a, b, level, arena, _ray_parts(rays[key])[2])[:2] for key in fan)
    result = []
    for (p, ep), (q, eq) in zip(posed, posed[1:]+posed[:1]):
        normal = O._cross(p, q)
        # Euclidean errors bounded with exact L1 upper bounds on the operands.
        error = ep*sum(map(abs, q))+eq*sum(map(abs, p))+ep*eq
        result.append((normal, error))
    return tuple(result)


def _fixed_hemisphere(fans, rays):
    """Prove an issued owner's fan union is one invariant hemisphere.

    Exact reverse-edge cancellation leaves ONE directed great-circle cycle.
    Every nonboundary ray is strictly inside the same half sphere; each
    boundary edge has the same orientation. Current and retained rotations
    are about that plane's normal, so the boundary plane is fixed throughout.
    The issued positive, nonoverlapping fan partition supplies the interior
    coverage theorem; this helper does not admit caller-authored polygons.
    Only integration cuts are cancelled. No material component is combined.
    """
    edges = {}
    vertices = set()
    for fan in fans:
        vertices.update(fan)
        for first, second in zip(fan, fan[1:]+fan[:1]):
            reverse = (second, first)
            if edges.get(reverse, 0):
                edges[reverse] -= 1
                if not edges[reverse]:
                    del edges[reverse]
            else:
                edges[first, second] = edges.get((first, second), 0)+1
    if len(edges) < 3 or any(count != 1 for count in edges.values()):
        return None
    following = {}
    for first, second in edges:
        if first in following:
            return None
        following[first] = second
    if set(following) != set(following.values()):
        return None
    first = min(following)
    cursor, visited = first, set()
    while cursor not in visited:
        visited.add(cursor)
        cursor = following[cursor]
    if cursor != first or visited != set(following):
        return None
    normal = O._cross(rays[first][0], rays[following[first]][0])
    if not any(normal):
        return None
    normal = _scale_ray(normal)
    for start, end in edges:
        cross = O._cross(rays[start][0], rays[end][0])
        if any(O._cross(normal, cross)) or O._dot(normal, cross) <= 0:
            return None
    for key in vertices:
        point, omega, prior = _ray_parts(rays[key])
        distance = O._dot(normal, point)
        if (key in visited and distance != 0) or (key not in visited and distance <= 0):
            return None
        if any(O._cross(normal, omega)) or any(any(O._cross(normal, w)) for w, _ in prior):
            return None
    return normal


def _source_planes(cones, omega, a, b, level, arena, prior=()):
    if cones is None:
        return ((),)
    return tuple(tuple(W._pose_vector(n, omega, a, b, level, arena, prior=prior) for n in V._cone_normals(cone))
                 for cone in cones)


def _bernstein_range_fraction(coefficients, a, b):
    """Enclose a power polynomial on [a,b], retaining exact endpoint zeros."""
    if (type(a) is Q and type(b) is Q and a == b
            and type(coefficients) is tuple and bool(coefficients)
            and all(type(pair) is tuple and len(pair) == 2
                    and all(type(q) is Q for q in pair) for pair in coefficients)):
        # Higher transformed powers are exact zero; every Bernstein interval
        # is power[0]. Retain its original expression, including 0**0 = 1.
        degree = len(coefficients)-1
        return _sum(_wp23_scale(coefficients[k], factor)
            for k in range(degree+1)
            for factor in (Q(math.comb(k, 0))*a**k*(b-a)**0,))
    degree = len(coefficients)-1
    power = tuple(_sum(_wp23_scale(coefficients[k], factor)
        for k in range(j, degree+1)
        for factor in (Q(math.comb(k, j))*a**(k-j)*(b-a)**j,)) for j in range(degree+1))
    bernstein = tuple(_sum(_wp23_scale(power[k], factor) for k in range(j+1)
        for factor in (Q(math.comb(j, k), math.comb(degree, k)),)) for j in range(degree+1))
    return min(lo for lo, _ in bernstein), max(hi for _, hi in bernstein)


def _short_box(box, norm, level):
    """A turned box with its wide sides rounded outward at the moving-wall level, so that a later turn starts from short numbers.

    Each end moves by less than norm/2**352. The series already allows an error of up to norm/2**288.
    """
    if level != 128:
        return box
    quantum = W._quantum(_wp23_fraction(norm), 1 << 350)    # norm can be an int or an mpq
    return tuple(pair if pair[0] == pair[1] else W._outward(pair, quantum) for pair in box)


def _rotation_boxes_fraction(vector, omega, a, b, level, arena):
    """Componentwise enclosure of exp([omega]x t) applied to a vector box.

    The exact matrix series has a factored t^(N+1) tail. Bounding its POWER
    coefficient and then converting to Bernstein form preserves endpoint
    zeros/signs; adding a uniform error ball would lose those correlations.
    The infinity-norm tail is the same geometric majorant used by _ray_box.
    Cayley-Hamilton A^3=-|omega|^2 A proves a component with both first and
    second derivatives identically zero has no higher-order tail.
    """
    if not any(omega) or a == b == 0:
        return vector
    fixed = tuple((q, q) for q in omega)
    first = _cross_bounds(fixed, vector)
    second = _cross_bounds(fixed, first)
    inactive = tuple(first[j] == second[j] == (Q(0), Q(0)) for j in range(3))
    if all(inactive):
        return vector
    norm = max(max(map(abs, pair)) for pair in vector)
    matrix_norm = max(abs(omega[1])+abs(omega[2]), abs(omega[0])+abs(omega[2]),
                      abs(omega[0])+abs(omega[1]))
    time = max(abs(a), abs(b))
    target = norm/Q(2**(32+2*level))
    terms, term, major, order = [vector], vector, norm, 0
    while True:
        following = major*matrix_norm/(order+1)
        ratio = time*matrix_norm/(order+2)
        if ratio < 1 and following*time**(order+1)/(1-ratio) <= target:
            tail = following/(1-ratio)
            break
        arena.work(128+32*order)
        values = (*omega, a, b, major, *(q for pair in term for q in pair))
        with V._work(values, arena.resource, convert_values=False):
            term = tuple((lo/(order+1), hi/(order+1)) for lo, hi in _cross_bounds(fixed, term))
            terms.append(term)
            major = following
            order += 1
    arena.work(128*len(terms)**2)
    with V._work((*omega, a, b, tail, *(q for term in terms for pair in term for q in pair)), arena.resource, convert_values=False):
        return _short_box(tuple(_bernstein_range(tuple(term[j] for term in terms)+
            (((Q(0), Q(0)) if inactive[j] else (-tail, tail)),), a, b) for j in range(3)), norm, level)


_WP23_MEMO_LIMIT = 4096
# 256 MiB shared LRU pool (None or <= 0 disables): one multi-leaf interface contact stores 105-128 MiB and reuse is
# between neighbouring contacts, so a smaller pool evicts entries before they are met again. A worker's share is in
# dispatch.CHILD_BASELINE. shortcut: moves to atlas_shared limits when the step-ceiling landing creates it
ROTATION_TABLE_CAP_BYTES = 256 << 20
_ROTATION_TABLE = BoundedLRUMemo(
    lambda: ROTATION_TABLE_CAP_BYTES,
    ('a', 'b', 'normal', 'chart', 'ie_lit', 'ie_fixed', 'ie_radcap', 'ie_plane', 'ie_form', 'end_carry', 'wall_cbox'),
)


def _wp23_scale(interval, factor):
    # interval is ordered (lo <= hi), so the factor's sign orders the products.
    if factor >= 0:
        return interval[0]*factor, interval[1]*factor
    return interval[1]*factor, interval[0]*factor


def _wp23_cross_fixed(fixed, box):
    out = []
    for j in range(3):
        left = _wp23_scale(box[(j+2) % 3], fixed[(j+1) % 3])
        right = _wp23_scale(box[(j+1) % 3], fixed[(j+2) % 3])
        out.append((left[0]-right[1], left[1]-right[0]))
    return tuple(out)


def _wp23_grid(degree, a, b):
    """The whole-number grid t = step*x that takes [a,b], a < b (mpq), to start..start+span."""
    width = b-a
    ratio = a/width
    start, span = ratio.numerator, ratio.denominator
    choose = tuple(math.comb(degree, k) for k in range(degree+1))
    common = math.lcm(*choose)
    return width/span, start, tuple(span**k*(common//choose[k]) for k in range(degree+1)), common


def _wp23_extremes(lows, highs, start, scales):
    """The least and greatest Bernstein coefficients on _wp23_grid, over its common factor. Changes both lists."""
    degree = len(lows)-1
    if start:       # the powers of x-start; a negative start swaps the ends at each step
        below, above = (lows, highs) if start > 0 else (highs, lows)
        for j in range(degree):
            for k in range(degree-1, j-1, -1):
                lows[k], highs[k] = lows[k]+start*below[k+1], highs[k]+start*above[k+1]
    ends = []
    for values, pick in ((lows, min), (highs, max)):
        values = [value*scale for value, scale in zip(values, scales)]
        best = values[0]
        for j in range(degree, 0, -1):      # each pass of sums leaves the next Bernstein coefficient first
            for k in range(j):
                values[k] += values[k+1]
            best = pick(best, values[0])
        ends.append(best)
    return ends


def _wp23_bernstein(coefficients, a, b):
    """_bernstein_range_fraction's exact arithmetic on mpq values (mpq in, mpq out).

    Whole numbers over one denominator, reduced once at the end: reducing every sum cost most of the time.
    """
    degree = len(coefficients)-1
    if a == b:
        low = high = type(a)(0)
        for k in range(degree+1):
            p = _wp23_scale(coefficients[k], a**k)
            low += p[0]; high += p[1]
        return low, high
    step, start, scales, common = _wp23_grid(degree, a, b)
    powers = (step**k for k in range(degree+1))     # all positive
    pairs = [(lo*power, hi*power) for (lo, hi), power in zip(coefficients, powers, strict=True)]
    whole = _exact_backend.library().lcm(*(q.denominator for pair in pairs for q in pair))
    ends = _wp23_extremes(*([q.numerator*(whole//q.denominator) for q in side] for side in zip(*pairs)), start, scales)
    return tuple(type(a)(end, whole*common) for end in ends)


def _bernstein_range(coefficients, a, b):
    """Enclose a power polynomial on [a,b] (WP23: exact mpq route, identical values)."""
    library = _exact_backend.library()
    if (library is None or type(a) is not Q or type(b) is not Q or type(coefficients) is not tuple
            or not coefficients or not all(type(pair) is tuple and len(pair) == 2 and
                                           all(type(q) is Q for q in pair) for pair in coefficients)):
        return _bernstein_range_fraction(coefficients, a, b)
    mpq = library.mpq
    low, high = _wp23_bernstein(tuple((mpq(lo), mpq(hi)) for lo, hi in coefficients), mpq(a), mpq(b))
    return _wp23_fraction(low), _wp23_fraction(high)


def _wp23_rotation_compute(vector, omega, a, b, level, arena, library):
    """_rotation_boxes_fraction in whole numbers: the same enclosure, then its work and its one temporary booking.

    Term k is a whole-number box over box_den*spin_den**k*k!, so no step reduces a fraction. The scalar majorant
    gives the order first, and with it a bound on every term's size for the booking. As before, the booking covers
    the inputs, the tail and the terms, not each temporary number of the Bernstein step.
    """
    if not any(omega) or a == b == 0:
        return vector, 0, 0
    mpq = library.mpq
    spin, spin_den = W._cleared(omega, library)
    ends, box_den = W._cleared([q for pair in vector for q in pair], library)
    box = tuple(zip(ends[::2], ends[1::2], strict=True))
    first = _wp23_cross_fixed(spin, box)
    second = _wp23_cross_fixed(spin, first)
    inactive = tuple(not any((*first[j], *second[j])) for j in range(3))
    if all(inactive):
        return vector, 0, 0
    largest, x, y, z = max(map(abs, ends)), *map(abs, spin)
    spread = max(y+z, x+z, x+y)
    norm, time = mpq(largest, box_den), mpq(max(abs(a), abs(b)))
    growth = time*mpq(spread, spin_den)
    # major is norm*growth**(order+1)/(order+1)!, the first omitted term at the largest |t|.
    target, major, order = norm/2**(32+2*level), norm*growth, 0
    while growth >= order+2 or major/(1-growth/(order+2)) > target:
        arena.work(128+32*order)    # before each longer number, so that a work limit stops a long search
        order += 1
        major *= growth/(order+1)
    reach = major/(1-growth/(order+2))      # the whole tail there
    last = 128*(order+1)**2
    arena.work(last)
    # No whole number in term k exceeds largest*spread**k, and the terms share their denominators.
    size = _wp23_work_bytes(sum(q.numerator.bit_length()+q.denominator.bit_length() for q in (*omega, a, b, reach))
                            + box_den.bit_length()+spin_den.bit_length()
                            + 3*(order+1)*(2*largest.bit_length()+order*spread.bit_length()), 6*order+12)
    with V.select_budget(arena.resource).reserve(size, category='i03-physical-volume'):
        terms = [box, first, second][:order+1]
        while len(terms) <= order:
            terms.append(_wp23_cross_fixed(spin, terms[-1]))
        point = a == b
        if point:
            step = mpq(a)
        else:
            step, start, scales, common = _wp23_grid(order+1, mpq(a), mpq(b))
        # In powers of t/step, term k is its whole numbers times factors[k], over den.
        turn = step/spin_den
        up, down = turn.numerator, turn.denominator
        factors, scale = [], 1
        for k in range(order, -1, -1):
            factors.append(up**k*scale)
            scale *= down*max(k, 1)
        den = box_den*scale//down
        tail = reach*(abs(step)/time)**(order+1)
        whole = library.lcm(den, tail.denominator)
        factors = [factor*(whole//den) for factor in reversed(factors)]
        tail = tail.numerator*(whole//tail.denominator)
        quantum = W._quantum(_wp23_fraction(norm), 1 << 350) if level == 128 else None      # _short_box's grid
        out = []
        for j in range(3):
            if inactive[j] and not any(q for term in terms[3:] for q in term[j]):
                low, high, over = *box[j], box_den     # every term past the box is zero: the polynomial is the box itself
            else:
                pairs = [_wp23_scale(term[j], factor) for term, factor in zip(terms, factors, strict=True)]
                pairs.append((0, 0) if inactive[j] else (-tail, tail))
                lows, highs = map(list, zip(*pairs, strict=True))
                if point:
                    low, high, over = sum(lows), sum(highs), whole
                else:
                    (low, high), over = _wp23_extremes(lows, highs, start, scales), whole*common
            if quantum is None or low == high:
                pair = mpq(low, over), mpq(high, over)
            else:       # rounded outward without reducing the long fraction first
                over *= quantum.numerator
                pair = tuple(mpq(q*quantum.numerator, quantum.denominator) for q in (
                    low*quantum.denominator//over, -(-high*quantum.denominator//over)))
            out.append(tuple(map(_wp23_fraction, pair)))
    return tuple(out), 128*order+16*order*(order-1)+last, size


def _rotation_boxes(vector, omega, a, b, level, arena):
    """Componentwise enclosure of exp([omega]x t) applied to a vector box.

    WP23: identical results to _rotation_boxes_fraction (exact mpq arithmetic) and
    exact per-query reuse with the original work charges replayed on a hit.
    """
    # Fractions only: with ints the original arithmetic could return ints, and
    # downstream code distinguishes types. Anything else takes the original route.
    library = _exact_backend.library()
    if (library is None or type(level) is not int or type(a) is not Q or type(b) is not Q
            or type(vector) is not tuple or type(omega) is not tuple or len(vector) != 3 or len(omega) != 3
            or not all(type(q) is Q for q in omega)
            or not all(type(pair) is tuple and len(pair) == 2 and all(type(q) is Q for q in pair)
                       for pair in vector)):
        return _rotation_boxes_fraction(vector, omega, a, b, level, arena)
    memo = getattr(arena, '_wp23_rotation_memo', None)
    key = (tuple(vector), tuple(omega), a, b, level)
    if memo is not None:
        hit = memo.get(key)
        if hit is not None:
            result, charges = hit
            _replay(arena, charges)
            return result
    entry = _ROTATION_TABLE.get('a', key)
    if entry is None:
        result, work, size = _wp23_rotation_compute(vector, omega, a, b, level, arena, library)
        entry = result, (work,) if work else (), size
        _ROTATION_TABLE.put('a', key, entry)
    else:
        _replay(arena, entry[1])
        if entry[2]:
            with V.select_budget(arena.resource).reserve(entry[2], category='i03-physical-volume'):
                pass
    result, charges = entry[:2]
    if memo is None:
        try:
            memo = arena._wp23_rotation_memo = {}
        except AttributeError:
            return result
    if len(memo) < _WP23_MEMO_LIMIT:
        arena.keep((*(q for pair in vector for q in pair), *omega, a, b,
                    *(q for pair in result for q in pair)), objects=2)
        memo[key] = (result, charges)
    return result


def _decode_ray_inputs(ray, retain_history):
    return (tuple((q, q) for q in _load_vec(ray['direction'])),
            _history(ray.get('prior_rotations', ()), retain=retain_history),
            _load_vec(ray['angular_velocity_rad_s']))


def _eval_decoded_ray(ray, a, b, level, arena):
    vector, prior, omega = ray
    for old_omega, dt in prior:
        vector = _rotation_boxes(vector, old_omega, dt, dt, level, arena)
    return _rotation_boxes(vector, omega, a, b, level, arena)


def _decode_constraint_inputs(constraint, *, retain_history=True):
    """Decode a physical constraint's rational operands once per active wall support."""
    kind = constraint['kind']
    if kind == 'fixed-plane':
        return ('fixed-plane', tuple((q, q) for q in _load_vec(constraint['normal'])),
                W._decode(constraint['offset']))
    if kind == 'rotated-normal':
        return ('rotated-normal', tuple((q, q) for q in _load_vec(constraint['normal'])),
                _load_vec(constraint['angular_velocity_rad_s']))
    if kind == 'moving-ray-edge':
        return ('moving-ray-edge', tuple(_decode_ray_inputs(ray, retain_history) for ray in constraint['rays']))
    if kind == 'snapshot-rotated':
        return ('snapshot-rotated', W._decode(constraint['snapshot_offset_s']),
                _decode_constraint_inputs(constraint['constraint'], retain_history=retain_history),
                _load_vec(constraint['angular_velocity_rad_s']))
    raise V.VolumeError('unknown physical constraint kind')


def _eval_decoded_constraint(decoded, a, b, level, arena):
    """Evaluate pre-decoded constraint operands through _rotation_boxes on ``arena``."""
    kind = decoded[0]
    if kind == 'fixed-plane':
        return decoded[1], decoded[2]
    if kind == 'rotated-normal':
        return _rotation_boxes(decoded[1], decoded[2], a, b, level, arena), Q(0)
    if kind == 'moving-ray-edge':
        first, second = (_eval_decoded_ray(ray, a, b, level, arena) for ray in decoded[1])
        return _cross_bounds(first, second), Q(0)
    time, inner, omega = decoded[1], decoded[2], decoded[3]
    normal, offset = _eval_decoded_constraint(inner, time, time, level, arena)
    return _rotation_boxes(normal, omega, a, b, level, arena), offset


def _constraint_boxes(constraint, a, b, level, arena):
    return _eval_decoded_constraint(_decode_constraint_inputs(constraint), a, b, level, arena)


def _face_coordinate_extrema(face, bounds):
    """Coordinate extrema pairs along the three world axes over ``bounds``."""
    origin, eu, ev = face[:3]
    (u0, u1), (v0, v1) = bounds
    extrema = []
    for j in range(3):
        u_first, u_last = eu[j]*u0, eu[j]*u1
        v_first, v_last = ev[j]*v0, ev[j]*v1
        extrema.append((origin[j]+min(u_first, u_last)+min(v_first, v_last),
                        origin[j]+max(u_first, u_last)+max(v_first, v_last)))
    return tuple(extrema)


def _boxed_constraint_lines(face, extrema, box, offset, sign, inner=None):
    """Affine lower/upper bounds sharing one coordinate-extrema loop."""
    normal_in = [] if inner is None or inner else None
    normal_out = [] if inner is None or not inner else None
    uncertainty = Q(0)
    for j, pair in enumerate(box):
        minimum, maximum = extrema[j]
        lo, hi = pair if sign > 0 else (-pair[1], -pair[0])
        if minimum >= 0:
            in_v, out_v = lo, hi
        elif maximum <= 0:
            in_v, out_v = hi, lo
        else:
            in_v = out_v = (lo+hi)/2
            uncertainty += (hi-lo)*max(-minimum, maximum)/2
        if normal_in is not None:
            normal_in.append(in_v)
        if normal_out is not None:
            normal_out.append(out_v)
    if inner is not None:
        normal = normal_in if inner else normal_out
        return W._line(face, tuple(normal), sign*offset+(uncertainty if inner else -uncertainty))
    if normal_in == normal_out:
        if uncertainty:
            u, v, c = W._line(face, tuple(normal_in), sign*offset)
            return (u, v, c-uncertainty), (u, v, c+uncertainty)
        line = W._line(face, tuple(normal_in), sign*offset+uncertainty)
        return line, line
    return (W._line(face, tuple(normal_in), sign*offset+uncertainty),
            W._line(face, tuple(normal_out), sign*offset-uncertainty))


def _boxed_constraint_line(face, bounds, box, offset, sign, inner):
    """Affine lower/upper bound using the rectangle's actual coordinate signs."""
    return _boxed_constraint_lines(face, _face_coordinate_extrema(face, bounds), box, offset, sign, inner)


_ORIGINAL_RADIAL_PLANES = W._radial_planes
_ORIGINAL_BOXED_CONSTRAINT_LINE = _boxed_constraint_line


def _wall_leaf(layer, face, bounds, omega, rays, fans, cones, polynomials, a, b, level, arena,
               *, integration_weight=None, source_prior=(), fixed_hemisphere=None, pose=None):
    original = W._rectangle(bounds)
    maximum_radius = sum(max(abs(W._point(face, p)[j]) for p in original) for j in range(3))
    owned = (((fixed_hemisphere, Q(0)),),) if fixed_hemisphere is not None else tuple(
        _fan_planes(fan, rays, a, b, level, arena) for fan in fans)
    source = _source_planes(cones, omega, a, b, level, arena, source_prior)
    if pose is not None:
        pose[0] = any(error for planes in (*owned, *source) for _, error in planes)
    shapes = []
    for inner in (True, False):
        polygons = []
        for owner in owned:
            for material in source:
                poly = original
                for normal, error in (*owner, *material):
                    poly = W._clip2(poly, W._line(face, normal, (1 if inner else -1)*error*maximum_radius), arena)
                    if not poly:
                        break
                for line in W._radial_planes(face, bounds, layer, inner):
                    poly = W._clip2(poly, line, arena)
                if poly:
                    polygons.append(poly)
        shapes.append(polygons)
    duration = b-a if integration_weight is None else integration_weight
    linear = W._wall_velocities(face, omega)
    still = W._one_way(linear, bounds)
    result = []
    for sign in (-1, 1):
        if still[sign]:
            result.append((Q(0), Q(0)))
            continue
        velocity = tuple(sign*v for v in linear)
        cut = (lambda poly: poly) if still[-sign] else (lambda poly: W._clip2(poly, velocity, arena))
        whole = W._integral(cut(original), velocity, arena)
        pair = tuple(min(whole, sum(W._integral(cut(poly), velocity, arena) for poly in polygons))*duration
                     for polygons in shapes)
        result.append(pair)
    inner_area = sum(W._integral(poly, (0, 0, 1), arena) for poly in shapes[0])
    outer_area = min(W._integral(original, (0, 0, 1), arena),
                     sum(W._integral(poly, (0, 0, 1), arena) for poly in shapes[1]))
    if outer_area < inner_area:
        raise V.VolumeError('differential ownership enclosure lost its disjoint physical partition')
    for polynomial in polynomials:
        exact_inner = sum(_polynomial_integral(poly, polynomial, arena) for poly in shapes[0])
        low, high = _polynomial_range(polynomial, bounds)
        result.append(((exact_inner+min(Q(0), low)*(outer_area-inner_area))*duration,
                       (exact_inner+max(Q(0), high)*(outer_area-inner_area))*duration))
    arena.work(128+64*len(owned)*len(source))
    return tuple(result)


def _refine(leaf, bounds, duration, widths, max_leaves, arena, *, spatial_only=False):
    quantums = tuple(W._quantum(width, max_leaves) for width in widths)
    def evaluate(box, a, b, level):
        pairs = leaf(box, a, b, level)
        return tuple(W._outward(pair, quantum) for pair, quantum in zip(pairs, quantums))
    first = evaluate(bounds, Q(0), duration, 0)
    sums, queue, serial, leaves = [list(pair) for pair in first], [], 0, 1
    def push(box, a, b, level, values):
        nonlocal serial
        uncertainty = max((hi-lo)/(width if width else 1) for (lo, hi), width in zip(values, widths))
        if uncertainty:
            serial += 1
            heapq.heappush(queue, (-uncertainty, serial, box, a, b, level, values))
            arena.keep((a, b, *(q for pair in values for q in pair)), 1)
    push(bounds, Q(0), duration, 0, first)
    while queue and any(hi-lo > width for (lo, hi), width in zip(sums, widths)) and leaves < max_leaves:
        _, _, box, a, b, level, old = heapq.heappop(queue)
        dimension = 1+level % 2 if spatial_only else level % 3
        if dimension == 0:
            middle = (a+b)/2
            children = ((box, a, middle), (box, middle, b))
        else:
            k = dimension-1
            middle = sum(box[k])/2
            lower, upper = list(box), list(box)
            lower[k], upper[k] = (box[k][0], middle), (middle, box[k][1])
            children = ((tuple(lower), a, b), (tuple(upper), a, b))
        values = []
        for child, ca, cb in children:
            current = evaluate(child, ca, cb, level+1)
            values.append(current)
            push(child, ca, cb, level+1, current)
        for i in range(len(widths)):
            for j in range(2):
                sums[i][j] += sum(v[i][j] for v in values)-old[i][j]
        leaves += 1
    return tuple(tuple(pair) for pair in sums), leaves, all(hi-lo <= width for (lo, hi), width in zip(sums, widths))


STATIC_POSE_LEVELS = (32, 64)


def _finer_static_pose(first, leaf, bounds, weight, widths, max_leaves, arena):
    """Finer pose of the SAME undivided face, for a query at one instant.

    At one instant nothing moves across the face. Where the planes of a posed
    owner or component come from a rotation, they are known as rational
    enclosures whose width at pose level L is 2^-(32+2L) of the vector. The
    ordinary refinement raises L by one for every halving of the face, so
    the declared leaves buy a few more bits of pose and cannot bring a
    carried rotation to a width such as 1e-24. The pose itself can: the
    undivided face is evaluated again at the levels above. Each evaluation
    encloses the same integral, so the enclosures are intersected, and two
    that do not meet are refused.

    The caller offers this only for a root whose own evaluation formed an
    inexact pose enclosure; ``first`` is that evaluation. A root that meets
    its widths is left to the refinement, which returns it unchanged, and so
    is a root no level brings inside them (a wall also cut by the shell).
    A successful finer-pose result counts each further level as one leaf.
    If the attempt declines, ordinary refinement keeps its terminal-leaf
    ceiling; the extra evaluations remain charged in the arena and record.
    The leaf ceiling is not a cumulative evaluation limit. Returns
    (values, leaves, level) when every width is met, otherwise None.
    """
    quantums = tuple(W._quantum(width, max_leaves) for width in widths)
    def rounded(pairs):
        return tuple(W._outward(pair, quantum) for pair, quantum in zip(pairs, quantums))
    def unmet(values):
        return any(hi-lo > width for (lo, hi), width in zip(values, widths))
    values = rounded(first)
    if not unmet(values):
        return None
    # An entry whose declared width is zero and whose root is inexact is not
    # offered a finer pose: the refinement runs as before and issues the
    # record it always issued, work count included. (A finer level could make
    # such an entry exact only where a plane that just cuts the face at the
    # root clears it at the finer level; the saving is forgone there, never
    # the result.)
    if any(width == 0 and lo != hi for (lo, hi), width in zip(values, widths)):
        return None
    for leaves, level in enumerate(STATIC_POSE_LEVELS, 2):
        if leaves > max_leaves:
            break
        finer = rounded(leaf(bounds, Q(0), weight, level))
        values = tuple((max(a[0], b[0]), min(a[1], b[1])) for a, b in zip(values, finer))
        if any(lo > hi for lo, hi in values):
            raise V.VolumeError('enclosures of one static face at two pose precisions contradict')
        arena.keep(tuple(q for pair in values for q in pair), 1)
        if not unmet(values):
            return values, leaves, level
    return None


def _directed_edge_name(prefix, first, second):
    """Name an ordered pair without changing ordinary issued keys."""
    pair = first+'>'+second
    if '>' in first or '>' in second:
        return prefix+':>'+str(first.count('>'))+':'+pair
    return prefix+':'+pair

def _moving_fan_integrals(ray_records, layer, face, omega, rays, fans, polynomials, widths, duration,
                          max_leaves, arena, whole):
    """Certified interval integrals of an owner's fan partition on one face.

    The owner's region is the issued positive, nonoverlapping fan partition;
    the geometric leaf already sums its fans. Each fan cone cuts the fixed
    face in one convex polygon whose edges may move, so its flux and
    polynomial moments have the fixed-topology interval-Taylor integral
    already used for component masks. Every fan uses the same face chart and
    the same complete interval.
    Fans whose geometric root enclosure is exact contribute exactly. A root
    is inexact for one of three reasons: an edge of the fan moves across the
    face, the pose of an edge ray is known only as an enclosure (a carried
    rotation history, even when every rate is zero), or the shell cuts the
    wall. The ``n`` fans without an exact root are integrated and each
    receives width/n, so the summed width meets the ORIGINAL query width; a
    fan is never given the whole allowance. The sum and ``whole``, the
    geometric enclosure of the complete partition (which caps the owned area
    and flux by the face), enclose the same quantity: the result is their
    intersection, and disjoint enclosures refuse.
    The leaf ceiling is shared: one root plus every additional time split,
    and a total above it after any fan declines.
    Returns (values, leaves, integrated fan count), or None when a fan has
    no certified Taylor integral, its allocation is not met or the ceiling
    is passed; the caller then runs the original geometric refinement with
    the same widths and ceiling. The work of a declined attempt stays in the
    arena and in the record.
    """
    from . import moving_face_moments as TM
    start = (face[4], Q(0), duration, 0)
    exact, inexact = [Q(0)]*len(widths), []
    for fan in fans:
        leaf = lambda box, a, b, level, fan=fan: _wall_leaf(
            layer, face, box, omega, rays, (fan,), None, polynomials, a, b, level, arena)
        first = leaf(*start)
        if any(lo != hi for lo, hi in first):
            inexact.append((fan, leaf, first))
        else:
            exact = [total+pair[0] for total, pair in zip(exact, first)]
    if not inexact:
        return None
    arena.keep(tuple(exact), len(inexact))
    share = tuple(width/len(inexact) for width in widths)
    totals, leaves = [(q, q) for q in exact], 1
    for fan, leaf, first in inexact:
        constraints, literals = {}, []
        for one, two in zip(fan, fan[1:]+fan[:1]):
            name = _directed_edge_name('owner-fan-edge', one, two)
            constraints[name] = dict(kind='moving-ray-edge', rays=[ray_records[one], ray_records[two]])
            literals.append((name, 1))
        # The fan's root enclosure was just evaluated; do not charge it twice.
        fallback = lambda box, a, b, level, leaf=leaf, first=first: (
            first if (box, a, b, level) == start else leaf(box, a, b, level))
        result = TM.integrate(dict(constraints=constraints), dict(constraints=literals), layer, face, omega,
            polynomials, share, duration, fallback=fallback, max_leaves=max_leaves-leaves+1, arena=arena)
        if result is None or not result[2]:
            return None
        totals = [(a[0]+b[0], a[1]+b[1]) for a, b in zip(totals, result[0])]
        leaves += result[1]-1
        # Checked after every fan, the last included: the next fan is offered
        # at least its own root, and no accepted total passes the ceiling.
        if leaves > max_leaves:
            return None
    # Two certified enclosures of one quantity must meet; their intersection
    # is at least as narrow as the allocated sum.
    totals = tuple((max(lo, outer[0]), min(hi, outer[1])) for (lo, hi), outer in zip(totals, whole))
    if any(lo > hi for lo, hi in totals):
        raise V.VolumeError('integrated ownership fans contradict their complete partition enclosure')
    return totals, leaves, len(inexact)


def _query_inputs(layer, cell, max_width_m3, max_leaves, moment_polynomials, max_moment_widths):
    width = W._q(max_width_m3)
    polynomials = _polynomials(moment_polynomials)
    moment_widths = tuple(W._q(q) for q in max_moment_widths)
    return polynomials, (width, width, *moment_widths)


class FaceRead:
    """Borrow one geometry's decoded record to reuse its rays, plate fans and invariant plate normals.

    Borrow-only: callers own record decoding via DG._OwnedDecode. Table sizes are computed and
    reserved BEFORE materialising fans/lists/tuples. Restored-only callers allocate zero face-table
    lease. On escaping errors, live table leases transfer to the construction scratch stack or
    a pressure failure owner instead of closing early.
    """
    __slots__ = ('geometry', 'budget', 'record', 'rays', 'plates', 'normals',
                 '_leases', '_has_leases', '_failure_stack')

    def __init__(self, geometry, budget, record, *, failure_stack=None):
        self.geometry = geometry
        self.budget = budget
        self.record = record
        self.rays = []
        self.plates = None
        self.normals = {}
        self._leases = ExitStack()
        self._has_leases = False
        self._failure_stack = failure_stack

    def unpack(self, plate_id):
        if self.plates is None:
            moving = self.record.get('plate_angular_velocity_rad_s')
            plate_keys = self.record['plate_ids'] if moving is None else moving
            edges = sum(len(row['ray_ids']) for row in self.record['ownership_fans'])
            histories = sum(len(ray.get('prior_rotations', ())) for ray in self.record['rays'].values())
            self._leases.enter_context(self.budget.reserve(
                4096 * len(self.record['rays']) + 1024 * edges + 2048 * histories + 256 * len(plate_keys),
                category='face-read-tables'))
            self._has_leases = True
            fans = {plate: [] for plate in plate_keys}
            for row in self.record['ownership_fans']:
                fans[row['plate_id']].append(tuple(row['ray_ids']))
            self.plates = {plate: ((Q(0),)*3 if moving is None else _load_vec(moving[plate]), tuple(rows))
                           for plate, rows in fans.items()}
        return _unpack(self.geometry, plate_id, self.budget, _record=self.record, _rays=self.rays,
                       _plate=self.plates[plate_id])

    def fixed_hemisphere(self, plate_id, fans, rays):
        if plate_id not in self.normals:
            self.normals[plate_id] = _fixed_hemisphere(fans, rays)
        return self.normals[plate_id]

    def release(self):
        self.rays.clear()
        self.normals.clear()
        self.record = self.plates = None
        if self._has_leases:
            _reset_history()
            self._leases.close()
            self._has_leases = False

    def retain_on_error(self, error):
        self.rays.clear()
        self.normals.clear()
        self.record = self.plates = None
        if self._has_leases:
            _reset_history()
            stack = self._leases.pop_all()
            self._has_leases = False
            if self._failure_stack is not None:
                self._failure_stack.callback(stack.close)
            else:
                _attach_failure_owner(error, stack)


def _enclose_cartesian_face(interval, plate_id, layer, cell, axis, end, *, read,
                              source_key=None, source_cones=None, moment_polynomials=(),
                              max_moment_widths=(), max_width_m3, max_leaves, budget, endpoint=None,
                              moments_only=False):
    """Both signs and polynomial moments on an actual fixed Cartesian face.

    Polynomials use the returned physical local u,v coordinates, NOT normalised
    FE coordinates. Coefficients may incorporate the exact affine FE map. The
    returned `met` must be true before a consumer accepts the interval.
    """
    record, omega, rays, fans = read.unpack(plate_id)
    polynomials, widths = _query_inputs(layer, cell, max_width_m3, max_leaves, moment_polynomials, max_moment_widths)
    cones = None if source_cones is None else tuple(V.convex_cone_union((cone,), budget=budget) for cone in source_cones)
    face, duration = W._face(cell, axis, end), W._decode(record['duration_s'])
    if cones is None:
        source_prior = ()
    else:
        history = record.get('trajectory', {}).get('segments', [])
        previous = history[:-1] if type(interval) is DifferentialInterval else history
        source_prior = tuple((_load_vec(s['plate_angular_velocity_rad_s'][plate_id]),
                             W._decode(s['end_time_s'])-W._decode(s['start_time_s'])) for s in previous)
    with B._Arena(budget) as arena:
        arena.work(128+64*len(fans))
        fixed_hemisphere = read.fixed_hemisphere(plate_id, fans, rays)
        if endpoint is None:
            leaf = lambda box, a, b, level: _wall_leaf(
                layer, face, box, omega, rays, fans, cones, polynomials, a, b, level, arena,
                source_prior=source_prior, fixed_hemisphere=fixed_hemisphere)
            weight = duration
        else:
            time, pose = Q(0) if endpoint == 'start' else duration, [False]
            leaf = lambda box, a, b, level: _wall_leaf(
                layer, face, box, omega, rays, fans, cones, polynomials, time, time, level, arena,
                integration_weight=Q(1), source_prior=source_prior, fixed_hemisphere=fixed_hemisphere, pose=pose)
            weight = Q(1)
        if moments_only:
            full_leaf = leaf
            leaf = lambda box, a, b, level: full_leaf(box, a, b, level)[2:]
            widths = widths[2:]
        temporal = None
        if endpoint is None:
            # One root evaluation serves both routes. The fan route is tried
            # only for a root that misses a declared width, judged with the
            # outward rounding and comparison _refine applies to its root. An
            # exact root, and a root that is not exact but meets every width,
            # go to the original refinement alone: its record and its work.
            start, geometric = (face[4], Q(0), duration, 0), leaf
            whole = geometric(*start)
            leaf = lambda box, a, b, level: whole if (box, a, b, level) == start else geometric(box, a, b, level)
            rounded = (W._outward(pair, W._quantum(width, max_leaves)) for pair, width in zip(whole, widths))
            if (cones is None and fixed_hemisphere is None and any(lo != hi for lo, hi in whole) and
                    any(hi-lo > width for (lo, hi), width in zip(rounded, widths))):
                temporal = _moving_fan_integrals(record['rays'], layer, face, omega, rays, fans, polynomials,
                                                 widths, duration, max_leaves, arena, whole)
        reposed = None
        if endpoint is not None:
            # One root evaluation serves both routes, as above.
            start, single = (face[4], Q(0), weight, 0), leaf
            first = single(*start)
            leaf = lambda box, a, b, level: first if (box, a, b, level) == start else single(box, a, b, level)
            if pose[0]:
                reposed = _finer_static_pose(first, single, face[4], weight, widths, max_leaves, arena)
        if reposed is not None:
            values, leaves, met = reposed[0], reposed[1], True
        elif temporal is None:
            values, leaves, met = _refine(leaf, face[4], weight, widths, max_leaves, arena,
                                         spatial_only=endpoint is not None)
        else:
            values, leaves, met = temporal[0], temporal[1], True
        if moments_only:
            values = ((Q(0), Q(0)), (Q(0), Q(0)), *values)
        values = tuple(map(W._outward_own, values, (Q(0), Q(0), *widths) if moments_only else widths))
        result = dict(schema=MEASURE_SCHEMA, kind='fixed-cartesian-wall',
            interval_id=interval.interval_id if type(interval) is DifferentialInterval else None,
            plate_id=plate_id, source_key=source_key, source_cones=None if cones is None else
            [[_store_vec(p) for p in cone] for cone in cones], physical_cell_id=cell.cell_id,
            radial_layer=layer.record(), axis=axis, end=end, start_time_s=record['start_time_s'],
            end_time_s=record['end_time_s'], face=dict(origin_m=_store_vec(face[0]),
                tangent_u=_store_vec(face[1]), tangent_v=_store_vec(face[2]), outward_normal=_store_vec(face[3]),
                coordinate_bounds_m=[[_qtext(a), _qtext(b)] for a, b in face[4]], area_jacobian=_qtext(Q(1))),
            inward_volume_bounds_m3=[_qtext(q) for q in values[0]],
            outward_volume_bounds_m3=[_qtext(q) for q in values[1]],
            moment_polynomials=[[[i, j, _qtext(q)] for (i, j), q in sorted(poly.items())] for poly in polynomials],
            moment_bounds=[[_qtext(q) for q in pair] for pair in values[2:]],
            max_widths=[_qtext(q) for q in widths], max_leaves=max_leaves, leaves=leaves,
            met=met, work_units=arena.work_units,
            ownership_measure=('exact-invariant-hemisphere-union' if fixed_hemisphere is not None
                               else 'issued-positive-fan-partition'),
            authority='physical geometry only; no native velocity projection or material stock transfer')
        if endpoint is not None:
            result['kind'] = 'instantaneous-cartesian-face'
            result['endpoint'] = endpoint
            result['evaluation_time_s'] = record[endpoint+'_time_s']
            result['inward_volume_rate_bounds_m3_s'] = result.pop('inward_volume_bounds_m3')
            result['outward_volume_rate_bounds_m3_s'] = result.pop('outward_volume_bounds_m3')
            result['moment_time_measure'] = 'spatial only; no time integration or division by an interval'
            if reposed is not None:
                result['static_pose'] = dict(level=reposed[2], levels=[0, *STATIC_POSE_LEVELS[:reposed[1]-1]],
                    rule='undivided face posed again at finer rational precision; enclosures intersected')
        else:
            result['moment_time_measure'] = 'integrated over the complete physical interval'
        if temporal is not None:
            from . import moving_face_moments as TM
            result['temporal_integration'] = dict(method='issued-fan-partition-fixed-topology-interval-Taylor',
                order=TM.ORDER, decimal_precision=80, integrated_fans=temporal[2],
                owner_fans=len(fans),
                width_allocation='each fan without an exact root enclosure receives the query width divided by '
                                 'the count of such fans; exact fans add no width',
                partition='issued positive nonoverlapping owner fans, one face chart and the complete interval; '
                          'sum checked inside the whole-partition geometric enclosure',
                unresolved='original geometric refinement, same widths and leaf ceiling')
        if moments_only:
            result.pop('inward_volume_rate_bounds_m3_s')
            result.pop('outward_volume_rate_bounds_m3_s')
            result['query'] = 'spatial moments only; no rate acceptance criterion requested'
    return _issue(DifferentialMeasure, result, budget)


def enclose_current_face(current, plate_id, layer, cell, axis, end, *, read, moment_polynomials=(),
                         max_moment_widths=(), max_leaves, budget):
    """Spatial moments before solving for rates; no physical flux is inferred."""
    measured = _enclose_cartesian_face(current, plate_id, layer, cell, axis, end, read=read,
        moment_polynomials=moment_polynomials, max_moment_widths=max_moment_widths,
        max_width_m3=0, max_leaves=max_leaves, budget=budget, endpoint='start')
    record = measured.record()
    record.pop('interval_id')
    record.pop('endpoint')
    record.pop('inward_volume_rate_bounds_m3_s')
    record.pop('outward_volume_rate_bounds_m3_s')
    record.update(kind='current-owned-spatial-face', geometry_id=current.geometry_id,
                  network_id=read.record['network_id'], physical_velocity='not supplied, not inferred')
    return _issue(DifferentialMeasure, record, budget)


def enclose_differential_wall(interval, plate_id, layer, cell, axis, end, *, read,
                              source_key=None, source_cones=None, moment_polynomials=(),
                              max_moment_widths=(), max_width_m3, max_leaves, budget):
    """Issued complete-interval sign-split physical flux and polynomial moments."""
    return _enclose_cartesian_face(interval, plate_id, layer, cell, axis, end, read=read,
        source_key=source_key, source_cones=source_cones, moment_polynomials=moment_polynomials,
        max_moment_widths=max_moment_widths, max_width_m3=max_width_m3, max_leaves=max_leaves, budget=budget)


def enclose_differential_face_at(interval, plate_id, layer, cell, axis, end, *, read, endpoint,
                                 source_key=None, source_cones=None, moment_polynomials=(),
                                 max_moment_widths=(), max_rate_width_m3_s=None, max_leaves, budget):
    """Issued endpoint-owned SPATIAL moments and instantaneous volume rates.

    This is not an interval average. The force lift may use it before the
    resulting actual angular velocity is bound to an interval trajectory.
    """
    return _enclose_cartesian_face(interval, plate_id, layer, cell, axis, end, read=read,
        source_key=source_key, source_cones=source_cones, moment_polynomials=moment_polynomials,
        max_moment_widths=max_moment_widths, max_width_m3=0 if max_rate_width_m3_s is None else max_rate_width_m3_s,
        max_leaves=max_leaves, budget=budget, endpoint=endpoint, moments_only=max_rate_width_m3_s is None)


def _quadratic_radial_planes(face, bounds, layer, inner=None, padding=Q(0), *, vertices=None):
    """Shell bounds in a non-orthogonal radial-wall parameter rectangle.

    Omit inner for both sides. Request each side separately for wrapped projections.

    q(y)=|y|²=L(y)+|y-centre|². The latter convex quadratic has its maximum
    at a rectangle corner. Its exact minimum is checked at corners and at
    the constrained stationary point on every edge (and the origin).
    """
    if vertices is None:
        vertices = tuple(W._point(face, p) for p in W._rectangle(bounds))
    corner_norms = (O._dot(p, p) for p in vertices)
    minimum = maximum = next(corner_norms)
    for squared_norm in corner_norms:
        minimum = min(minimum, squared_norm)
        maximum = max(maximum, squared_norm)
    if minimum:
        u, v = face[1:3]
        aa, ab, bb = O._dot(u, u), O._dot(u, v), O._dot(v, v)
        candidates = [(max(bounds[0][0], min(bounds[0][1], -ab*fixed/aa)), fixed)
                      for fixed in bounds[1]]
        candidates.extend((fixed, max(bounds[1][0], min(bounds[1][1], -ab*fixed/bb)))
                          for fixed in bounds[0])
        if all(a <= 0 <= b for a, b in bounds):
            candidates.append((Q(0), Q(0)))
        for parameter in candidates:
            point = W._point(face, parameter)
            minimum = min(minimum, O._dot(point, point))
            if not minimum:
                break
    lo2, hi2 = layer.bottom_radius_m**2, layer.top_radius_m**2
    if minimum-padding >= hi2 or maximum+padding <= lo2:
        outside = ((Q(0), Q(0), Q(-1)),)
        return (outside, outside) if inner is None else outside
    if minimum-padding >= lo2 and maximum+padding <= hi2:
        return ((), ()) if inner is None else ()
    centre = W._point(face, tuple((a+b)/2 for a, b in bounds))
    deltas = (O._minus(p, centre) for p in vertices)
    residual = max(O._dot(delta, delta) for delta in deltas)
    if inner is None:
        return W._radial_clip_pair(face, centre, residual, lo2, hi2, padding)
    # A wrapped projection must see the original two offsets on every side.
    squared, gradient = O._dot(centre, centre), tuple(2*q for q in centre)
    pad = padding if inner else -padding
    return (W._line(face, gradient, lo2+squared-(0 if inner else residual)+pad),
            W._line(face, tuple(-q for q in gradient), -hi2-squared+(residual if inner else 0)+pad))


def _pose_edge_cross(values, directions, rotations, arena):
    normal, error = _geometry_pose.pose_edge_cross_normal_error(values)
    axis = next((w for w in rotations if any(w)), None)
    if axis is not None:
        with V._work((*normal, error, *(x for v in (*directions, *rotations) for x in v)),
                     arena.resource, convert_values=False):
            arena.work(64+32*len(rotations))
            certified = _geometry_pose.certify_axial_edge_pose(axis, normal, error, directions, rotations)
            if certified is not None:
                return certified
    return normal, error, Q(0)


def _constraint_pose(constraint, a, b, level, arena, *, _validate_only=False):
    """Enclose an oriented halfspace, permitting an exact positive rescaling.

    A homogeneous moving edge may have a constant oriented plane even when
    its cross-product magnitude varies. Its returned representative need not
    equal that cross product; all predicates use the same physical halfspace.

    Validation-only queries share every retained field read and scalar decoder.
    They omit arithmetic only for complete three-vector/two-ray inputs, whose
    decoded Fractions satisfy the pose operators' indexing/arithmetic contract.
    They return False for an unproven shape so the caller can pose the entire
    original constraint once, retaining its numerical refusals and work order.
    """
    if constraint['kind'] == 'snapshot-rotated':
        time = W._decode(constraint['snapshot_offset_s'])
        if _validate_only:
            nested = _constraint_pose(constraint['constraint'], time, time, level, arena,
                                      _validate_only=True)
            if not nested:
                return False
            omega = _load_vec(constraint['angular_velocity_rad_s'])
            return len(omega) == 3
        normal, old_error, offset = _constraint_pose(constraint['constraint'], time, time, level, arena)
        omega = _load_vec(constraint['angular_velocity_rad_s'])
        # exp(0*skew(omega)) is exactly the identity. Read/decode both the
        # complete nested constraint and this velocity before using it.
        # Restrict the shortcut to the original arithmetic's proven shape;
        # malformed or nonstandard inputs retain the numerical refusal path.
        if (type(a) is Q and type(b) is Q and a == b == 0
                and type(level) is int and level >= 0
                and type(normal) is tuple and len(normal) == len(omega) == 3
                and all(type(q) in (int, Q) for q in (*normal, *omega))):
            return normal, old_error, offset
        normal, error = W._pose_vector(normal, omega, a, b, level, arena)
        return normal, old_error+error, offset
    if constraint['kind'] == 'moving-ray-edge':
        values = []
        directions, rotations = [], []
        for ray in constraint['rays']:
            direction = _load_vec(ray['direction'])
            omega = _load_vec(ray['angular_velocity_rad_s'])
            prior = _history(ray.get('prior_rotations', ()))
            if _validate_only and (len(direction) != 3 or len(omega) != 3 or
                                   any(len(w) != 3 for w, _ in prior)):
                return False
            directions.append(direction)
            rotations.extend(w for w, _ in prior)
            rotations.append(omega)
            if not _validate_only:
                values.append(_ray_box(direction, omega, a, b, level, arena, prior)[:2])
        if _validate_only:
            return len(directions) == 2
        return _pose_edge_cross(values, directions, rotations, arena)
    if constraint['kind'] == 'rotated-normal':
        normal = _load_vec(constraint['normal'])
        omega = _load_vec(constraint['angular_velocity_rad_s'])
        if _validate_only:
            return len(normal) == len(omega) == 3
        normal, error = W._pose_vector(normal, omega, a, b, level, arena)
        return normal, error, Q(0)
    if constraint['kind'] == 'fixed-plane':
        normal, error, offset = _load_vec(constraint['normal']), Q(0), W._decode(constraint['offset'])
        if _validate_only:
            return len(normal) == 3
        return normal, error, offset
    raise V.VolumeError('unknown physical differential constraint')


_ORIGINAL_CONSTRAINT_POSE = _constraint_pose


def _voxel_absolute_scale(cell):
    """Same sum of coordinate extrema used by the existing pose padding."""
    total = 0
    for origin, row in zip(cell.origin_m, cell.basis, strict=True):
        lower = origin + sum(b * (lo if b >= 0 else hi)
                             for b, lo, hi in zip(row, cell.lower_m, cell.upper_m, strict=True))
        upper = origin + sum(b * (hi if b >= 0 else lo)
                             for b, lo, hi in zip(row, cell.lower_m, cell.upper_m, strict=True))
        total += max(abs(lower), abs(upper))
    return total


def _literal_plane(literal, posed, cell, inner, scale=None):
    name, sign = literal
    normal, error, offset = posed[name]
    pad = Q(0)
    if error:
        # The padding scale depends on the cell alone. A caller clipping many
        # literals of one cell passes a list to hold that exact value once.
        if scale:
            absolute = scale[0]
        else:
            absolute = _voxel_absolute_scale(cell)
            if scale is not None:
                scale.append(absolute)
        pad = (1 if inner else -1)*error*absolute
    # All support literals use sign*(normal.x-offset)>=0; B clips <=.
    return (*( -sign*q for q in normal), -sign*offset-pad)


_KEY_KINDS = ('fixed-plane', 'rotated-normal', 'snapshot-rotated', 'moving-ray-edge')


def _rigid_plane_path(constraint, *, decoded_rays=None, decoded_key=None):
    """Exact coaxial homogeneous-plane identity, never a fitted pose.

    Commuting rotations add their rotation vectors. An axial ray is fixed,
    so a pole-to-moving-ray edge follows the latter even when the two stored
    ray velocities differ. Noncommuting or genuinely deforming edges return
    None and retain their ordinary certified enclosure.
    """
    zero = (Q(0),)*3
    kind = _KEY_KINDS[decoded_key[0]] if decoded_key is not None else constraint['kind']
    if kind == 'rotated-normal':
        normal, omega = (decoded_key[1], decoded_key[2]) if decoded_key is not None else (
            _load_vec(constraint['normal']), _load_vec(constraint['angular_velocity_rad_s']))
        result = (normal, zero, omega)
    elif kind == 'fixed-plane':
        offset = decoded_key[2] if decoded_key is not None else W._decode(constraint['offset'])
        if offset:
            return None
        normal = decoded_key[1] if decoded_key is not None else _load_vec(constraint['normal'])
        result = (normal, zero, zero)
    elif kind == 'snapshot-rotated':
        old = (_rigid_plane_path(None, decoded_key=decoded_key[3]) if decoded_key is not None
               else _rigid_plane_path(constraint['constraint']))
        if old is None:
            return None
        normal, theta, velocity = old
        offset, omega = (decoded_key[1], decoded_key[2]) if decoded_key is not None else (
            W._decode(constraint['snapshot_offset_s']), _load_vec(constraint['angular_velocity_rad_s']))
        theta = tuple(a+offset*b for a, b in zip(theta, velocity))
        if any(O._cross(theta, omega)):
            return None
        result = normal, theta, omega
    elif kind == 'moving-ray-edge':
        rays = decoded_key[1] if decoded_key is not None else decoded_rays
        if rays is None:
            raw_rays = constraint['rays']
            directions = [_load_vec(ray['direction']) for ray in raw_rays]
            motions = ((_history(ray.get('prior_rotations', ())), _load_vec(ray['angular_velocity_rad_s']))
                       for ray in raw_rays)
        else:
            directions = [direction for direction, _, _ in rays]
            motions = ((history, velocity) for _, velocity, history in rays)
        paths = []
        vectors = []
        for history, omega in motions:
            theta = tuple(sum((w[j]*dt for w, dt in history), Q(0)) for j in range(3))
            paths.append((theta, omega))
            vectors.extend(w for w, _ in history)
            vectors.append(omega)
        axis = next((v for v in vectors if any(v)), zero)
        if any(any(O._cross(axis, v)) for v in vectors):
            return None
        mobile = [i for i, d in enumerate(directions) if not any(axis) or any(O._cross(axis, d))]
        if len(mobile) == 2 and paths[0] != paths[1]:
            return None
        theta, omega = paths[mobile[0]] if mobile else (zero, zero)
        result = O._cross(*directions), theta, omega
    else:
        return None
    normal, theta, omega = result
    if not any(normal):
        return None
    if not any(O._cross(normal, theta)) and not any(O._cross(normal, omega)):
        theta = omega = zero
    return normal, theta, omega


def _plane_identity(constraint, *, decoded_rays=None):
    path = (_rigid_plane_path(constraint) if decoded_rays is None else
            _rigid_plane_path(constraint, decoded_rays=decoded_rays))
    if path is None:
        return None
    return _plane_path_identity(path)


def _plane_path_identity(path):
    normal, theta, omega = path
    first = next(q for q in normal if q)
    return (tuple(q/first for q in normal), theta, omega), (1 if first > 0 else -1)


def _ordered_plane_identities(constraints, owned_groups, fans, raw_rays, rays, memo=None, owner=None):
    # memo: one dict per partition; a fan edge's identity depends only on its two ray records.
    identities = {}
    entries = iter(constraints.items())
    for owner_index, group in owned_groups.items():
        fan = fans[owner_index]
        for index, name in enumerate(group):
            if name in identities:
                continue
            item = next(entries, None)
            if item is None:
                return identities
            actual, constraint = item
            first, second = fan[index], fan[(index+1) % len(fan)]
            pair = constraint.get('rays')
            if (actual != name or constraint['kind'] != 'moving-ray-edge' or type(pair) is not list
                    or len(pair) != 2 or pair[0] is not raw_rays[first] or pair[1] is not raw_rays[second]):
                # The iterator owns the original order, including this fetched item.
                identities[actual] = _plane_identity(constraint)
                for actual, constraint in entries:
                    identities[actual] = _plane_identity(constraint)
                return identities
            hit = None if memo is None else memo.get((first, second))
            if hit is not None and hit[0] is pair[0] and hit[1] is pair[1]:
                identities[name] = hit[2]
                continue
            identities[name] = _plane_identity(constraint, decoded_rays=(rays[first], rays[second]))
            if memo is not None:
                memo[(first, second)] = (pair[0], pair[1], identities[name])
    for name, constraint in entries:
        # Anchor keys (ints and id/encoded tuples) are disjoint from the fan-edge ray-id string pairs above.
        identities[name] = (_plane_identity(constraint) if memo is None or owner is None else
                            _cached_plane_identity(name, constraint, memo, owner))
    return identities


def _frozen_text(value):
    """An encoded value (strings in nested lists) as nested tuples, or None for anything else."""
    if type(value) is str:
        return value
    if type(value) is not list:
        return None
    items = tuple(map(_frozen_text, value))
    return None if None in items else items


def _identity_anchor(constraint, persistent):
    """A key fixing _plane_identity(constraint) within one assembly, with the objects it reads; or None.

    Ray records and a carried chart's constraints are the assembly's own objects (held and compared by
    identity); encoded strings are compared by value. A constraint built afresh for one call has no key.
    """
    kind = constraint.get('kind')
    if kind == 'moving-ray-edge' and len(constraint) == 2:
        rays = constraint['rays']
        if type(rays) is list and len(rays) == 2:
            return (id(rays[0]), id(rays[1])), (rays[0], rays[1])
        return None
    if kind == 'snapshot-rotated' and len(constraint) == 4:
        inner = _identity_anchor(constraint['constraint'], persistent)
        offset, omega = _frozen_text(constraint['snapshot_offset_s']), _frozen_text(constraint['angular_velocity_rad_s'])
        if inner is None or offset is None or omega is None:
            return None
        return ('snapshot', inner[0], offset, omega), inner[1]
    if kind == 'rotated-normal' and len(constraint) == 3:
        normal, omega = _frozen_text(constraint['normal']), _frozen_text(constraint['angular_velocity_rad_s'])
        return None if normal is None or omega is None else (('rotated', normal, omega), ())
    return (id(constraint), (constraint,)) if persistent else None


def _cached_plane_identity(name, constraint, memo, owner):
    """_plane_identity(constraint), kept in the assembly's identity memo when its anchor and booking allow."""
    anchor = _identity_anchor(constraint, name.startswith('carried:'))
    if anchor is None:
        return _plane_identity(constraint)
    key, anchors = anchor
    hit = memo.get(key)
    if hit is not None and len(hit[0]) == len(anchors) and all(a is b for a, b in zip(hit[0], anchors)):
        return hit[1]
    identity = _plane_identity(constraint)
    values = () if identity is None else tuple(q for vector in identity[0] for q in vector)
    # The key's own tuples and encoded strings are retained with the entry, however deep the snapshot chain.
    if _optional_keep(owner, 256+V._keep_bytes(values, 5)+_retained_key_bytes((key, anchors)),
                      'differential-carried-identities'):
        memo[key] = (anchors, identity)
    return identity


def _retained_key_bytes(value):
    """Bytes of a memo key's tuples, strings, bytes and integers; other referenced objects are owned elsewhere."""
    if type(value) is tuple:
        return sys.getsizeof(value)+sum(map(_retained_key_bytes, value))
    return sys.getsizeof(value) if type(value) in (str, int, bytes) else 0


def _interface_identity(constraint, *, _plane=None, _memo=None):
    identity = _plane_identity(constraint) if _memo is None else _cached_plane_identity(_plane, constraint, *_memo)
    return _oriented_interface_identity(constraint, identity)


def _oriented_interface_identity(constraint, identity):
    if identity is not None:
        return ('rigid', identity[0]), identity[1]
    if constraint['kind'] == 'moving-ray-edge':
        forward = canonical_json(constraint['rays'])
        reverse = canonical_json(list(reversed(constraint['rays'])))
        return ('deforming-ray-edge', min(forward, reverse)), (1 if forward <= reverse else -1)
    return None


_last_planes = None, {}     # the last support asked about, and its planes by constraint name


def _decoded_plane_key(decoded):
    """Adapt point boxes from _decode_constraint_inputs to _rigid_plane_path without retaining histories."""
    kind = decoded[0]
    if kind == 'moving-ray-edge':
        return 3, tuple((tuple(lo for lo, _ in vector), omega, prior) for vector, prior, omega in decoded[1])
    if kind == 'snapshot-rotated':
        return 2, decoded[1], decoded[3], _decoded_plane_key(decoded[2])
    return _KEY_KINDS.index(kind), tuple(lo for lo, _ in decoded[1]), decoded[2]


def _support_plane(support_id, name, constraint, *, decoded=None):
    """_interface_identity of a support's constraint. All contacts of a support follow each other, so one is held."""
    if decoded is not None:
        path = _rigid_plane_path(None, decoded_key=_decoded_plane_key(decoded))
        return _oriented_interface_identity(constraint, None if path is None else _plane_path_identity(path))
    global _last_planes
    held, planes = _last_planes
    if held != support_id:
        planes = {}
        _last_planes = support_id, planes
    if name not in planes:
        planes[name] = _interface_identity(constraint)
    return planes[name]


class _AngularCache:
    """Proof cache for one partition assembly."""
    __slots__ = ('entries', 'fans', 'owner', 'texts', 'exchange')

    def __init__(self, owner):
        self.entries = {}
        self.exchange = None
        self.texts = {}   # each text used in the proof keys, held and booked once
        self.owner = owner
        # (id(chart), plate, owner fan) -> [chart, consistent literals, angular outcome or None]
        self.fans = {}

    def remember(self, angular_key, context_key, result):
        texts = self.texts
        fresh = {text for text in (context_key, *(text for text, _ in angular_key)) if text not in texts}
        self.owner.stack.enter_context(self.owner.resource.reserve(
            192+72*len(angular_key)+sum(128+2*len(text) for text in fresh), category='differential-angular-proof-cache'))
        texts.update(zip(fresh, fresh, strict=True))
        self.entries[tuple((texts[text], sign) for text, sign in angular_key), texts[context_key]] = result


class _PoseCache:
    """Memoised constraint poses with pre-scaled normals for one partition assembly."""
    __slots__ = ('entries', 'owner')

    def __init__(self, owner):
        self.entries = {}
        self.owner = owner


def _constraint_identity_key(name, constraint, memo=None, owner=None):
    identity = (_interface_identity(constraint) if memo is None else
                _interface_identity(constraint, _plane=name, _memo=(memo, owner)))
    return identity[0] if identity is not None else name


def _restored_identity_key(name, constraint, region, memo, owner):
    """_constraint_identity_key of a saved row's constraint, kept in ``memo`` for one assembly.

    A decoded row shares no objects with the assembly, so the object-based memo can't match it. Its save key fixes
    the geometry and region, and partition_physical_support builds an owner edge from its name alone and every other
    constraint from its name and region.
    """
    at = name if name.startswith('owner:') else (region, name)
    key = memo.get(at)
    if key is None:
        key = _constraint_identity_key(name, constraint)
        values = tuple(q for vector in key[1] for q in vector) if key[0] == 'rigid' else ()
        if _optional_keep(owner, 256+V._keep_bytes(values, 5)+_retained_key_bytes((at, key)),
                          'differential-restored-identities'):
            memo[at] = key
    return key


def partition_stream_query_counts(partition):
    """Return (component_count, pair_query_sum) for stream_allowance without whole-partition expansion."""
    cached = getattr(partition, '_stream_query_counts', None)
    if cached is not None:
        return cached
    counter = _counting.PairQueryCounter(contiguous=False)
    for support in partition.supports:
        row = support.record()
        tokens = {}
        for part in row['components']:
            counter.add_component()
            for name, _ in part['constraints']:
                constraint = row['constraints'][name]
                token = tokens.get(name)
                if token is None:
                    identity = _interface_identity(constraint)
                    token = (tuple(row['voxel_index']), row['source_chart_id'],
                             identity[0] if identity is not None else name)
                    tokens[name] = token
                counter.add_token(token)
    return counter.count, counter.pair_sum


def _shape_item(constraint, sign):
    identity = _interface_identity(constraint)
    if identity is not None:
        (kind, value), orientation = identity
        form = [kind, [_store_vec(v) for v in value]] if kind == 'rigid' else [kind, value.decode('ascii')]
        return [form, orientation*sign]
    return [constraint, sign]


def _shape_key(constraints, literals, *, memo=None):
    """sha256 of a cell's own bounding half-spaces: each literal's plane in canonical form times its side, equal items
    dropped, encoded items sorted. No name, id, index, chart or volume enters. Bound to the stored form: a ray record
    grows each interval, so the key names a shape within one graph record, never a cell across intervals."""
    return _geometry_pose.canonical_set_sha256(
        literals, lambda item: canonical_json(_shape_item(constraints[item[0]], item[1])), memo=memo)


def _material_plane(constraint, omega):
    """Does the plane move with the material, so that nothing crosses it?

    A carried chart is a snapshot of an accepted boundary advected rigidly
    with the material rate: a material surface by construction, whatever
    literal it was a snapshot of. A fan edge whose rays have different
    carriers has no symbolic rigid path, but its snapshot at one instant is
    a definite plane, and the path decides nothing about materiality.
    """
    if (constraint['kind'] == 'snapshot-rotated' and
            _load_vec(constraint['angular_velocity_rad_s']) == tuple(omega)):
        return True
    path = _rigid_plane_path(constraint)
    if path is None:
        return False
    normal, theta, velocity = path
    return velocity == omega or (not any(O._cross(normal, theta)) and
        not any(O._cross(normal, velocity)) and not any(O._cross(normal, omega)))


def _consistent_literals(literals, identities):
    """Remove exact duplicate inequalities; None proves zero 3-D measure."""
    seen, result = {}, []
    for name, sign in literals:
        identity = identities[name]
        if identity is None:
            result.append((name, sign))
            continue
        key, orientation = identity
        orientation *= sign
        if key in seen:
            if seen[key] != orientation:
                return None
            continue
        seen[key] = orientation
        result.append((name, sign))
    return tuple(result)


def _material_frame_vector(vector, omega, past):
    """A (direction, velocity, history) seen from a frame turned by ``past`` and turning at ``omega``, or None.

    Turns about one axis add up exactly, so a direction that has only moved with the material comes out as stored:
    posing its past turn and the frame's apart would round each and lose that equality. One along the axis never
    moves.
    """
    direction, velocity, history = vector
    if any(O._cross(velocity, omega)) or any(O._cross(velocity, past)):
        return None
    vectors = *(w for w, _ in history), velocity, omega, past
    axis = next((w for w in vectors if any(w)), None)
    if axis is None:
        return direction, velocity, ()
    if any(any(O._cross(axis, w)) for w in vectors):
        turns = (*history, (tuple(-q for q in past), Q(1))) if any(past) else history
    elif not any(O._cross(axis, direction)):
        return direction, (Q(0),)*3, ()
    else:
        total = tuple(sum((w[j]*dt for w, dt in history), -past[j]) for j in range(3))
        turns = ((total, Q(1)),) if any(total) else ()
    return direction, tuple(a-b for a, b in zip(velocity, omega, strict=True)), turns


def _earlier_turn(rays, fans, omega):
    """The turn a plate's material made before the interval, if it is about the plate's present axis; else none."""
    turn = next((tuple(sum((w[j]*dt for w, dt in _ray_parts(rays[name])[2]), Q(0)) for j in range(3))
                 for fan in fans for name in fan if _ray_parts(rays[name])[1] == omega), None)
    return (Q(0),)*3 if turn is None or any(O._cross(turn, omega)) else turn


def _on_axis(direction, velocity, history):
    """Do all these turns leave ``direction`` where it is?"""
    return not any(O._cross(direction, velocity)) and all(
        not any(O._cross(direction, w)) for w, _ in history)


def _material_frame_constraint(constraint, omega, past):
    """Change an angular predicate's frame, not its physical support."""
    vectors = _constraint_edge_ray_paths(constraint, normals=True)
    if vectors is None:
        return None
    vectors = tuple(_material_frame_vector(vector, omega, past) for vector in vectors)
    if None in vectors:
        return None
    # A plane turns with one of its vectors if the other has the same motion, or if both motions leave it in place.
    motion = next((motion for _, *motion in vectors if all(own == motion or
                   _on_axis(direction, *own) and _on_axis(direction, *motion) for direction, *own in vectors)), None)
    if motion is None:
        return dict(kind='moving-ray-edge', rays=[dict(direction=_store_vec(direction),
            angular_velocity_rad_s=_store_vec(velocity), prior_rotations=_history_record(history))
            for direction, velocity, history in vectors])
    normal = vectors[0][0] if len(vectors) == 1 else O._cross(vectors[0][0], vectors[1][0])
    velocity, history = motion
    rates = *(w for w, _ in history), velocity
    result = dict(kind='rotated-normal', normal=_store_vec(normal), angular_velocity_rad_s=_store_vec(rates[0]))
    for (_, dt), rate in zip(history, rates[1:], strict=True):
        result = dict(kind='snapshot-rotated', constraint=result, snapshot_offset_s=_qtext(dt),
                      angular_velocity_rad_s=_store_vec(rate))
    return result


def _optional_keep(owner, size, category):
    """Book ``size`` on ``owner`` for a value worth keeping but not needed; False books and refuses nothing."""
    with ExitStack() as admission:
        if admission.enter_context(owner.resource.try_reserve(size, category=category)):
            owner.stack.enter_context(admission.pop_all())
            return True
    return False


def _angular_frame_keep(frames, name, held, arena):
    """Optionally book one scratch entry of _angular_possible on the caller's arena; unfunded, it is not kept."""
    text = held[1] if type(held) is tuple else held   # canonical bytes, or None for an unsupported frame
    if _optional_keep(arena, 256+4*len(text or ''), 'differential-angular-frame-scratch'):
        frames[name] = held


def _angular_possible(literals, constraints, omega, duration, arena, cache, owner_rays=(), *,
                      owner_ray_ids=(), decoded_rays=None, _record_rays=None, _frames=None, _poses=None,
                      past=(Q(0),)*3):
    """Prove zero angular measure in a material-corotating frame.

    Independent world-frame pose errors otherwise turn a shared moving vertex
    into many spurious possible overlaps. The frame change is exact for the
    declared coaxial paths. ``past`` is the material's turn before this
    interval: left in, it is rounded in each plane, and pieces that only touch
    look as if they overlap from the second interval on. A homogeneous cone has positive volume somewhere
    iff it has positive volume inside the unit cube; no voxel is approximated
    by that cube. An unresolved/noncoaxial case is retained.

    ``_frames`` is one caller's scratch for one ``constraints`` mapping, omega,
    past, duration and ray record: each name's transformed constraint with its key
    text, and each owner fan's context key, are then made once.
    ``_poses`` is the assembly's pose cache: a transformed constraint's pose,
    and in ``cache`` each owner fan's ray boxes, are kept for the pass if they
    can be booked; otherwise they serve this proof from scratch as before.
    """
    # A non-coaxial owner ray is possible before any key is made; such a key is never stored.
    if owner_rays is None and decoded_rays is not None and any(
            any(O._cross(decoded_rays[name][1], omega)) for name in owner_ray_ids):
        return True
    entries, owner = ({}, arena) if cache is None else (cache.entries, cache.owner)
    angular = []
    for name, sign in literals:
        original = constraints[name]
        if original['kind'] == 'fixed-plane':
            continue
        held = None if _frames is None else _frames.get(name)
        if held is None:
            transformed = _material_frame_constraint(original, omega, past)
            held = transformed, None if transformed is None else canonical_json(transformed)
            if _frames is not None:
                _angular_frame_keep(_frames, name, held, arena)
        if held[0] is None:
            return True
        angular.append((*held, sign))
    angular_key = tuple((text, sign) for _, text, sign in angular)
    fan = None   # no constraint name is a tuple
    if owner_rays is None:
        owner_rays = () if _record_rays is None else tuple(_record_rays[name] for name in owner_ray_ids)
        if _frames is not None:
            fan = 'owner-fan', tuple(owner_ray_ids)
    context_key = None if fan is None else _frames.get(fan)
    if context_key is None:
        context_key = canonical_json(dict(owner_rays=owner_rays, duration_s=_qtext(duration),
                                    angular_velocity_rad_s=_store_vec(omega), past=_store_vec(past)))
        if fan is not None:
            _angular_frame_keep(_frames, fan, context_key, arena)
    key = angular_key, context_key
    if key in entries:
        return entries[key]
    exchange = None if cache is None else cache.exchange
    if exchange is not None:
        digest = exchange.digest(angular_key, context_key)
        shared = exchange.received.get(digest)
        if shared is not None:
            cache.remember(angular_key, context_key, shared)
            return shared
    if decoded_rays is None:
        if any(any(O._cross(_load_vec(ray['angular_velocity_rad_s']), omega)) for ray in owner_rays):
            return True
    elif any(any(O._cross(decoded_rays[name][1], omega)) for name in owner_ray_ids):
        return True
    with B._ChildArena(owner) as scratch:
        posed = tuple((_cached_constraint_pose(value, duration, scratch, _poses, _optional_key=text), sign)
                      for value, text, sign in angular)
        # The owner triangle is the positive cone of its actual three rays.
        # A separating literal excludes that entire cone if all three exact
        # ray/plane dot products have nonpositive certified upper bounds.
        # This cheap proof precedes polyhedral clipping, retaining tangencies
        # as zero positive volume, never comparing with a numerical epsilon.
        # The context key is these rays, omega and duration: their boxes are made once for the pass.
        generators = entries.get(context_key)   # proof keys are tuples, never this bytes key
        if generators is not None:
            pass
        else:
            framed = tuple(_material_frame_vector(ray, omega, past) for ray in (map(_ray_key, owner_rays)
                           if decoded_rays is None else (_ray_parts(decoded_rays[name]) for name in owner_ray_ids)))
            if None in framed:
                return True
            generators = tuple(_ray_box(direction, velocity, Q(0), duration, 0, scratch, history)[:2]
                               for direction, velocity, history in framed)
        if cache is not None and context_key not in entries and _optional_keep(owner, 128+2*len(context_key)+V._keep_bytes(
                tuple(q for point, error in generators for q in (*point, error)), 1+2*len(generators)),
                'differential-angular-proof-cache'):
            entries[context_key] = generators
        separated = False
        for (normal, error, offset), sign in posed:
            if generators and not offset and all(sign*O._dot(normal, point)+
                error*sum(map(abs, point))+point_error*sum(map(abs, normal))+error*point_error <= 0
                for point, point_error in generators):
                separated = True
                break
        scratch.work(8*len(posed)*len(generators))
        cube = V.CartesianCell((-1, -1, -1), (1, 1, 1), budget=owner.resource)
        # One exact kernel from the box to the sign of the volume; only that
        # sign leaves (integration_volume_bounds._resident).
        K = B._resident()
        poly = () if separated else K._owned_box(cube, scratch)
        for (normal, error, offset), sign in posed:
            if not poly:
                break
            if offset:
                return True
            poly = K._clip(poly, K._plane((*(-sign*q for q in normal), 3*error)), scratch)
            if not poly:
                break
        result = bool(poly) and K._volume(poly, scratch) > 0
    if cache is not None:
        cache.remember(angular_key, context_key, result)
        if exchange is not None:
            exchange.offer(digest, result)
    return result


def _require_coaxial(w, axis, arena):
    if not any(w):
        return
    if axis[0] is None:
        axis[0] = w
        return
    arena.work(1)
    if any(O._cross(w, axis[0])):
        raise V.VolumeError('multi-ridge birth partition requires coaxial angular velocities')


def _ridge_fan_indices(current, plate, fans, rays, omega, ridge_ids, arena, budget, *, path_index):
    """Return ridge IDs in plate fan order, proving each group's exterior sweep."""
    ridges = tuple(sorted(ridge_ids))
    segments = vertices = name_bytes = 0
    for rid in ridges:
        path = path_index[rid]
        names = path['vertex_ids']
        vertices += len(names)
        segments += len(names) - (not path.get('closed'))
        name_bytes += sum(64 + 4 * (7 + len(name)) for name in names)

    # Full plate fans include both endpoints of every supplying path.
    def vector_width(vec):
        return sum(V._bits(q) for q in vec)

    width = vector_width(omega)
    for key in chain.from_iterable(fans):
        direction, velocity, history = _ray_parts(rays[key])
        width = max(width, vector_width(direction), vector_width(velocity))
        for turn, _ in history:
            width = max(width, vector_width(turn))

    with ExitStack() as admitted:
        admitted.enter_context(budget.reserve(
            _wp23_work_bytes(4 * width, 12) + 512 * (segments + vertices)
            + 2048 * len(fans) + name_bytes, category='differential-ridge-fan-classification'))
        axis = [omega if any(omega) else None]
        stationary, coaxial_checked, on_axis = {}, set(), {}
        ridge_edges, vertex_ridges, by_ridge = {}, {}, {}
        u_none, directed = [], set()

        def _ray_stationary_in_plate(key):
            if key not in stationary:
                d, w, past = _ray_parts(rays[key])
                if w == omega:
                    stationary[key] = True
                else:
                    arena.work(2 + len(past))
                    stationary[key] = _on_axis(d, w, past) and not any(O._cross(d, omega))
            return stationary[key]

        def _ensure_ray_coaxial(key):
            if key not in coaxial_checked:
                _, w, past = _ray_parts(rays[key])
                _require_coaxial(w, axis, arena)
                for turn, _ in past:
                    _require_coaxial(turn, axis, arena)
                coaxial_checked.add(key)

        def _ray_on_common_axis(key):
            if key not in on_axis:
                arena.work(1)
                on_axis[key] = not any(O._cross(rays[key][0], axis[0]))
            return on_axis[key]

        def _rigid_edge_velocity(u, v):
            if _ray_stationary_in_plate(u) and _ray_stationary_in_plate(v):
                return omega, True
            _ensure_ray_coaxial(u)
            _ensure_ray_coaxial(v)
            _, wu, hu = _ray_parts(rays[u])
            _, wv, hv = _ray_parts(rays[v])
            if wu == wv and hu == hv:
                return wu, False
            # A stopped equatorial ray need not be a pole of the common turn.
            if _ray_on_common_axis(u):
                return wv, False
            if _ray_on_common_axis(v):
                return wu, False
            raise V.VolumeError('non-rigid multi-ridge birth edge has no proved sweep')

        def check_group(group, ridge):
            directed.clear()
            for index in group:
                a, b, c = fans[index]
                for edge in ((a, b), (b, c), (c, a)):
                    reverse = edge[1], edge[0]
                    if reverse in directed:
                        directed.remove(reverse)
                    else:
                        directed.add(edge)
            for u, v in directed:
                if ridge is not None and ridge_edges.get(frozenset((u, v))) != ridge:
                    if not (_ray_stationary_in_plate(u) and _ray_stationary_in_plate(v)):
                        raise V.VolumeError('multi-ridge birth region boundary moves relative to plate '
                                            'away from its ridge; unique ridge crossing is not proved')
                    continue
                velocity, fixed = _rigid_edge_velocity(u, v)
                if fixed:
                    continue
                # The common turn fixes relative spin. Endpoint signs bound the minor arc.
                arena.work(5)
                delta = tuple(a - b for a, b in zip(velocity, omega, strict=True))
                qu, qv = rays[u][0], rays[v][0]
                outward = O._cross(qv, qu)
                su = O._dot(outward, O._cross(delta, qu))
                sv = O._dot(outward, O._cross(delta, qv))
                if ridge is None:
                    if su > 0 or sv > 0:
                        raise V.VolumeError('residual non-ridge exterior boundary has unresolved outward '
                                            'or non-rigid motion; birth coverage is not proved')
                elif su < 0 or sv < 0:
                    raise V.VolumeError('assigned ridge edge does not sweep nonnegatively outward; '
                                        'unique ridge crossing is not proved')

        try:
            for rid in ridges:
                path = path_index[rid]
                verts = tuple('vertex:' + name for name in path['vertex_ids'])
                for a, b in pairwise(chain(verts, verts[:1] if path.get('closed') else ())):
                    edge = frozenset((a, b))
                    if ridge_edges.setdefault(edge, rid) != rid:
                        raise V.VolumeError('multiple spreading ridges share a boundary edge; '
                                            'unique ridge crossing is not proved')
                for key in verts:
                    if not _ray_stationary_in_plate(key):
                        if vertex_ridges.setdefault(key, rid) != rid:
                            raise V.VolumeError('multiple spreading ridges share a moving vertex on one plate; '
                                                'unique ridge crossing is not proved')
                by_ridge[rid] = []
            owner = [None] * len(fans)
            for i, fan in enumerate(fans):
                a, b, c = fan
                direct = {rid for edge in ((a, b), (b, c), (c, a))
                          if (rid := ridge_edges.get(frozenset(edge))) is not None}
                touch = {vertex_ridges[v] for v in fan if v in vertex_ridges}
                if len(direct) > 1:
                    raise V.VolumeError('ownership fan borders multiple spreading ridges; '
                                        'unique ridge crossing is not proved')
                if direct:
                    rid = next(iter(direct))
                    if touch - direct:
                        raise V.VolumeError('ridge fan touches another spreading ridge at a moving vertex; '
                                            'unique ridge crossing is not proved')
                elif len(touch) > 1:
                    raise V.VolumeError('non-ridge fan touches multiple spreading ridges; '
                                        'unique ridge crossing is not proved')
                elif touch:
                    rid = next(iter(touch))
                else:
                    # Stationary fans cannot touch a moving vertex.
                    u_none.append(i)
                    continue
                owner[i] = rid
                by_ridge[rid].append(i)
            for rid in ridges:
                check_group(by_ridge[rid], rid)
            check_group(u_none, None)
            return tuple(owner)
        except BaseException as failure:
            _failure_owner = _preserve_workspace(failure, admitted)
            raise
        finally:
            ridge_edges.clear()
            vertex_ridges.clear()
            coaxial_checked.clear()
            stationary.clear()
            on_axis.clear()
            by_ridge.clear()
            u_none.clear()
            directed.clear()
            owner = verts = edge = direct = touch = a = b = c = key = None


def _filter_birth_fans(plate_fans, birth_fans, ordinal):
    spec = None if birth_fans is None else birth_fans.get(ordinal)
    if spec is None:
        return plate_fans
    owner, rid = spec
    return tuple(i for i in plate_fans if owner[i] == rid)


def _supplies_plate(row, plate):
    if row['kind'] == S.RIDGE:
        for side in row['supplies']:
            if row[side + '_plate_id'] == plate:
                return True
    return False



def _merged_start_fans(record, fans, rays, budget):
    """Lossless convex unions of conforming fans with a shared exact pose.

    Internal diagonals do not define physical birth. Cancel them only after
    the existing exact union proof certifies identical coverage, convexity and
    no hole. Different accumulated poses are never merged using rounded rays.
    """
    rings = [(tuple(fan), (i,)) for i, fan in enumerate(fans)]
    failed = set()
    with budget.reserve(65536+128*len(fans)**2, category='differential-start-fan-union'):
        while True:
            edges, pairs = {}, set()
            for i, (ring, _) in enumerate(rings):
                for a, b in zip(ring, ring[1:]+ring[:1]):
                    if (b, a) in edges:
                        pairs.add((edges[b, a], i))
                    edges[a, b] = i
            merged = False
            for i, j in sorted(pairs):
                left, li = rings[i]; right, ri = rings[j]
                identity = left, right
                if identity in failed:
                    continue
                names = set(left+right)
                histories = {canonical_json(record['rays'][name].get('prior_rotations', [])) for name in names}
                if len(histories) != 1:
                    failed.add(identity); continue
                points = {name: _ray_parts(rays[name])[0] for name in names}
                try:
                    union = V.convex_cone_union((tuple(points[n] for n in left),
                                                tuple(points[n] for n in right)), budget=budget)
                except V.VolumeError:
                    failed.add(identity); continue
                lookup = {_scale_ray(p): name for name, p in points.items()}
                joined = tuple(lookup[_scale_ray(p)] for p in union)
                rings[i] = joined, tuple(sorted(li+ri))
                del rings[j]
                merged = True
                break
            if not merged:
                break
    return tuple(rings)


def _v2_scaled(values):
    """V-2: (whole numerators, one positive denominator) of ints and fractions; None for any other type."""
    if any(type(q) is not Q and type(q) is not int for q in values):
        return None
    d = math.lcm(*(q.denominator for q in values))
    return tuple(q.numerator*(d//q.denominator) for q in values), d


def _v2_points(vertices):
    """V-2: a voxel's vertices as whole-number triples over one denominator, or None."""
    flat = _v2_scaled(tuple(q for p in vertices for q in p))
    if flat is None:
        return None
    n, d = flat
    return tuple(n[i:i+3] for i in range(0, len(n), 3)), d


def _v2_signed(whole, sign):
    """V-2: _v2_scaled(sign*v) from _v2_scaled(v): the numerators negated, the denominator kept."""
    if whole is None or sign == 1:
        return whole
    return tuple(-q for q in whole[0]), whole[1]


def _v2_max(normal, whole, vertices, points, offset=0, sign=1):
    """V-2: max(sign*(O._dot(normal, p)-offset) for p in vertices) as the same fraction; whole numbers when every
    input is an int or a fraction, else today's statements. The largest does not depend on how its members are
    written, and dn*d > 0, so the largest numerator gives the largest value."""
    if (whole is None or points is None or type(sign) is not int    # Q-2: a carried sign comes from a record
            or (type(offset) is not Q and type(offset) is not int)):
        return max(sign*(O._dot(normal, p)-offset) for p in vertices)
    (a, b, c), dn = whole
    rows, d = points
    return Q(max(sign*(a*x+b*y+c*z) for x, y, z in rows), dn*d)-sign*offset


@inclusive_timing('partition_physical_support')
def partition_physical_support(interval, plate_id, layer, voxel, *, source_key,
                               kind='inherited', source_cones=None, exclusion_cells=(),
                               max_components, budget, _owner_face_ids=None, _source_chart=None,
                               _start_fans=None, _owner_fan_indices=None, _pose_cache=None,
                               _angular_cache=None, _interval_record=None, _owned_result=False, _points=None,
                               _plane_identities=None, _rays=None, _vertices=None, _plate=None, _fan_poses=None,
                               _chart_poses=None, _component_ids=True, _identity_owner=None, _cone_cache=None,
                               birth_boundary_id=None, _birth_other_count=None):
    """Conforming convex angular pieces valid over the WHOLE interval.

    A birth domain is current ownership minus the actual advected start owner.
    The complement is the disjoint union of all OTHER start owners, transported
    by this target material rotation; the complete spherical fan partition
    proves that identity. Internal triangulation is never Boolean-subtracted.
    For standalone births on a plate supplied by several ridges, identify
    the supplying path with birth_boundary_id, even for a subset of faces.
    Paths identify all-time cells, including those with zero endpoint volume.
    Only a provably zero outer polyhedron is pruned. No positive sliver, thermal
    surrogate or endpoint sample decides physical support. The finite work
    ceiling is caller-supplied and does not authorise material culling.
    """
    record, omega, rays, fans = _unpack(interval, plate_id, budget, _record=_interval_record, _rays=_rays,
                                        _plate=_plate)
    full_fans = fans
    if _owner_face_ids is not None:
        fans = tuple(tuple(row['ray_ids']) for row in record['ownership_fans']
            if row['plate_id'] == plate_id and row['face_id'] in _owner_face_ids)
    static = type(interval) is CurrentGeometry
    identity_id = interval.geometry_id if static else interval.interval_id
    if type(layer) is not V.RadialLayer or layer.radius_m != W._decode(record['radius_m']) or type(voxel) is not V.CartesianCell:
        raise V.VolumeError('physical radial layer and actual fixed voxel required')
    cone_hit = _cone_cache is not None and source_cones is not None and _cone_cache[0] is not None
    if cone_hit:
        cones, cone_normals = _cone_cache[0]
    else:
        cones = (None,) if source_cones is None else tuple(V.convex_cone_union((cone,), budget=budget) for cone in source_cones)
        cone_normals = None
    constraints, initial, subtract = {}, [], []
    known = {}      # constraints the assembly has already posed: the cache entry its own lookup would return
    def fan_names(fan, prefix, advected_start=False):
        names = []
        for first, second in zip(fan, fan[1:]+fan[:1]):
            name = _directed_edge_name(prefix, first, second)
            if advected_start:
                if any(_ray_parts(rays[name])[2] for name in (first, second)):
                    constraint = dict(kind='snapshot-rotated', snapshot_offset_s=_qtext(Q(0)),
                        constraint=dict(kind='moving-ray-edge', rays=[record['rays'][first], record['rays'][second]]),
                        angular_velocity_rad_s=_store_vec(omega))
                else:
                    constraint = dict(kind='rotated-normal', normal=_store_vec(O._cross(rays[first][0], rays[second][0])),
                                      angular_velocity_rad_s=_store_vec(omega))
            else:
                constraint = dict(kind='moving-ray-edge', rays=[record['rays'][first], record['rays'][second]])
                if _fan_poses and (first, second) in _fan_poses:
                    known[name] = _fan_poses[first, second]
            constraints[name] = constraint
            names.append(name)
        return tuple(names)
    selected_fans = range(len(fans)) if _owner_fan_indices is None else _owner_fan_indices
    supply_count = 0
    if not static and kind == 'birth' and _start_fans is None:
        for row in record['boundary_paths']:
            if _supplies_plate(row, plate_id):
                supply_count += 1
                if supply_count == 2:
                    break
    with B._Arena(budget) as arena:
        if supply_count < 2:
            owned_groups = {i: fan_names(fans[i], 'owner') for i in selected_fans}
        else:
            with ExitStack() as admitted:
                admitted.enter_context(budget.reserve(4096 + 256 * len(record['boundary_paths']),
                                                       category='differential-ridge-path-index'))
                try:
                    path_index = {row['boundary_id']: row for row in record['boundary_paths']
                                  if _supplies_plate(row, plate_id)}
                    if birth_boundary_id not in path_index:
                        raise V.VolumeError('multi-ridge birth requires a supplying birth_boundary_id')
                    admitted.enter_context(budget.reserve(
                        256 + 64 * len(full_fans) + (64 + 8 * len(fans) if _owner_face_ids is not None else 0),
                        category='differential-birth-owner'))
                    local_to_full = None
                    if _owner_face_ids is not None:
                        plate_rows = (row for row in record['ownership_fans'] if row['plate_id'] == plate_id)
                        local_to_full = tuple(i for i, row in enumerate(plate_rows) if row['face_id'] in _owner_face_ids)
                    owner = _ridge_fan_indices(record, plate_id, full_fans, rays, omega, path_index, arena, budget,
                                               path_index=path_index)
                    owned_groups = {i: fan_names(fans[i], 'owner') for i in selected_fans
                                    if owner[local_to_full[i] if local_to_full is not None else i] == birth_boundary_id}
                except BaseException as failure:
                    _failure_owner = _preserve_workspace(failure, admitted)
                    raise
                finally:
                    owner = path_index = local_to_full = None
        start_groups, outside_groups = (), ()
        if kind == 'birth':
            start_groups = _start_fans
            if start_groups is None:
                other_fans = tuple(tuple(row['ray_ids']) for row in record['ownership_fans'] if row['plate_id'] != plate_id)
                _birth_other_count = len(other_fans)
                start_groups = _merged_start_fans(record, other_fans, rays, budget)
            outside_groups = tuple(fan_names(fan, 'birth-outside-owner', True) for fan, _ in start_groups)
        computed_normals = [] if (not cone_hit and source_cones is not None
                                  and _cone_cache is not None and _identity_owner is not None) else None
        for j, cone in enumerate(cones):
            names, carried = [], ()
            if _source_chart is not None:
                for name, value in _source_chart['constraints'].items():
                    constraints['carried:'+name] = value
                    if _chart_poses is not None and name in _chart_poses:
                        known['carried:'+name] = _chart_poses[name]
                carried = tuple(('carried:'+name, sign) for name, sign in _source_chart['literals'])
            if cone is not None:
                normals = cone_normals[j] if cone_hit else V._cone_normals(cone)
                if computed_normals is not None:
                    computed_normals.append(normals)
                for k, normal in enumerate(normals):
                    name = 'source:%d:%d' % (j, k)
                    constraints[name] = dict(kind='rotated-normal', normal=_store_vec(normal), angular_velocity_rad_s=_store_vec(omega))
                    names.append(name)
            for i, owner in owned_groups.items():
                # If all three actual ray paths use this material velocity, this
                # whole current fan IS its advected start fan. Its birth difference
                # is identically empty, including any accumulated prior pose.
                if kind == 'birth' and all(_ray_parts(rays[name])[1] == omega for name in fans[i]):
                    continue
                if kind == 'birth':
                    for k, outside in enumerate(outside_groups):
                        initial.append((('owner-fan', i, 'advected-other-owner', k),
                                        tuple((name, 1) for name in (*owner, *outside))))
                else:
                    initial.append((('owner-fan', i, 'source-cone', j),
                                    (*carried, *((name, 1) for name in (*owner, *names)))))
        for i, cell in enumerate(exclusion_cells):
            group = []
            for j, plane in enumerate(O._box_planes(cell)):
                name = 'excluded:%s:%d' % (cell.cell_id, j)
                constraints[name] = dict(kind='fixed-plane', normal=_store_vec(tuple(-q for q in plane[:3])), offset=_qtext(-plane[3]))
                group.append(name)
            subtract.append(tuple(group))
        duration = W._decode(record['duration_s'])
        past = _earlier_turn(rays, fans, omega) if _plate is None else _plate[2]
        identities = _ordered_plane_identities(constraints, owned_groups, fans, record['rays'], rays,
                                               _plane_identities, _identity_owner)
        arena.keep(tuple(q for item in identities.values() if item is not None
                         for vector in item[0] for q in vector), objects=2*len(identities))
        posed = {name: known[name] if name in known else
                 _cached_constraint_pose(value, duration, arena, _pose_cache, _with_whole=True)
                 for name, value in constraints.items()}
        vertices, absolute = (voxel._vertices(), None) if _vertices is None else _vertices
        if absolute is None:
            absolute = sum(max(abs(p[j]) for p in vertices) for j in range(3))
        outer_planes = {(name, sign): (*(-sign*q for q in normal), -sign*offset+error*absolute)
                        for name, (normal, error, offset, _) in posed.items() for sign in (-1, 1)}
        arena.work((16+8*len(vertices))*len(outer_planes))
        # V-2: each posed normal scaled once (an outer plane's normal is -sign*normal); the voxel's points as
        # the grid loop wrote them when it passes them (sweep w5 items 1 and 2).
        points = _v2_points(vertices) if _points is None else _points
        impossible = {literal for literal, plane in outer_planes.items()
                      if (any(plane[:3]) and -_v2_max(plane[:3], _v2_signed(posed[literal[0]][3], -literal[1]),
                                                      vertices, points, plane[3], -1) >= 0)
                      or (not any(plane[:3]) and plane[3] < 0)}
        # The immutable box and exact halfspace broad phase are shared across
        # every candidate. This is only a proof of zero positive volume; no
        # small magnitude, endpoint sample or approximate hull is consulted.
        # One exact kernel holds every integration polyhedron of this
        # partition; none is returned, stored or encoded.
        K = B._resident()
        base_poly, nonsingular = K._owned_box(voxel, arena, _det=True)
        # Every non-empty clip of a box with volume has volume (a clip that only touches returns nothing), so
        # there the sum is not needed to know it is positive. A flat or singular box keeps the sum.
        proper = nonsingular and all(a < b for a, b in zip(voxel.lower_m, voxel.upper_m, strict=True))

        def positive(poly, leaf):
            if not poly:
                return False
            if not proper:
                return K._volume(poly, leaf) > 0
            with K._volume_lease(poly, leaf):
                return True
        parts = []
        angular_frames = {}   # this support's constraints, omega and duration are fixed from here
        # An inherited chart's fan literals are its constraints and the plate's owner rays, whatever the voxel.
        fan_cache = (_angular_cache if type(_angular_cache) is _AngularCache and kind == 'inherited'
                     and source_cones is None and _source_chart is not None else None)
        # Every fan of an inherited chart starts with the same carried literals: clip the box through them
        # once, and charge each later fan the same units its own clips through them would have cost.
        carried_ok, carried_live = fan_cache is not None and not subtract, ExitStack()
        carried_prefix, carried_poly, carried_units = None, (), 0
        arena.stack.enter_context(carried_live)
        for path, literals in initial:
            owner_ray_ids = fans[path[1]]
            entry = None
            if fan_cache is not None:
                memo_key = id(_source_chart), plate_id, owner_ray_ids
                entry = fan_cache.fans.get(memo_key)
                if entry is None or entry[0] is not _source_chart:
                    entry = [_source_chart, _consistent_literals(literals, identities), None]
                    if _optional_keep(fan_cache.owner, 256+64*len(literals), 'differential-angular-fan-memo'):
                        fan_cache.fans[memo_key] = entry
                literals = entry[1]
            else:
                literals = _consistent_literals(literals, identities)
            if literals is None:
                continue
            if any(literal in impossible for literal in literals):
                continue
            possible = None if entry is None else entry[2]
            if possible is None:
                possible = _angular_possible(literals, constraints, omega, duration, arena, _angular_cache,
                                             None, owner_ray_ids=owner_ray_ids, decoded_rays=rays,
                                             _record_rays=record['rays'], _frames=angular_frames,
                                             _poses=_pose_cache, past=past)
                if entry is not None:
                    entry[2] = possible
            if not possible:
                continue
            live = ExitStack()
            try:
                # Inside the protected region: a refused prefix clip reports this voxel like any other clip.
                poly = base_poly
                start, rest, replay = base_poly, literals, 0
                if carried_ok and carried_prefix is None:
                    count = next((k for k, (name, _) in enumerate(literals) if not name.startswith('carried:')),
                                 len(literals))
                    carried_ok = count >= 2
                    if carried_ok:
                        with B._ChildArena(arena) as clipped:
                            for literal in literals[:count]:
                                poly = K._clip(poly, K._plane(outer_planes[literal]), clipped)
                                if not poly:
                                    break
                            if poly:
                                carried_live.enter_context(clipped.stack.pop_all())
                            carried_prefix, carried_poly, carried_units = literals[:count], poly, clipped.work_units
                            replay = -carried_units   # this fan has just paid them
                if carried_prefix is not None and literals[:len(carried_prefix)] == carried_prefix:
                    replay += carried_units
                    if not carried_poly:
                        if replay:
                            arena.work(replay)
                        continue
                    start, rest = carried_poly, literals[len(carried_prefix):]
                with B._ChildArena(arena) as scratch:
                    poly = start   # first, so a refused replay reports this fan's polyhedron
                    if replay:
                        scratch.work(replay)
                    for literal in rest:
                        poly = K._clip(poly, K._plane(outer_planes[literal]), scratch)
                        if not poly:
                            break
                    if not positive(poly, scratch):
                        continue
                    live = scratch.stack.pop_all()
                local_parts = [(path, literals, poly)]
                poly = ()
                order = list(range(len(subtract)))
                for group_index in order:
                    group, after = subtract[group_index], []
                    with B._ChildArena(arena) as scratch:
                        for local_path, local_literals, local_poly in local_parts:
                            inside, prefix = local_poly, []
                            for index, name in enumerate(group):
                                outside = K._clip(inside, K._plane(outer_planes[name, -1]), scratch)
                                if positive(outside, scratch):
                                    after.append(((*local_path, 'outside', group_index, index),
                                                  (*local_literals, *prefix, (name, -1)), outside))
                                    if max_components is not None and len(parts)+len(after) > max_components:
                                        raise V.VolumeError('physical Boolean partition exceeds the declared component work limit; nothing culled')
                                # Inner/outer strip uncertainty remains intact.
                                inside = K._clip(inside, K._plane(outer_planes[name, 1]), scratch)
                                prefix.append((name, 1))
                                if not inside:
                                    break
                        # Some clips return their unchanged input. Re-account
                        # the actual surviving output set, not just newly
                        # allocated intersections, before releasing old input.
                        values = tuple(v for _, _, p in after for point in K._points(p) for v in point)
                        size = V._keep_bytes(values, sum(sum(map(len, p)) for _, _, p in after), bits=K._bits)
                        extra = K._retained_extra(p for _, _, p in after)
                        # One unit: a refused native surcharge releases the
                        # re-charge it accompanies before the error leaves.
                        with ExitStack() as pending:
                            pending.enter_context(budget.reserve(size, category='differential-partition-live'))
                            if extra:
                                pending.enter_context(budget.reserve(extra, category=V.NATIVE_RETAINED))
                            next_live = pending.pop_all()
                        del values
                    # Keep the current input while clipping. Only then release
                    # the preceding stage's discarded integration polyhedra.
                    local_parts = after
                    local_poly = inside = outside = ()
                    live.close(); live = next_live
                    if not local_parts:
                        break
                for local_path, local_literals, _ in local_parts:
                    arena.keep((), objects=len(local_path)+len(local_literals))
                    parts.append((local_path, local_literals, None))
                local_parts = after = ()
                _ = None
            except MemoryLimitError as exc:
                # No locals() snapshot: it would tie this frame, and the last
                # polyhedra with it, to the error until a cyclic collection.
                try:
                    reported = inside
                except NameError:
                    reported = poly
                points = K._points(reported)
                raise MemoryLimitError(str(exc)+'; differential partition '+str(dict(kind=kind,
                    plate=plate_id, voxel_id=voxel.cell_id, start_union_groups=len(start_groups),
                    work_units=arena.work_units, vertices=len(points),
                    coordinate_bits=sum(K._bits(v) for p in points for v in p),
                    live_reserved_bytes=budget.reserved_bytes))) from exc
            finally:
                live.close()
        carried_live.close()
        carried_poly = ()
        components = []
        for path, literals, _ in parts:
            if _owned_result and not _component_ids:
                # The assembly writes its own id over this one at once: a distinct text of the same storage.
                components.append(dict(logical_cell_id='%064x' % len(components),
                    partition_path=path, owner_ray_ids=list(fans[path[1]]), constraints=literals))
                continue
            identity = dict(kind=kind, plate_id=plate_id, source_key=source_key,
                voxel_id=voxel.cell_id, layer_id=layer.layer_id, partition_path=path)
            # New birth lineage intentionally includes its actual birth interval.
            if kind == 'birth':
                identity['birth_interval_id'] = identity_id
            components.append(dict(logical_cell_id=hashlib.sha256(canonical_json(identity)).hexdigest(),
                partition_path=path, owner_ray_ids=list(fans[path[1]]), constraints=literals))
        if not static:
            # Growth successor (a), new intervals only: store only the
            # constraints some component literal names (none other is read).
            _used = {name for part in components for name, _ in part['constraints']}
            constraints = {name: value for name, value in constraints.items() if name in _used}
            del _used
        result = dict(schema='atlas.differential-physical-support.v1', interval_id=None if static else identity_id,
            kind=kind, plate_id=plate_id, source_key=source_key, radial_layer=layer.record(), voxel=voxel.record(),
            exclusion_ids=[c.cell_id for c in exclusion_cells], exclusion_cells=[c.record() for c in exclusion_cells],
            material_angular_velocity_rad_s=_store_vec(omega), constraints=constraints, components=components,
            max_components=max_components, work_units=arena.work_units, start_time_s=record['start_time_s'],
            end_time_s=record['end_time_s'], duration_s=record['duration_s'],
            coverage='exact ordered Boolean partition; only zero all-time outer volumes pruned')
        if kind == 'birth':
            if _birth_other_count is None:
                _birth_other_count = sum(row['plate_id'] != plate_id for row in record['ownership_fans'])
            result['birth_start_union'] = dict(original_fans=_birth_other_count,
                convex_groups=[dict(ray_ids=ring, original_fan_indices=members) for ring, members in start_groups],
                method='complement equals disjoint OTHER owners of complete start sphere; exact convex unions with shared retained pose only')
        if static:
            result.update(current_geometry_id=identity_id, network_id=record['network_id'],
                physical_velocity='not supplied, not inferred')
        if _owned_result:
            from atlas_tectonics._private.integration.geometry.live_partition_patch import owned_support
            out = owned_support(result, budget)
        else:
            out = None
    if out is None:
        out = _issue(DifferentialSupport, result, budget)
    if computed_normals is not None and _cone_cache is not None and _identity_owner is not None:
        cone_normals = tuple(computed_normals)
        values = tuple(q for group in (cones, cone_normals) for ring in group for vec in ring for q in vec)
        objects = 3+len(cones)+len(cone_normals)+sum(map(len, cones))+sum(map(len, cone_normals))
        if _optional_keep(_identity_owner, V._keep_bytes(values, objects), 'differential-source-cone-cache'):
            _cone_cache[0] = (cones, cone_normals)
    return out


def _cached_constraint_pose(value, duration, arena, cache, *, _with_whole=False, _optional_key=None):
    if cache is None:
        result = _constraint_pose(value, Q(0), duration, 0, arena)
        return (*result, _v2_scaled(result[0])) if _with_whole else result
    if type(cache) is _PoseCache:
        entries, owner = cache.entries, cache.owner
    else:
        entries, owner = cache
    if _optional_key is not None:
        # The caller's canonical_json(value): a hit is reused; a miss is posed in the caller's arena as
        # without a cache, and kept only if the whole entry can be booked.
        entry = entries.get(_optional_key)
        if entry is not None:
            return entry[:3]
        result = _constraint_pose(value, Q(0), duration, 0, arena)
        if _optional_keep(owner, 128+2*len(_optional_key)+V._keep_bytes((*result[0], result[1], result[2]), 1),
                          'differential-shared-pose-key'):
            entries[_optional_key] = result
        return result
    key = canonical_json(value)
    entry = entries.get(key)
    if entry is None:
        result = _constraint_pose(value, Q(0), duration, 0, owner)
        owner.keep((*result[0], result[1], result[2]), objects=1)
        owner.stack.enter_context(owner.resource.reserve(128+2*len(key), category='differential-shared-pose-key'))
        entry = (*result, _v2_scaled(result[0]))
        entries[key] = entry
    elif len(entry) == 3:
        entry = (*entry, _v2_scaled(entry[0]))
        entries[key] = entry
    return entry if _with_whole else entry[:3]


def _constraint_key(record):
    """Exact signed-cut operands, preserving oriented rays and rotation chronology."""
    kind = record['kind']
    if kind == 'fixed-plane':
        return 0, _load_vec(record['normal']), W._decode(record['offset'])
    if kind == 'rotated-normal':
        return 1, _load_vec(record['normal']), _load_vec(record['angular_velocity_rad_s'])
    if kind == 'snapshot-rotated':
        return (2, W._decode(record['snapshot_offset_s']), _load_vec(record['angular_velocity_rad_s']),
                _constraint_key(record['constraint']))
    if kind == 'moving-ray-edge':
        return 3, tuple(_ray_key(ray) for ray in record['rays'])
    raise V.VolumeError('an edge constraint of unknown kind has no order')


def _birth_order_keys(current, regions):
    """The boundary and plate parts of the birth regions' order keys, each made once; None without births."""
    births = [row for row in regions if row.get('kind') == 'birth']
    if not births:
        return None
    wanted = {row['birth_boundary_id'] for row in births}
    chains = {row['boundary_id']: ['vertex:'+name for name in row['vertex_ids']]
              for row in current['boundary_paths'] if row['boundary_id'] in wanted}
    fans = {row['plate_id']: [] for row in births}
    for fan in current['ownership_fans']:
        if fan['plate_id'] in fans:
            fans[fan['plate_id']].append(fan['ray_ids'])
    names = {name for rows in (chains.values(), *fans.values()) for chain in rows for name in chain}
    rays = {name: _ray_key(current['rays'][name]) for name in names}
    return ({key: tuple(sorted(rays[name] for name in chain)) for key, chain in chains.items()},
            {plate: tuple(sorted(tuple(rays[name] for name in fan) for fan in rows)) for plate, rows in fans.items()})


def _layer_order_key(layer):
    return (layer['convention'], *(W._decode(layer[name]) for name in
            ('radius_m', 'top_depth_m', 'bottom_depth_m')))


def _support_order_key(row, constraints):
    """constraints: every name's _constraint_key, or numbers that compare as those keys do."""
    components = tuple(sorted(tuple(sorted((constraints[name], sign) for name, sign in part['constraints']))
                              for part in row['components']))
    return (_layer_order_key(row['radial_layer']), row['kind'],
            _load_vec(row['material_angular_velocity_rad_s']), W._decode(row['duration_s']), components)


def _region_order_key(region, network, grid, points=None, birth_keys=None):
    """A chart spans real voxels; source identities retrieve but never rank it."""
    layer = _layer_order_key(region['radial_layer'])
    chart = region.get('source_constraint_chart')
    if chart is not None:
        constraints = {name: _constraint_key(value) for name, value in chart['constraints'].items()}
        signed = tuple(sorted((constraints[name], sign) for name, sign in chart['literals']))
        lines, origin, basis = grid
        footprints = []
        for slot in region.get('parent_cells', {}):
            at = tuple(map(int, slot.split(',')))
            footprints.append((tuple(lines[j][at[j]] for j in range(3)),
                               tuple(lines[j][at[j]+1] for j in range(3)), origin, basis))
        return layer, 1, signed, tuple(sorted(footprints))
    if region.get('kind') == 'birth':
        paths, fans = birth_keys
        return layer, 2, paths[region['birth_boundary_id']], region['birth_side'], fans[region['plate_id']]
    face = network.face(region['source_face_id'])
    owner = (tuple(sorted(cast(dict, points)[name] for name in face.vertex_ids)),
             tuple(sorted(tuple(sorted(cast(dict, points)[name] for name in hole)) for hole in face.holes)))
    cone = tuple(sorted(_load_vec(point) for point in region['original_cone']))
    return layer, 0, owner, cone


def _owned_order_key(row, make_key, budget):
    from atlas_tectonics._private.codecs.mesh_tables import OwnedRow, _Allocation
    from atlas_tectonics.integration.coupling.regional_inventory import _width
    owner = _Allocation(budget, 512+4*_width(row))
    return OwnedRow(make_key(row), owner)


def _order_supports(pending, budget):
    """Sort one voxel's (owned row, saved region or None) pairs by _support_order_key, first row last.

    Its rows mostly repeat each other's constraints, so each distinct one is decoded once and the rows compare its rank
    among them. Two texts of one constraint only decode it twice: equal keys share a rank.
    Returns the lease of the work, which then funds the voxel's stream tokens.
    """
    from atlas_tectonics._private.codecs.mesh_tables import _Allocation
    from atlas_tectonics.integration.coupling.regional_inventory import _width
    # A saved row is a plain tree its own lease covers twice. A row computed here shares its rays, which every text repeats.
    owner = _Allocation(budget, sum(512+4*_width(row.value) if region is None else row._owner.size
                                    for row, region in pending))
    numbers, keys, rows = {}, [], []
    for item in pending:
        named = {}
        for name, value in item[0].value['constraints'].items():
            text = marshal.dumps(value, 2)
            if text not in numbers:
                numbers[text] = len(keys)
                keys.append(_constraint_key(value))
            named[name] = numbers[text]
        rows.append((item, named))
    ranks, last = [0]*len(keys), None
    for place, number in enumerate(sorted(range(len(keys)), key=keys.__getitem__)):
        if keys[number] != last:
            rank, last = place, keys[number]
        ranks[number] = rank
    numbers = keys = last = text = None
    ordered = sorted(((_support_order_key(item[0].value, {name: ranks[number] for name, number in named.items()}), item)
                      for item, named in rows), key=lambda pair: pair[0], reverse=True)
    pending[:] = [item for _, item in ordered]
    return owner


def _initial_partition_sources(funding, sphere, *, budget):
    """Prove exact initial owner coverage, not merely closed stock/area sums."""
    from atlas_tectonics.integration import support as U
    r = funding.descriptor()
    network = sphere.network
    material = U.required(sphere.material)
    patches = {p.patch_id: p for p in material.patches}
    face_plate = {face.face_id: None for face in network.faces}
    rows = {(row['patch_id'], row['sublayer']): row for row in r['exterior_remainder']}
    keys = tuple(tuple(k) for k in r['component_keys'])
    selected = {key[0] for key in keys}
    enough_nodes = len(material.patches) <= len(keys)
    del keys

    def items(head):
        while head is not None:
            item, head = head
            yield item

    # Each temporary chain node replaces one validated two-slot key tuple.
    # Preserve the original ordered scan for duplicate-ID inputs over that bound.
    if enough_nodes:
        for patch in reversed(material.patches):
            if patch.face_id in face_plate:
                face_plate[patch.face_id] = (patch, face_plate[patch.face_id])
    with U.geometry_workspace(budget):
        shapes = T._Shapes(network)
        for index, face in enumerate(network.faces):
            face_patches = (items(face_plate[face.face_id]) if enough_nodes else
                            (p for p in material.patches if p.face_id == face.face_id))
            held = tuple(cell for patch in face_patches for cell in patch.cells)
            face_plate[face.face_id] = face.plate_id
            full = U.cells_of_rings(shapes.rings(index))
            if U._uncovered(full, held, canonical=True) or U._uncovered(held, full, canonical=True):
                raise V.VolumeError('funded material footprints do not exactly cover the declared owner face')
        # Coverage consumed the face chains. Reuse the existing patch slots for raw component rows.
        for patch_id in patches:
            patches[patch_id] = None
        for key in reversed(r['component_keys']):
            patches[key[0]] = (key, patches[key[0]])
        spans, layers, sources = {}, {}, []
        for patch_id in sorted(selected):
            declared = sorted(items(patches[patch_id]), key=lambda k: k[1])
            patches[patch_id] = None
            physical = []
            for key in declared:
                g = rows[tuple(key)]['radial_layer']
                layer = V.RadialLayer(*(W._decode(g[name]) for name in
                    ('radius_m', 'top_depth_m', 'bottom_depth_m')), budget=budget)
                physical.append((key, layer))
            physical.sort(key=lambda item: item[1].top_depth_m)
            if any(a.bottom_depth_m != b.top_depth_m for (_, a), (_, b) in zip(physical, physical[1:])):
                raise V.VolumeError('funded source radial intervals have a gap or overlap')
            spans[patch_id] = (physical[0][1].top_depth_m, physical[-1][1].bottom_depth_m)
            layers[patch_id] = physical
        cuts = sorted({depth for physical in layers.values() for _, g in physical
                       for depth in (g.top_depth_m, g.bottom_depth_m)})
        for patch in material.patches:
            patches[patch.patch_id] = patch
        for patch_id, physical in sorted(layers.items()):
            patch = patches[patch_id]
            try:
                cones = (V.convex_cone_union(patch.cells, budget=budget),)
            except V.VolumeError:
                cones = patch.cells
            for key, layer in physical:
                for band, (a, b) in enumerate(zip(cuts, cuts[1:])):
                    if layer.top_depth_m <= a < b <= layer.bottom_depth_m:
                        g = V.RadialLayer(layer.radius_m, a, b, budget=budget)
                        for chart, cone in enumerate(cones):
                            row = dict(source_key=list(key), plate_id=face_plate[patch.face_id], source_face_id=patch.face_id,
                                radial_band=band, chart=chart, radial_layer=g.record(),
                                original_cone=[_store_vec(tuple(Q(q) for q in point)) for point in cone])
                            row['source_chart_id'] = W._hash(row)
                            sources.append(row)
    return r, sources


def prepare_differential_partition(funding, sphere, geometry, collar, *,
                                   grid_lines, max_components, budget, compact_scope=None,
                                   endpoint_checkpoints=None):
    """Issue the complete INITIAL static partition and native contact mapping.

    Coverage follows exact source-face set difference, common radial interval,
    conforming owner fans and exact Cartesian adjacency. A face area sum is not
    used as a substitute for disjoint coverage. All-time continuation/births
    require the corresponding carried partition issuer, not this fresh route.
    """
    original, regions = _initial_partition_sources(funding, sphere, budget=budget)
    return _assemble_partition(funding, sphere, geometry, collar, original, regions,
        grid_lines=grid_lines, max_components=max_components, budget=budget, compact_scope=compact_scope,
        endpoint_checkpoints=endpoint_checkpoints)


def _cell_axis_spans(cell, lines, shape, ordered):
    def runs(axis):
        line = lines[axis]
        lo, hi = cell.lower_m[axis], cell.upper_m[axis]
        if ordered:
            start, stop = bisect_left(line, lo), bisect_right(line, hi)-1
            if start < stop:
                yield range(start, stop)
            return
        # Irregular grids can have several separated runs on one axis.
        start = None
        for i in range(shape[axis]):
            if lo <= line[i] and line[i+1] <= hi:
                if start is None:
                    start = i
            elif start is not None:
                yield range(start, i)
                start = None
        if start is not None:
            yield range(start, shape[axis])

    return product(*(runs(k) for k in range(3)))


def _native_neighbours(bricks, shape, arena):
    """Candidate face neighbours only. The ordered walk owns overlap errors."""
    needed = set()
    for _, brick in bricks:
        for axis, span in enumerate(brick):
            for i in (span.start-1, span.stop):
                if 0 <= i < shape[axis]:
                    face = list(brick)
                    face[axis] = (i,)
                    for at in product(*face):
                        if at not in needed:
                            arena._retain(320, 'partition-neighbours')
                            needed.add(at)
    return needed


def _grid_translation(origin, basis):
    return tuple(sum(basis[k][j]*origin[k] for k in range(3)) for j in range(3))


def _positive_axis_span(line, coefficient, remainder):
    """Intervals whose largest signed endpoint plus the remainder is positive."""
    count = len(line) - 1
    if not coefficient:
        return (0, count) if remainder > 0 else (0, 0)
    threshold = -remainder / coefficient
    if coefficient > 0:
        return bisect_right(line, threshold, 1) - 1, count
    return 0, bisect_left(line, threshold, 0, count)


def _mask_indices(mask):
    """Preserve the original region and fan order."""
    while mask:
        bit = mask & -mask
        yield bit.bit_length()-1
        mask ^= bit


class _AxisPruner:
    """Conservative halfspace spans in the unshifted local grid frame."""

    def __init__(self, grid, arena):
        self.grid = grid
        self.arena = arena
        self.columns = tuple(zip(*grid.basis, strict=True))
        self.weights = tuple(sum(map(abs, column)) for column in self.columns)
        self.extents = tuple(max(abs(line[0]), abs(line[-1])) for line in grid.lines)
        self.origin_bound = sum(map(abs, grid.origin))
        self.planes = {}
        self.slice_index = self.row = None
        self.slice_bounds = {}
        self.row_spans = {}
        self.fan_masks = {}

    def _plane(self, sign, normal, error, offset):
        key = sign, tuple(normal), error, offset
        if key not in self.planes:
            self.arena.work(80)
            base = sign*(O._dot(normal, self.grid.origin)-offset)+error*self.origin_bound
            axes = []
            for column, weight, extent, line in zip(self.columns, self.weights, self.extents,
                                                    self.grid.lines, strict=True):
                coefficient = sign*O._dot(normal, column)
                slope = error*weight
                pad = slope*extent
                upper = max(coefficient*line[0], coefficient*line[-1])+pad
                axes.append((coefficient, slope, pad, upper))
            self.planes[key] = base+sum(axis[3] for axis in axes), axes
        return key

    def _advance(self, key, axis, index, upper):
        if upper is None:
            return None
        self.arena.work(16)
        line = self.grid.lines[axis]
        coefficient, slope, pad, maximum = self.planes[key][1][axis]
        remainder = upper-maximum
        # Only the signed endpoint term is monotone. Tighten the absolute
        # error contribution once the interval has actually been fixed.
        lo, hi = _positive_axis_span(line, coefficient, remainder+pad)
        if not lo <= index < hi:
            return None
        left, right = line[index], line[index+1]
        return remainder+coefficient*(right if coefficient > 0 else left)+slope*max(abs(left), abs(right))

    def _span(self, key):
        if key not in self.row_spans:
            i, j = self.row
            total, axes = self.planes[key]
            if key not in self.slice_bounds:
                self.slice_bounds[key] = self._advance(key, 0, i, total)
            bound = self._advance(key, 1, j, self.slice_bounds[key])
            if bound is None:
                span = (0, 0)
            else:
                self.arena.work(16)
                coefficient, _, pad, maximum = axes[2]
                span = _positive_axis_span(self.grid.lines[2], coefficient, bound-maximum+pad)
            self.row_spans[key] = span
        return self.row_spans[key]

    def _masks(self, groups):
        count = self.grid.shape[2]
        masks = [0]*count
        for ordinal, keys in enumerate(groups):
            lo, hi = 0, count
            for key in keys:
                start, stop = self._span(key)
                lo, hi = max(lo, start), min(hi, stop)
                if lo >= hi:
                    break
            bit = 1 << ordinal
            for k in range(lo, hi):
                masks[k] |= bit
        return masks

    def regions_at(self, at):
        i, j, k = at
        if self.row != (i, j):
            if self.slice_index != i:
                self.slice_index = i
                self.slice_bounds.clear()
            self.row = i, j
            self.row_spans.clear()
            self.fan_masks.clear()
            self.region_masks = self._masks(self.regions)
            if len(self.bands) > 1:
                (x, xmax), (y, ymax), _ = self.grid.axes
                radial = [0]*self.grid.shape[2]
                for (bottom, top), bits in self.bands.items():
                    for span in self.grid.shell_spans(bottom-(xmax[i]+ymax[j]), top-(x[i]+y[j])):
                        for index in span:
                            radial[index] |= bits
                for index, bits in enumerate(radial):
                    self.region_masks[index] &= bits
        return self.region_masks[k]

    def fans_at(self, plate, k):
        if plate not in self.fan_masks:
            self.fan_masks[plate] = self._masks(self.fans[plate])
        return _mask_indices(self.fan_masks[plate][k])

    @classmethod
    def prepare(cls, grid, arena, regions, static, carried, owners):
        if not grid.ordered or any(None in item[3] for item in regions):
            return None

        def required(item):
            region, _, _, _, normals, _ = item
            if static and normals is not None:
                for normal in normals:
                    yield 1, normal, 0, 0
            yield from carried.get(region['source_chart_id'], ())

        def planes():
            for item in regions:
                yield from required(item)
            for groups in owners.values():
                for group in groups:
                    for normal, error, offset, _ in group:
                        yield 1, normal, error, offset

        # Price before materialising. Count duplicate planes at full width,
        # including the simultaneous slice/row bounds and replacement masks.
        width = sum(map(V._bits, grid.origin))+sum(V._bits(q) for row in grid.basis for q in row)
        width += sum(max(map(V._bits, line)) for line in grid.lines)
        row = grid.shape[2]
        size = 16384+32*width+(3*row+len(regions)+1)*(128+len(regions)//4)
        for groups in owners.values():
            size += 512+128*len(groups)+row*(96+len(groups)//4)
        for sign, normal, error, offset in planes():
            if type(sign) is not int or error < 0:
                return None
            size += 4096+32*(width+sum(map(V._bits, normal))+V._bits(error)+V._bits(offset)+V._bits(sign))
        if not _optional_keep(arena, size, 'partition-line-masks'):
            return None
        result = cls(grid, arena)
        result.regions = [tuple(result._plane(*plane) for plane in required(item)) for item in regions]
        result.bands = {}
        for ordinal, item in enumerate(regions):
            band = tuple(item[3])
            result.bands[band] = result.bands.get(band, 0) | (1 << ordinal)
        result.fans = {plate: [tuple(result._plane(1, normal, error, offset)
                                     for normal, error, offset, _ in group) for group in groups]
                       for plate, groups in owners.items()}
        return result


class _RadialGrid:
    """Separate CartesianCell._radial_bounds on a common orthonormal frame."""
    def __init__(self, lines, origin, basis, arena, translation=None):
        self.lines, self.origin, self.basis = lines, origin, basis
        self.budget = arena.resource
        self.shape = tuple(len(line)-1 for line in lines)
        self.ordered = all(x <= y for line in lines for x, y in pairwise(line))
        if not self.ordered:
            return
        # Shifted coordinates and squares, two references per interval, row scratch.
        width = sum(map(V._bits, origin)) + sum(V._bits(q) for row in basis for q in row)
        size = sum(512+4*(width+V._bits(q)) for line in lines for q in line)
        arena.stack.enter_context(_workspace(self.budget, 16384+size, 'partition-radial-axes'))
        if translation is None:
            translation = _grid_translation(origin, basis)
        self.axes = []
        for line, offset in zip(lines, translation, strict=True):
            shifted = [x+offset for x in line]
            squares = [x*x for x in shifted]
            low = [Q(0) if shifted[i] <= 0 <= shifted[i+1] else min(a, b)
                   for i, (a, b) in enumerate(pairwise(squares))]
            high = list(map(max, squares, squares[1:]))
            self.axes.append((low, high))
        # Reverse the negative half for bisect. The one sign-crossing interval
        # can span an entire shell even when neither endpoint lies inside it.
        p = bisect_left(shifted, 0)
        split = max(0, p-1)
        self.segments = [(low[:split][::-1], high[:split][::-1], split, True),
                         (low[split:p], high[split:p], split, False),
                         (low[p:], high[p:], p, False)]
        self.max_z = max(high)
        self.max_yz = max(self.axes[1][1])+self.max_z

    def box(self, at):
        return V.CartesianCell(tuple(line[i] for line, i in zip(self.lines, at, strict=True)),
                               tuple(line[i+1] for line, i in zip(self.lines, at, strict=True)),
                               self.origin, self.basis, budget=self.budget)

    def bounds(self, at):
        (x, xmax), (y, ymax), (z, zmax) = self.axes
        i, j, k = at
        return x[i]+y[j]+z[k], xmax[i]+ymax[j]+zmax[k]

    def shell_spans(self, lower, upper):
        for mins, maxes, start, reverse in self.segments:
            a, b = bisect_right(maxes, lower), bisect_left(mins, upper)
            if a < b:
                yield range(start-b, start-a) if reverse else range(start+a, start+b)

    def rows(self, bands, bricks=()):
        """Ascending (i,j) rows. Shell ranges can overlap across distinct bands."""
        (x, xmax), (y, ymax), _ = self.axes
        for i in range(self.shape[0]):
            active = [(owner, r) for owner, r in bricks if i in r[0]]
            far = xmax[i]+self.max_yz
            possible = [(lo, hi) for lo, hi in bands if x[i] < hi and far > lo]
            if not active and not possible:
                continue
            for j in range(self.shape[1]):
                fixed = [(owner, r[2]) for owner, r in active if j in r[1]]
                low, high = x[i]+y[j], xmax[i]+ymax[j]
                spans = []
                far = high+self.max_z
                for lo, hi in possible:
                    if low >= hi or far <= lo:
                        continue
                    spans.extend(self.shell_spans(lo-high, hi-low))
                if fixed or spans:
                    yield i, j, spans, fixed, low, high


def _row_visits(spans, fixed, needed):
    """Sweep half-open ranges. Count overlapping shells, visit each index once."""
    events = []
    for owner, span in chain(fixed, ((None, span) for span in spans)):
        events.append((span.start, owner, 1))
        events.append((span.stop, owner, -1))
    active = set()
    shells = excluded = left = 0
    for right, owner, delta in sorted(events, key=lambda event: event[0]):
        if left < right:
            if active:
                if len(active) > 1:
                    raise V.VolumeError('native full cells overlap in partition')
                ordinal = next(iter(active))
                for k in range(left, right):
                    yield k, ordinal
            elif excluded:
                for n in range(bisect_left(needed, left), bisect_left(needed, right)):
                    yield needed[n], -1
            elif shells:
                for k in range(left, right):
                    yield k, None
        if owner is None:
            shells += delta
        elif owner < 0:
            excluded += delta
        elif delta > 0:
            active.add(owner)
        else:
            active.remove(owner)
        left = right


def _partition_walk(grid, native, excluded, regions, arena, *, lazy_boxes=False):
    """Return the contact neighbourhood and a lazy stream in original product order."""
    shape = grid.shape
    def bricks(cells):
        for ordinal, cell in enumerate(cells):
            for brick in _cell_axis_spans(cell, grid.lines, shape, grid.ordered):
                yield ordinal, brick

    def irregular():
        for at in product(*(range(n) for n in shape)):
            box = grid.box(at)

            def contains(c, box=box):
                return all(c.lower_m[k] <= box.lower_m[k] and box.upper_m[k] <= c.upper_m[k] for k in range(3))

            matches = [j for j, c in enumerate(native) if contains(c)]
            if matches:
                if len(matches) != 1:
                    raise V.VolumeError('native full cells overlap in partition')
                yield at, matches[0], None, None
            elif any(map(contains, excluded)):
                if at in needed:
                    yield at, -1, box, None
            else:
                yield at, None, box, box._radial_bounds()

    if not grid.ordered:
        with arena.resource.reserve(4096+256*sum(shape), category='partition-axis-runs'):
            needed = _native_neighbours(bricks(native), shape, arena)
        return needed, irregular()

    size = 8192+256*sum(shape)+2048*(len(native)+len(excluded)+len(regions))
    scratch = arena.stack.enter_context(_workspace(arena.resource, size, 'partition-axis-runs'))
    fixed = list(bricks(native))
    needed = _native_neighbours(fixed, shape, arena)
    by_row = {}
    if excluded:
        fixed.extend((-1, r) for _, r in bricks(excluded))
        scratch.enter_context(arena.resource.reserve(512*len(needed), category='partition-contact-rows'))
        for i, j, k in needed:
            by_row.setdefault((i, j), []).append(k)
        for row in by_row.values():
            row.sort()

    bands = []
    seen = set()
    for _, layer, _, squares, _, _ in regions:
        if id(squares) in seen:
            continue
        seen.add(id(squares))
        _layer_square(layer, 1, arena, squares, category='differential-layer-squares')
        _layer_square(layer, 0, arena, squares, category='differential-layer-squares')
        if None in squares:
            # Never extend the lifetime of an unbooked exact boundary.
            return needed, irregular()
        bands.append((squares[0], squares[1]))
    merged = []
    for lo, hi in sorted(bands):
        if merged and lo < merged[-1][1]:
            merged[-1] = merged[-1][0], max(hi, merged[-1][1])
        else:
            merged.append((lo, hi))

    def ordered():
        z, z_max = grid.axes[2]
        for i, j, spans, occupied, low, high in grid.rows(merged, fixed):
            for k, owner in _row_visits(spans, occupied, by_row.get((i, j), ())):
                at = i, j, k
                need_box = not lazy_boxes if owner is None else owner < 0
                box = grid.box(at) if need_box else None
                yield at, owner, box, (low+z[k], high+z_max[k]) if owner is None else None
    return needed, ordered()


class _Voxel:
    """One grid box while rows still need it. held: the box, its corners, their sizes and whole-number points."""
    __slots__ = ('grid', 'at', 'fans', 'held')

    def __init__(self, grid, at):
        self.grid, self.at, self.fans, self.held = grid, at, {}, None

    def shape(self, box=None):
        if self.held is None:
            box = self.grid.box(self.at) if box is None else box
            vertices = box._vertices()
            self.held = box, vertices, sum(max(abs(p[j]) for p in vertices) for j in range(3)), _v2_points(vertices)
        return self.held


class _SupportRows:
    """What one assembly's partition supports share, and the one call that computes a row from it.

    The assembly builds it on its own arena. A partition worker builds the same thing from the shipped
    regions (partition_parallel.py), so both run this one call.
    """
    def __init__(self, geometry, current, regions, max_components, arena, budget, *, _classify_births=True):
        self.geometry, self.current, self.max_components, self.arena = geometry, current, max_components, arena
        self.static = type(geometry) is CurrentGeometry
        # Prepared layers, cone vectors, whole normals and one pending list.
        # Releasing these and the shell freed <210 KiB for 36 initial charts
        # (288 KiB plus cone edges here). At assembly, excluding the old grid
        # charge, live leases grew by 2.20 and 16.14 MB vs 0.77 and 13.86 MB
        # private on 120 -> 1000 -> 10648 boxes. These are fixture margins only.
        arena._retain(8192*len(regions), 'partition-prepared-regions')
        prepared = self.prepared = []
        layer_squares = {}
        for region in regions:
            if 'original_cone' in region:
                arena._retain(2048*len(region['original_cone']), 'partition-cone-edges')
            g = region['radial_layer']
            layer = V.RadialLayer(*(W._decode(g[k]) for k in ('radius_m', 'top_depth_m', 'bottom_depth_m')), budget=arena.resource)
            cone = None if 'original_cone' not in region else tuple(_load_vec(p) for p in region['original_cone'])
            squares = layer_squares.setdefault(layer._geometry(), [None, None])
            cone_cache = None if cone is None else [None]
            prepared.append((region, layer, cone, squares, None if cone is None else V._cone_normals(cone), cone_cache))
        # Fan incidence, decoded rays and history maps survive individual queries.
        # _cached_constraint_pose already owns the exact poses.
        edges = sum(len(row['ray_ids']) for row in current['ownership_fans'])
        histories = sum(len(ray.get('prior_rotations', ())) for ray in current['rays'].values())
        arena._retain(4096*len(current['rays'])+1024*edges+2048*histories, 'partition-ray-tables')
        arena.stack.callback(_reset_history)  # retire the last query's borrowed ray histories
        start_fans, ray_pair = self.start_fans, self.ray_pair = {}, []
        # Births exist only in a moving partition, so both users below are covered.
        self.birth_fans, self.birth_other_count = {}, {}
        arena.stack.callback(self.birth_other_count.clear)
        birth_ridges_by_plate = birth_ordinals = multi_plates = multi_ordinals = None
        try:
            if _classify_births and not self.static:
                birth_ridges_by_plate, birth_ordinals = {}, []
                for ordinal, region in enumerate(regions):
                    if region.get('kind') == 'birth':
                        plate, rid = region['plate_id'], region['birth_boundary_id']
                        if plate not in birth_ridges_by_plate:
                            birth_ridges_by_plate[plate] = set()
                        birth_ridges_by_plate[plate].add(rid)
                        birth_ordinals.append((ordinal, plate, rid))
                births = sorted(birth_ridges_by_plate)
                multi_plates = [p for p in births if len(birth_ridges_by_plate[p]) >= 2]
                if not multi_plates:
                    birth_ridges_by_plate.clear()
                    birth_ordinals.clear()
                    birth_ridges_by_plate = birth_ordinals = None
            else:
                births = sorted({r['plate_id'] for r in regions if r.get('kind') == 'birth'})
            owned_fans = None
            start_rays = None
            if births:      # decodes the assembly's rays once; no plate is asked for
                owned_fans = [(row['plate_id'], tuple(row['ray_ids'])) for row in current['ownership_fans']]
                start_rays = _unpack(geometry, None, budget, _record=current, _rays=ray_pair, _plate=(None, None))[2]
                for plate in births:
                    arena._retain(256*edges, 'partition-start-fans')
                    other_fans = tuple(fan for owner, fan in owned_fans if owner != plate)
                    self.birth_other_count[plate] = len(other_fans)
                    start_fans[plate] = _merged_start_fans(current, other_fans, start_rays, budget)
                    del other_fans
            pose_cache = self.pose_cache = _PoseCache(arena)
            self.angular_cache, self.plane_identities = _AngularCache(arena), {}
            owner_fans = self.owner_fans = {}
            current_duration = W._decode(current['duration_s'])
            # What each support would decode and look up again.
            plate_parts, fan_poses, chart_poses = self.plate_parts, self.fan_poses, self.chart_poses = {}, {}, {}
            if not self.static:
                plates = sorted({r['plate_id'] for r in regions})
                fans_by_plate = {plate: [] for plate in plates}
                if owned_fans is not None:
                    for owner, fan in owned_fans:
                        bucket = fans_by_plate.get(owner)
                        if bucket is not None:
                            bucket.append(fan)
                else:
                    for fan_row in current['ownership_fans']:
                        bucket = fans_by_plate.get(fan_row['plate_id'])
                        if bucket is not None:
                            bucket.append(tuple(fan_row['ray_ids']))
                for plate in plates:
                    posed_fans = tuple(tuple(_cached_constraint_pose(dict(kind='moving-ray-edge',
                        rays=[current['rays'][a], current['rays'][b]]), current_duration, arena, pose_cache, _with_whole=True)
                        for a, b in zip(fan, fan[1:]+fan[:1])) for fan in fans_by_plate[plate])
                    for fan, group in zip(fans_by_plate[plate], posed_fans, strict=True):
                        fan_poses.update(zip(zip(fan, fan[1:]+fan[:1], strict=True), group, strict=True))
                    # A plate the record does not move is left to _unpack, which refuses it as before.
                    if type(geometry) is DifferentialInterval and plate in current['plate_angular_velocity_rad_s']:
                        omega, fans = _load_vec(current['plate_angular_velocity_rad_s'][plate]), tuple(fans_by_plate[plate])
                        decoded = start_rays if start_rays is not None else {name: _ray_key(current['rays'][name]) for fan in fans for name in fan}
                        plate_parts[plate] = omega, fans, _earlier_turn(decoded, fans, omega)
                    owner_fans[plate] = posed_fans
            if multi_plates:
                multi_ordinals = [(o, p, rid) for o, p, rid in birth_ordinals if len(birth_ridges_by_plate[p]) >= 2]
                with ExitStack() as admitted:
                    admitted.enter_context(budget.reserve(
                        4096 + 256 * len(current['boundary_paths']) + 128 * len(multi_ordinals),
                        category='differential-ridge-path-index'))
                    path_index, owner_by_plate = {}, {}
                    try:
                        for path in current['boundary_paths']:
                            path_index[path['boundary_id']] = path
                        for plate in multi_plates:
                            omega, fans, _ = plate_parts[plate]
                            arena._retain(256 + 64 * len(fans), 'partition-birth-fans')
                            owner_by_plate[plate] = _ridge_fan_indices(
                                current, plate, fans, start_rays, omega, birth_ridges_by_plate[plate],
                                arena, budget, path_index=path_index)
                        arena._retain(256 * len(multi_ordinals), 'partition-birth-fans')
                        arena.stack.callback(self.birth_fans.clear)
                        for ordinal, plate, rid in multi_ordinals:
                            self.birth_fans[ordinal] = owner_by_plate[plate], rid
                    except BaseException as failure:
                        _failure_owner = _preserve_workspace(failure, admitted)
                        raise
                    finally:
                        path_index.clear()
                        owner_by_plate.clear()
                        omega = fans = plate = rid = None
        finally:
            for discovered in (birth_ridges_by_plate, birth_ordinals, multi_plates, multi_ordinals):
                if discovered is not None:
                    discovered.clear()
            discovered = birth_ridges_by_plate = birth_ordinals = multi_plates = multi_ordinals = None
        carried_planes, carried_whole = self.carried_planes, self.carried_whole = {}, {}
        for region in regions:
            chart = region.get('source_constraint_chart')
            if chart is not None:
                arena._retain(768*len(chart['literals']), 'partition-chart-poses')
                posed_carried = tuple((sign, *_cached_constraint_pose(
                    chart['constraints'][name], current_duration, arena, pose_cache, _with_whole=True))
                    for name, sign in chart['literals'])
                chart_poses[id(chart)] = {name: item[1:] for (name, _), item in
                                          zip(chart['literals'], posed_carried, strict=True)}
                carried_planes[region['source_chart_id']] = tuple(item[:4] for item in posed_carried)
                carried_whole[region['source_chart_id']] = tuple(item[4] for item in posed_carried)

    def compute(self, ordinal, shape, fans, budget):
        region, layer, cone, _, _, cone_cache = self.prepared[ordinal]
        box, vertices, absolute, points = shape
        plate, chart = region['plate_id'], region.get('source_constraint_chart')
        return partition_physical_support(self.geometry, plate, layer, box,
            source_key=region['source_key'], source_cones=None if cone is None else (cone,),
            kind=region.get('kind', 'inherited'), max_components=self.max_components, budget=budget,
            _source_chart=chart, _start_fans=self.start_fans.get(plate), _owner_fan_indices=fans,
            _birth_other_count=self.birth_other_count.get(plate),
            _pose_cache=self.pose_cache, _angular_cache=self.angular_cache,
            _plane_identities=self.plane_identities, _identity_owner=self.arena,
            _interval_record=self.current, _rays=self.ray_pair,
            _owner_face_ids=(region['source_face_id'],) if self.static else None,
            _owned_result=True, _points=points, _vertices=(vertices, absolute),
            _plate=self.plate_parts.get(plate), _fan_poses=self.fan_poses,
            _chart_poses=self.chart_poses.get(id(chart)), _component_ids=False, _cone_cache=cone_cache)


@inclusive_timing('_assemble_partition')
def _assemble_partition(funding, sphere, geometry, collar, original, regions, *,
                        grid_lines, max_components, budget, parent_partition=None,
                        compact_scope=None, _final_fields=None, _carried_prefixes=None,
                        endpoint_checkpoints=None, _parallel=None):
    from atlas_tectonics._private.integration.geometry.live_partition_patch import resolve_scope, finish, owned_support
    compact_scope = resolve_scope(budget, compact_scope, parent_partition)
    # Drop the grid frame (including last-loop references and caches) before
    # encoding or sealing. The body stays paid until the next owner has it.
    with ExitStack() as cleanup, B._Arena(budget) as body:
        result, supports, stream_counts = _partition_body(
            funding, sphere, geometry, collar, original, regions, grid_lines, max_components,
            budget, parent_partition, compact_scope, _carried_prefixes, endpoint_checkpoints, body, cleanup, _parallel)
        if _final_fields is not None:
            result.update(_final_fields)
        if compact_scope is None:
            with budget.reserve(_restore_scratch(result), category='differential-partition-restore-codec'):
                issued = _issue(DifferentialPartition, result, budget, _supports=supports)
            object.__setattr__(issued, '_stream_query_counts', stream_counts)
            return issued
        holder = [owned_support(result, budget)]
        del result
        cleanup.pop_all()  # finish now owns the builder, including on refusal
    issued = finish(holder, supports, funding, collar, geometry, source=original['source'])
    object.__setattr__(issued, '_stream_query_counts', stream_counts)
    return issued


def _partition_body(funding, sphere, geometry, collar, original, regions, grid_lines, max_components,
                    budget, parent_partition, compact_scope, _carried_prefixes, endpoint_checkpoints, body, cleanup,
                    _parallel=None):
    # _parallel: (policy, context, cancel) lets workers compute missing rows of a moving partition; None is serial.
    from atlas_tectonics._private.integration.geometry.live_partition_patch import SupportBatch
    from atlas_tectonics.integration.coupling.routing_views import _decode_workspace
    with B._Arena(budget) as arena:
        with budget.reserve(_decode_workspace(geometry._json), category='partition-decode'):
            decoded = geometry.decoded_capacity
            body._retain(decoded, 'partition-geometry')
            current = geometry.record()
        static = type(geometry) is CurrentGeometry
        if type(grid_lines) is not tuple or len(grid_lines) != 3 or any(type(a) is not tuple or len(a) < 2 for a in grid_lines):
            raise V.VolumeError('three explicit Cartesian line tuples required')
        # One live box even on an empty clip. Axis tuples and product pools scale
        # with line count, not volume. Support and neighbour records pay separately.
        arena._retain(262144, 'differential-partition-candidates')
        body._retain(1024*sum(map(len, grid_lines)), 'partition-grid-lines')
        lines = tuple(tuple(map(W._q, axis)) for axis in grid_lines)
        native = collar.cell_geometries()
        # cell_geometries pays for construction only. Keep the returned boxes
        # and the decoded exclusions until their records have been emitted.
        fixed = len(native)+len(original.get('excluded_static_cells', ()))
        arena._retain(4096*fixed, 'partition-fixed-boxes')
        base = native[0]
        origin, basis = base.origin_m, base.basis
        excluded = tuple(V.CartesianCell.from_record(row, budget=budget)
                         for row in original.get('excluded_static_cells', ()))
        for axis in range(3):
            values = {q for c in (*native, *excluded) for q in (c.lower_m[axis], c.upper_m[axis])}
            if not values.issubset(lines[axis]):
                raise V.VolumeError('partition grid omits an actual native or finite-compartment face')
        if any(c.origin_m != origin or c.basis != basis for c in excluded):
            raise V.VolumeError('fixed exclusions require the same exact partition chart')
        grid_id = W._hash(dict(lines=[list(map(_qtext, axis)) for axis in lines],
            origin=_store_vec(origin), basis=[_store_vec(row) for row in basis]))
        shape = tuple(len(axis)-1 for axis in lines)
        # The decoded graph allowance also bounds regional_inventory._width.
        with budget.reserve(65536+4*decoded+1024*len(sphere.network.vertex_ids),
                            category='differential-region-order'):
            points = ({name: tuple(map(float, point)) for name, point in
                       zip(sphere.network.vertex_ids, sphere.network.vertex_direction, strict=False)}
                      if any('source_constraint_chart' not in row and row.get('kind') != 'birth' for row in regions)
                      else None)
            birth_keys = _birth_order_keys(current, regions)
            def order_key(row, points=points, birth_keys=birth_keys):
                return _region_order_key(row, sphere.network, (lines, origin, basis), points, birth_keys)
            if _carried_prefixes is not None:
                # The pruning pass already ordered the complete carried keys on
                # this grid. Only layer/type can place a birth ahead of a carried
                # chart; within each class the existing physical order is retained.
                births = [(_owned_order_key(row, order_key, budget), row)
                          for row in regions if row.get('kind') == 'birth']
                if births:
                    births.sort(key=lambda item: item[0].value)
                    births.reverse()
                    prefixes = iter(_carried_prefixes)
                    merged = []
                    for row in regions:
                        if row.get('kind') == 'birth':
                            continue
                        if births:
                            prefix = next(prefixes).value
                            while births and births[-1][0].value[:2] < prefix:
                                _key_owner, birth = births.pop()
                                merged.append(birth)
                                _key_owner = None
                            prefix = None
                        merged.append(row)
                    while births:
                        _key_owner, birth = births.pop()
                        merged.append(birth)
                        _key_owner = None
                    regions = merged
                    del prefixes, merged
                _carried_prefixes.clear()
                del births
            else:
                ordered_regions = [(_owned_order_key(region, order_key, budget), region) for region in regions]
                ordered_regions.sort(key=lambda item: item[0].value)
                regions = [region for _, region in ordered_regions]
                del ordered_regions
            del order_key, points, birth_keys
        kernel = _SupportRows(geometry, current, regions, max_components, arena, budget)
        prepared_regions = kernel.prepared
        native_voxels, excluded_cell_ids, contact_voxels = {}, {}, {}
        support_ids, identities = [], []
        component_count = 0
        supports = [] if compact_scope is None else SupportBatch(compact_scope)
        if compact_scope is not None:
            cleanup.callback(supports.close)
        plane_identities, restored_identities = kernel.plane_identities, {}
        # V-2: every normal written once as whole numbers for the whole grid.
        region_whole = [None if normals is None else tuple(map(_v2_scaled, normals))
                        for *_, normals, _ in prepared_regions]
        if endpoint_checkpoints is None:
            psup_log = None
        else:
            from atlas_tectonics.integration.endpoint_checkpoints import HOLD_ENTRIES
            # #115: rows are published in groups (flushed below, after the voxel loop), not one synced write each
            psup_log = endpoint_checkpoints.family_log('psup', PSUP_SAVE_SCHEMA, PSUP_SAVE_CONTRACT,
                                                       max_payload=MAX_PSUP_PAYLOAD, hold_entries=HOLD_ENTRIES)
        psup_geom_id = (geometry.geometry_id if static else geometry.interval_id) if psup_log is not None else None
        region_hashes = ([_record_hash(item[0]) for item in prepared_regions]
                         if psup_log is not None else (None,) * len(prepared_regions))
        stream_counter = _counting.PairQueryCounter(contiguous=True)
        grid = _RadialGrid(lines, origin, basis, arena)
        needed, walk = _partition_walk(grid, native, excluded, prepared_regions, arena, lazy_boxes=True)
        pruner = _AxisPruner.prepare(grid, arena, prepared_regions, static, kernel.carried_planes, kernel.owner_fans)

        def voxel_rows():
            """Every row the walk may need, chosen but not computed, in serial order."""
            for at, owner, box, radial in walk:
                if owner is not None:
                    yield ('excluded', at, box.cell_id) if owner < 0 else ('native', at, owner)
                    continue
                if pruner is None:
                    candidates = range(len(prepared_regions))
                else:
                    mask = pruner.regions_at(at)
                    if not mask:
                        continue
                    candidates = _mask_indices(mask)
                voxel = _Voxel(grid, at)
                radial_min, radial_max = radial
                _, vertices, absolute, points = voxel.shape(box)
                chosen = False
                for ordinal in candidates:
                    region, layer, cone, squares, normals, _ = prepared_regions[ordinal]
                    bottom2, top2 = squares
                    if top2 is None:
                        top2 = _layer_square(layer, 1, arena, squares, category='differential-layer-squares')
                    if radial_min >= top2:
                        continue
                    if bottom2 is None:
                        bottom2 = _layer_square(layer, 0, arena, squares, category='differential-layer-squares')
                    if radial_max <= bottom2:
                        continue
                    # Convex linear predicates: an entire box outside one source
                    # halfspace has exactly zero source volume. No angular sliver
                    # or near-zero margin is removed by this broad phase.
                    if static and normals is not None and any(_v2_max(normal, whole, vertices, points) <= 0
                            for normal, whole in zip(normals, region_whole[ordinal], strict=True)):
                        continue
                    chart_id = region['source_chart_id']
                    if any(_v2_max(normal, whole, vertices, points, offset, sign)+error*absolute <= 0
                           for (sign, normal, error, offset), whole in zip(carried_planes.get(chart_id, ()),
                                                                          carried_whole.get(chart_id, ()), strict=True)):
                        continue
                    chosen = True
                    yield 'row', voxel, ordinal
                if chosen:
                    yield 'end', voxel, None
                voxel.held = None       # made again if a row read ahead still needs it

        def saved_request(voxel, ordinal):
            req = dict(region_canonical_hash=region_hashes[ordinal], geometry_id=psup_geom_id, grid_id=grid_id,
                       voxel_index=list(voxel.at), max_components=max_components, static=static)
            if ordinal in kernel.birth_fans:
                req['ridge_fans'] = 1
            return req

        def fans_at(voxel, plate):
            # Only a moving support miss needs the fan ordinals. An empty tuple rules out all fans.
            if static or plate in voxel.fans:
                return None if static else voxel.fans[plate]
            groups = owner_fans[plate]
            if pruner is None:
                indices, payer = range(len(groups)), arena
            else:
                pruner.regions_at(voxel.at)     # fans_at answers for the last (i, j) row asked about
                indices, payer = pruner.fans_at(plate, voxel.at[2]), pruner.arena
            _, vertices, absolute, points = voxel.shape()
            kept = []
            for index in indices:
                planes = groups[index]
                payer.work((16+8*len(vertices))*len(planes))
                if not any(_v2_max(normal, whole, vertices, points, offset)+error*absolute <= 0
                           for normal, error, offset, whole in planes):
                    kept.append(index)
            voxel.fans[plate] = tuple(kept)
            return voxel.fans[plate]

        def missing(voxel, ordinal):
            """Whether a row read ahead has no saved result. Its fans are then found here, for the worker's request."""
            if psup_log is not None and psup_log.has(saved_request(voxel, ordinal), count_miss=True):
                return False
            fans_at(voxel, prepared_regions[ordinal][0]['plate_id'])
            return True

        owner_fans, carried_planes, carried_whole = kernel.owner_fans, kernel.carried_planes, kernel.carried_whole
        parallel = _parallel is not None and not static and pruner is not None and _parallel[0].mode == 'auto'
        ahead, rows, pending_supports = None, voxel_rows(), []
        with ExitStack() as birth_leases:
            if kernel.birth_fans:
                max_plate_fans = max((len(g) for g in owner_fans.values()), default=0)
                birth_leases.enter_context(budget.reserve(
                    2 * (64 + 8 * max_plate_fans), category='partition-current-birth-fans'))
            try:
                while True:
                    found = fans = prefiltered = None
                    found = next(rows, None)
                    if found is None:
                        break
                    if ahead is None:
                        step, voxel, ordinal = found
                    else:
                        step, voxel, ordinal, prefiltered = found
                    found = None
                    if step == 'excluded':
                        body._retain(448, 'partition-excluded-id')
                        excluded_cell_ids[voxel] = ordinal
                        continue
                    if step == 'native':
                        arena._retain(320, 'partition-native-index')
                        native_voxels[voxel] = ordinal
                        continue
                    at = voxel.at
                    if step != 'end':
                        region = prepared_regions[ordinal][0]
                        psup_req = None if psup_log is None else saved_request(voxel, ordinal)
                        support = (None if psup_log is None or step == 'missed' else psup_log.get(
                            psup_req, budget, restore=lambda payload: _restore_psup_row(payload, budget)))
                        if support is None:
                            fans = prefiltered if prefiltered is not None else _filter_birth_fans(
                                fans_at(voxel, region['plate_id']), kernel.birth_fans, ordinal)
                        if support is None and parallel:
                            if ahead is None:
                                from atlas_tectonics._private.integration.geometry.partition_parallel import LookAhead
                                ahead = LookAhead.start(rows, missing, arena, _parallel, geometry=geometry, current=current,
                                                        regions=regions, grid=grid, max_components=max_components,
                                                        birth_fans=kernel.birth_fans,
                                                        fans=sum(map(len, owner_fans.values())))
                                if ahead is None:
                                    parallel = False
                                else:
                                    pruner.arena, rows = ahead, iter(ahead)
                            if ahead is not None:
                                support = ahead.claim(voxel, ordinal, fans, psup_log, psup_req)
                        if support is _EMPTY_PSUP:
                            support = None
                            continue
                        restored = None if support is None else ordinal
                        if support is None:
                            support = kernel.compute(ordinal, voxel.shape(), fans, budget)
                            if psup_log is not None:
                                raw_row = support.value
                                raw_payload = b'{"empty":true}' if not raw_row['components'] else canonical_json(raw_row)
                                psup_log.put(psup_req, raw_payload, work_units=raw_row.get('work_units', 0), budget=budget)
                                del raw_row, raw_payload
                        row_owner = support
                        row = support.value
                        if not row['components']:
                            row = support = row_owner = None
                            continue
                        row.update(grid_id=grid_id, voxel_index=list(at), radial_band=region['radial_band'],
                            chart=region['chart'], source_chart_id=region['source_chart_id'])
                        if 'finite_stock_id' in region:
                            row.update(finite_stock_id=region['finite_stock_id'], stock_lineage=region['stock_lineage'],
                                       birth_boundary_id=region['birth_boundary_id'], birth_side=region['birth_side'])
                        for part in row['components']:
                            part['logical_cell_id'] = W._hash(dict(source_chart_id=region['source_chart_id'],
                                grid_id=grid_id, voxel_index=list(at), partition_path=part['partition_path']))
                            if not static:
                                parent_map = region.get('parent_cells', {})
                                old_key = ','.join(map(str, at))
                                parent_id = parent_map.get(old_key) if part['owner_ray_ids'] == region.get('parent_owner_ray_ids') else None
                                part['parent_cell_id'] = parent_id
                                part['start_identity'] = ('same physical component at accepted endpoint' if parent_id is not None else
                                    'exact zero: distinct original ownership fans at the shared start' if region.get('kind') != 'birth' else
                                    'exact zero: owner minus the identical start-owner union')
                        component_count += len(row['components'])
                        if max_components is not None and component_count > max_components:
                            raise V.VolumeError('complete source partition exceeds explicit component count; nothing omitted')
                        pending_supports.append((row_owner, restored))
                        support = row = part = row_owner = None
                        continue
                    # The spent ordering workspace then funds this voxel's stream tokens.
                    token_lease = _order_supports(pending_supports, budget)
                    contact = at in needed
                    while pending_supports:
                        row_owner, restored = pending_supports.pop()
                        row = row_owner.value
                        body._retain(192, 'partition-support-ids')
                        if compact_scope is None:
                            support = _issue(DifferentialSupport, row, budget)
                            support_id = support.support_id
                            supports.append(support)
                        else:
                            support_id = supports.issue_id(row)
                        support_ids.append(support_id)
                        if contact:
                            body._retain(512+128*len(row['components']), 'partition-contact-ids')
                            if at not in contact_voxels:
                                contact_voxels[at] = []
                            contact_voxels[at].append((support_id, tuple(p['logical_cell_id'] for p in row['components'])))
                        if not static:
                            for part in row['components']:
                                if part['parent_cell_id'] is not None:
                                    body._retain(512, 'partition-start-identities')
                                    identities.append(dict(parent_cell_id=part['parent_cell_id'], cell_id=part['logical_cell_id']))
                            part = None
                        stream_counter.add_owned_components(
                            row['components'],
                            lambda name, sc=row['source_chart_id'], c=row['constraints'], region=restored: (
                                sc, _constraint_identity_key(name, c[name], plane_identities, arena) if region is None else
                                _restored_identity_key(name, c[name], region, restored_identities, arena),
                            ),
                        )
                        row_owner = row = None
                    stream_counter.end_scope()
                    _reset_history(kernel.ray_pair)     # as _unpack does for a computed row; a saved one never gets there
                    del token_lease
            except BaseException as failure:
                _birth_failure_owner = _preserve_workspace(failure, birth_leases)
                if ahead is not None:
                    _queue_failure_owner = _preserve_workspace(failure, ahead._lease_stack)
                raise
            finally:
                found = fans = prefiltered = None
                if ahead is not None:
                    rows.close()
                    ahead._stop_looking()
                    ahead.queue.clear()
                    ahead.bundle = ahead._birth_fans = None
        if psup_log is not None:
            endpoint_checkpoints.flush()        # the stage's last held rows; a raise above publishes none of them
        contacts = {}
        for at, flat in native_voxels.items():
            for axis, end in product(range(3), (0, 1)):
                neighbour = list(at); neighbour[axis] += 1 if end else -1; neighbour = tuple(neighbour)
                if neighbour in native_voxels:
                    continue
                box = native[flat]
                key = flat, axis, end
                if key not in contacts:
                    body._retain(1024, 'partition-native-faces')
                    contacts[key] = dict(native_index=flat, physical_cell_id=box.cell_id,
                        axis=axis, end=end, side='xyz'[axis]+str(end), contacts=[], excluded_subfaces=[])
                group = contacts[key]
                if neighbour in excluded_cell_ids:
                    body._retain(512, 'partition-subfaces')
                    group['excluded_subfaces'].append(dict(voxel_index=list(neighbour),
                        axis=axis, end=1-end, physical_cell_id=excluded_cell_ids[neighbour]))
                elif any(neighbour[k] < 0 or neighbour[k] >= shape[k] for k in range(3)):
                    raise V.VolumeError('native face lies on unrepresented outer source domain')
                else:
                    for support_id, logical_ids in contact_voxels.get(neighbour, ()):
                        for logical_id in logical_ids:
                            body._retain(512, 'partition-contacts')
                            group['contacts'].append(dict(support_id=support_id,
                                logical_cell_id=logical_id, voxel_index=list(neighbour), axis=axis, end=1-end))
        body._retain(8192*fixed, 'partition-fixed-records')
        result = dict(schema='atlas.differential-partition.v1', scope='initial-current' if static else 'physical-interval',
            funding_id=funding.funding_id, source=original['source'], collar_plan_id=collar.plan_id,
            volume_map_id=original['volume_map_id'],
            current_geometry_id=geometry.geometry_id if static else None,
            network_id=current['network_id'] if static else current['parent_network_id'],
            start_time_s=current['start_time_s'], end_time_s=current['end_time_s'],
            component_keys=original['component_keys'], component_registry=original.get('component_registry'),
            grid_id=grid_id, grid_lines=[list(map(_qtext, line)) for line in lines],
            grid_origin_m=_store_vec(origin), grid_basis=[_store_vec(row) for row in basis],
            initial_source_plate_ids=list(sphere.network.plate_ids), source_regions=regions,
            excluded_static_cells=[c.record() for c in excluded],
            native_cells=[c.record() for c in native], support_ids=support_ids,
            native_contacts=[contacts[k] for k in sorted(contacts)], max_components=max_components,
            coverage='exact source-face set differences; common radial domain; disjoint owner fans and aligned Cartesian subdivision',
            stocks='not allocated or reseeded by this geometric issuer')
        if not static:
            result.update(interval_id=geometry.interval_id, parent_partition_id=parent_partition.partition_id,
                parent_network_id=current['parent_network_id'], endpoint_network_id=current['endpoint_network_id'],
                start_support_id=current['start_support_id'], end_support_id=current['end_support_id'],
                trajectory=current['trajectory'], trajectory_id=current['trajectory_id'],
                prior_trajectory_id=current['prior_trajectory_id'], identity_start_cells=identities,
                start_remap='exact accepted chart/fan/voxel identity; other siblings are geometric zero at the start')
        return result, supports, (stream_counter.count, stream_counter.pair_sum)


class _ChartDeclines:
    """Cell-independent proof declines for one chart at one instant."""
    __slots__ = ('declined_cone_levels', 'impossible_pair_families')

    def __init__(self):
        self.declined_cone_levels = 0
        self.impossible_pair_families = 0


def _growth_voxels(grid, first, lower2, upper2, fixed=None, zeros=()):
    """Test parents first, then every other possible voxel in numeric order.

    With ``fixed``, the collar and excluded cells of a moving parent's partition, the others are the
    boxes inside those. That partition has already proved every remaining box empty of the chart for
    its whole interval. ``zeros`` are parents whose saved measure is this same proof.
    """
    if fixed is not None:
        parents = sorted(tuple(map(int, key.split(','))) for key in first if key not in zeros)
        for at in chain(parents, (at for cell in fixed
                                  for spans in _cell_axis_spans(cell, grid.lines, grid.shape, grid.ordered)
                                  for at in product(*spans))):
            box = None if grid.ordered else grid.box(at)
            low, high = grid.bounds(at) if box is None else box._radial_bounds()
            if low < upper2 and high > lower2:
                yield at, box or grid.box(at), (low, high)
        return
    if not grid.ordered:
        for priority in (True, False):
            for at in product(*(range(n) for n in grid.shape)):
                if (','.join(map(str, at)) in first) == priority:
                    box = grid.box(at)
                    low, high = box._radial_bounds()
                    if low < upper2 and high > lower2:
                        yield at, box, (low, high)
        return
    parents = sorted(tuple(map(int, key.split(','))) for key in first)
    for at in parents:
        low, high = grid.bounds(at)
        if low < upper2 and high > lower2:
            yield at, grid.box(at), (low, high)
    index = 0
    z, z_max = grid.axes[2]
    for i, j, spans, _, low, high in grid.rows(((lower2, upper2),)):
        for span in spans:
            for k in span:
                at = i, j, k
                while index < len(parents) and parents[index] < at:
                    index += 1
                if index < len(parents) and parents[index] == at:
                    index += 1
                    continue
                yield at, grid.box(at), (low+z[k], high+z_max[k])


def _growth_chart_empty(region, old_time, grid, arena, budget, *, _bounds_memo, _fixed=None, _zeros=()):
    """Exact proof that a carried chart's cone has zero volume at the parent end instant.

    Returns the certificate name or None. See the growth_successor transform docstring.
    """
    chart = region.get('source_constraint_chart')
    if region.get('kind') != 'inherited' or chart is None:
        return None
    literals = tuple((name, sign) for name, sign in chart['literals'])
    wrapped = chart['constraints']
    rates = {canonical_json(wrapped[name].get('angular_velocity_rad_s')) for name, _ in literals}
    if (not literals or len(rates) != 1 or
            any(wrapped[name].get('kind') != 'snapshot-rotated' or
                W._decode(wrapped[name]['snapshot_offset_s']) != old_time for name, _ in literals)):
        return None
    inner = {name: wrapped[name]['constraint'] for name, _ in literals}
    identities = {name: _plane_identity(wrapped[name]) for name, _ in literals}
    if _consistent_literals(literals, identities) is None:
        return 'C1-opposite-duplicate-rigid-plane'
    declines = _ChartDeclines()
    for level in (0, 24):
        if _common_ray_cone_zero_volume(literals, inner, old_time, old_time, level, arena) is not None:
            return 'C4-instant-common-ray-cone'
        declines.declined_cone_levels |= 1 << level
    g = region['radial_layer']
    layer = V.RadialLayer(*(W._decode(g[k]) for k in ('radius_m', 'top_depth_m', 'bottom_depth_m')), budget=budget)
    lower2, upper2 = layer.bottom_radius_m**2, layer.top_radius_m**2
    # Voxels holding parent pieces first: a positive chart fails fast there.
    first = region.get('parent_cells', {})
    with _workspace(budget, 4096+256*len(first), 'growth-parent-order'):
        for _, box, radial in _growth_voxels(grid, first, lower2, upper2, _fixed, _zeros):
            zero = False
            for level in (0, 16, 32):
                detail = {}
                bounds, _, _, _ = _component_volume_certificate(layer, box, literals, inner, old_time, level,
                                                                arena, detail=detail, _radial=radial,
                                                                _bounds_memo=_bounds_memo, _cone_query=declines,
                                                                _layer_squares=(lower2, upper2))
                if bounds[1] == 0:
                    zero = True
                    break
                if not detail.get('angular_inner_empty'):
                    break
            if not zero:
                return None
    return 'C5-every-voxel-instant-zero'


@inclusive_timing('_growth_drop_empty_charts')
def _growth_drop_empty_charts(regions, step, old_time, grid_lines, collar, budget, *, carry=None, excluded=None,
                              collapsed=()):
    """Growth successor (b): the carried regions minus charts proved empty (exact).

    ``excluded``: the static cells a moving parent's partition left out, or None to test every box.
    The result never depends on which optional measures ``carry`` holds. ``collapsed`` names the charts
    whose cuts were merged since they were measured, so their saved zeros are not this test's proof.
    """
    if not regions:
        return regions, []
    base = collar.box_geometry()
    origin, basis = base.origin_m, base.basis
    lines = tuple(tuple(map(W._decode, axis)) for axis in grid_lines)
    radius = W._decode(step['radius_m'])
    translation = _grid_translation(origin, basis)
    if any(line[0] > -radius-t or line[-1] < radius-t for line, t in zip(lines, translation, strict=True)):
        return regions, None   # coverage not proved here: drop nothing/order later
    kept = {}
    prefixes = []
    with B._Arena(budget) as arena:
        from atlas_tectonics.integration.geometry.cone_zero import BoundsMemo

        class GrowthMemo(BoundsMemo):
            # One immutable grid. A new temporary box for a later chart must
            # reuse the same funded axes without retaining the CartesianCell.
            def _cell_entry(self, cell):
                return self.cells.get((cell.lower_m, cell.upper_m))

            def keep_axes(self, cell, axes, vertices):
                super().keep_axes(cell, axes, vertices)
                if self.cells.pop(id(cell), None) is not None:
                    key = cell.lower_m, cell.upper_m
                    self.cells[key] = key, axes, vertices

        grid = _RadialGrid(lines, origin, basis, arena, translation)
        fixed = None
        if excluded is not None:
            # The cells, and the axis runs and products of one walk through them.
            arena._retain(4096*(2+len(excluded))+256*sum(grid.shape), 'growth-fixed-cells')
            fixed = base, *(V.CartesianCell.from_record(row, budget=budget) for row in excluded)
        bounds_memo = GrowthMemo(arena)
        ordered = [(_owned_order_key(region, lambda row: _region_order_key(
            row, None, (lines, origin, basis)), budget), key, region) for key, region in regions.items()]
        ordered.sort(key=lambda item: item[0].value, reverse=True)
        while ordered:
            _key_owner, key, region = ordered.pop()
            with _workspace(budget, 4096+128*len(region.get('parent_cells', ())), 'growth-saved-zeros'):
                zeros = set()
                if ((carry is not None and carry.chart(
                        region, old_time, None if fixed is None or key in collapsed else zeros)) or
                        _growth_chart_empty(region, old_time, grid, arena, budget, _bounds_memo=bounds_memo,
                                            _fixed=fixed, _zeros=zeros) is None):
                    kept[key] = region
                    # Retain only the paid layer/class prefix; release the full key.
                    prefixes.append(_owned_order_key(region['radial_layer'],
                        lambda _layer, prefix=_key_owner.value[:2]: prefix, budget))
                zeros = None
            _key_owner = region = None
    return kept, prefixes


def prepare_interval_partition(parent_partition, interval, funding, sphere, collar, *,
                               finite_stock_state, max_components, budget, _runtime_transfer=None, compact_scope=None,
                               endpoint_checkpoints=None, _parallel=None):
    """Transport accepted clipped charts and retain exact start-field lineage.

    Each old chart/owner-fan intersection becomes a material chart BEFORE the
    fixed voxel and native/reservoir exclusions. At the next start its overlap
    with that same named fan is the old physical cell; other fan intersections
    are exactly zero by the previously proved disjoint fan partition. This is
    an identity transfer of actual fields, not an interpolated new temperature.
    New cross-fan and born components remain in the space-time partition even
    if both endpoint numerical volumes are zero. Repeated chart growth is
    admitted only within the caller's unchanged finite work/storage budget.
    """
    from atlas_tectonics.integration import material as M
    from atlas_tectonics._private.integration.geometry.partition_native_patch import partition_fields, partition_rows
    old_owner = partition_fields(parent_partition, ('scope', 'network_id', 'endpoint_network_id',
        'trajectory_id', 'funding_id', 'source', 'collar_plan_id', 'end_time_s', 'start_time_s', 'grid_lines'))
    old, step, original = old_owner.value, interval.record(), funding.descriptor()
    from atlas_tectonics._private.integration.geometry.live_partition_patch import resolve_scope, ChartLifetime
    compact_scope = resolve_scope(budget, compact_scope, parent_partition)
    retained_rows = ChartLifetime(parent_partition, compact_scope)
    static = old['scope'] == 'initial-current'
    previous_network = old['network_id'] if static else old['endpoint_network_id']
    previous_trajectory = W._hash([]) if static else old['trajectory_id']
    if (old['funding_id'] != funding.funding_id or old['source'] != original['source'] or
            not _transferred_partition_binding(parent_partition, old, funding, collar, budget, _runtime_transfer) or previous_network != step['parent_network_id'] or
            previous_trajectory != step['prior_trajectory_id'] or old['end_time_s'] != step['start_time_s']):
        raise V.VolumeError('differential material partition does not continue its actual accepted geometry')
    old_time = Q(0) if static else W._decode(old['end_time_s'])-W._decode(old['start_time_s'])
    collapsed = set()
    regions = _carried_partition_regions(parent_partition, step, old_time,
                                          retained_rows, compact_scope, collapsed)
    # Growth successor (b), new intervals only: a carried chart proved empty
    # at the parent end instant is empty for this whole interval; never seed it.
    carry = None
    if not static and hasattr(endpoint_checkpoints, 'family_log'):
        from atlas_tectonics.integration.endpoint_checkpoints import EndCarry
        carry = EndCarry(endpoint_checkpoints, budget, parent_partition.partition_id, old['end_time_s'])
    regions, carried_prefixes = _growth_drop_empty_charts(
        regions, step, old_time, old['grid_lines'], collar, budget, carry=carry,
        excluded=None if static else original.get('excluded_static_cells', ()), collapsed=collapsed)
    del collapsed
    # Actual finite birth declarations, not a fake old patch/source key. The
    # owner registry gives these their own component slots and physical fields.
    finite_record = finite_stock_state.record()
    stocks = finite_record['stocks']
    birth_interval_id = None                      # hashed once, and only if a ridge row needs it
    birth_bands = None
    from atlas_tectonics.integration.coupling.regional_inventory import boundary_stocks
    by_boundary = boundary_stocks(stocks)
    for boundary in step['boundary_paths']:
        if boundary['kind'] != S.RIDGE:
            continue
        for side, supply in boundary['supplies'].items():
            plate = boundary[side+'_plate_id']
            selected = [row for row in by_boundary['declared-finite-shell-birth', boundary['boundary_id']]
                if row['lineage']['supply'] == supply and row['lineage']['plate_id'] == plate]
            column = M.BirthColumn.from_record(selected[0]['lineage']['birth_column'])
            layers = M.layer_geometry(column, budget=budget)
            for row in selected:
                lineage = row['lineage']
                layer_record = layers[lineage['sublayer']].record()
                if birth_bands is None:
                    birth_bands = {}
                    for owned in partition_rows(parent_partition,
                            'source_regions', fields=('radial_band', 'plate_id', 'radial_layer')):
                        region_row = owned.value
                        birth_bands[region_row['plate_id'], canonical_json(region_row['radial_layer'])] = region_row['radial_band']
                if birth_interval_id is None:
                    birth_interval_id = interval.interval_id
                key = W._hash(dict(birth_interval_id=birth_interval_id, stock_id=row['stock_id']))
                regions[key] = dict(source_chart_id=key, kind='birth',
                    source_key=[lineage['source_id'], lineage['sublayer']], plate_id=plate,
                    radial_band=birth_bands[plate, canonical_json(layer_record)], chart=key, radial_layer=layer_record,
                    finite_stock_id=row['stock_id'], stock_lineage=lineage,
                    birth_boundary_id=boundary['boundary_id'], birth_side=side)
    if not regions or (max_components is not None and len(regions) > max_components):
        raise V.VolumeError('carried material chart inventory exceeds the declared finite component limit')
    grid_lines = tuple(tuple(map(W._decode, axis)) for axis in old['grid_lines'])
    final_fields = dict(finite_state_id=finite_stock_state.state_id, finite_owner_id=finite_stock_state._owner.owner_id,
        component_registry_id=finite_record['registry_id']
            if 'registry_id' in finite_record else finite_stock_state._owner._checked_registry_id())
    del step, stocks, finite_record, old, old_owner, birth_bands, by_boundary
    result = _assemble_partition(funding, sphere, interval, collar, original,
        list(regions.values()), grid_lines=grid_lines,
        max_components=max_components, budget=budget, parent_partition=parent_partition,
        compact_scope=compact_scope, _final_fields=final_fields, _carried_prefixes=carried_prefixes,
        endpoint_checkpoints=endpoint_checkpoints, _parallel=_parallel)
    return result


def enclose_initial_partition(partition, *, max_volume_error_m3, max_leaves, budget,
                              relative_error=None, measurement_store=None, measurement_context=None):
    """Certify actual initial CV measures, without inventing a future interval.

    The achieved per-component widths sum to no more than the caller's
    predeclared total. Positive inner-subset witnesses and all zero/uncertain
    rows are retained; no thermal surrogate volume enters these intervals.
    An explicit relative_error additionally bounds each exterior component's
    initial quadrature dilution, using one retained query per component. Where
    that bound alone keeps the sum within the total, no equal share is imposed.
    Omission preserves the legacy absolute-only query and record.
    Explicit store/context reuse only complete source-bound local measurements;
    the complete partition and initial allocation are still checked normally.
    """
    p = partition.record()
    width = W._q(max_volume_error_m3)
    shell = None
    if relative_error is not None:
        # The components are disjoint parts of the shell that encloses every source layer, so widths of at most
        # relative_error times each volume sum to at most relative_error times its volume. 355/113 > pi.
        layers = [row['radial_layer'] for row in p['source_regions']]
        outer = max(W._decode(g['radius_m'])-W._decode(g['top_depth_m']) for g in layers)
        inner = min(W._decode(g['radius_m'])-W._decode(g['bottom_depth_m']) for g in layers)
        shell = Q(4, 3)*Q(355, 113)*(outer**3-inner**3)
    if shell is not None and Q(relative_error)*shell <= width:
        local_width = width
    else:
        issued_counts = getattr(partition, '_stream_query_counts', None)
        count = (sum(len(s.record()['components']) for s in partition.supports) if issued_counts is None
                 else issued_counts[0])
        local_width = width/max(1, count)
    # initpar r1 (T/ck/transforms/initpar_r1.py): None unless a caller opened a pass.
    prefetch = None
    if relative_error is not None:
        from atlas_tectonics.integration.parallel.initial_parallel import active as _initial_parallel
        prefetch = _initial_parallel()
        if prefetch is not None:
            prefetch = prefetch.start(partition, budget=budget, relative_error=relative_error,
                                      max_width_m3=local_width, max_leaves=max_leaves)
    cells = []
    for index, row in enumerate(p['native_cells']):
        box = V.CartesianCell.from_record(row, budget=budget)
        cells.append(dict(cell_id=W._hash(dict(kind='collar', cell_id=box.cell_id)),
            kind='collar', index=index, physical_cell_id=box.cell_id,
            volume_bounds_m3=[_qtext(box.volume_m3)]*2))
    from atlas_tectonics.integration.geometry.dual_geometry import MeasurementGroup
    with (nullcontext() if measurement_store is None else
          MeasurementGroup(measurement_store, measurement_context, budget)) as group:
        for support in partition.supports:
            row = support.record()
            for component in row['components']:
                accuracy = None
                if relative_error is None:
                    measured = component_volume_bounds(support, component['logical_cell_id'], endpoint='start',
                        max_width_m3=local_width, max_leaves=max_leaves, positive_witness=True, budget=budget).record()
                    if not measured['met']:
                        raise V.VolumeError('initial physical component exceeds the declared measure/work request')
                else:
                    from atlas_tectonics.integration.geometry.dual_geometry import measure_initial_component, cached_initial_component
                    measure = measure_initial_component if measurement_store is None else cached_initial_component
                    reuse = {} if measurement_store is None else dict(store=measurement_store,
                        context=measurement_context, _group=group)
                    reuse['_support_record'] = row
                    if prefetch is not None:
                        reuse['_volume'] = prefetch
                    accuracy = cast(dict[str, Any], measure(support, component['logical_cell_id'],
                        relative_error=relative_error, absolute_width_m3=local_width,
                        max_leaves_per_query=max_leaves, budget=budget, **reuse))
                    measured = dict(max(accuracy['queries'], key=lambda q: W._decode(q['positive_witness_m3'])),
                        lower_m3=_qtext(accuracy['bounds'][0]), upper_m3=_qtext(accuracy['bounds'][1]))
                cells.append(dict(cell_id=component['logical_cell_id'], kind='exterior',
                    source_key=row['source_key'], voxel_index=row['voxel_index'], radial_band=row['radial_band'],
                    chart=row['chart'], source_chart_id=row['source_chart_id'], support_id=support.support_id,
                    volume_bounds_m3=[measured['lower_m3'], measured['upper_m3']],
                    positive_witness_m3=measured['positive_witness_m3']))
                if accuracy is not None:
                    cells[-1]['initial_accuracy'] = dict(accuracy,
                        bounds=list(map(_qtext, accuracy['bounds'])),
                        relative_error_bound=_qtext(accuracy['relative_error_bound']),
                        requested_relative_error=_qtext(accuracy['requested_relative_error']),
                        absolute_width_m3=_qtext(accuracy['absolute_width_m3']))
                if 'positive_witness_point_m' in measured:
                    cells[-1]['positive_witness_point_m'] = measured['positive_witness_point_m']
                    cells[-1]['positive_witness_point_rule'] = measured['positive_witness_point_rule']
    if prefetch is not None:
        prefetch.finish()
    result = dict(schema='atlas.differential-initial-bounds.v1', scope='initial-current',
        partition_id=partition.partition_id, funding_id=p['funding_id'], collar_plan_id=p['collar_plan_id'],
        source=p['source'], current_geometry_id=p['current_geometry_id'], network_id=p['network_id'],
        support_id=W._hash(dict(epoch_network_id=p['network_id'], segments=[])),
        trajectory_id=W._hash([]), trajectory=dict(segments=[]), time_s=p['start_time_s'],
        grid_id=p['grid_id'], grid_lines=p['grid_lines'], grid_origin_m=p['grid_origin_m'], grid_basis=p['grid_basis'],
        support_ids=p['support_ids'], component_keys=p['component_keys'], component_registry=p['component_registry'],
        excluded_static_cells=p['excluded_static_cells'], cells=cells,
        max_volume_error_m3=_qtext(width), max_leaves=max_leaves,
        physical_volume_scope='exact source-owned cone/shell/Cartesian geometry; no future trajectory or stock allocation')
    if relative_error is not None:
        result['relative_error'] = _qtext(Q(relative_error))
    return _issue(DifferentialInitialBounds, result, budget)


def _support_pose_input(support, endpoint, budget, record=None):
    record = support.record() if record is None else record
    time = Q(0) if endpoint == 'start' else W._decode(record['duration_s'])
    return record, time


def _posed_support_record_for_id(support_id, record, endpoint, posed):
    return dict(schema='atlas.differential-posed-support.v1', support_id=support_id,
        interval_id=record['interval_id'], endpoint=endpoint, time_s=record[endpoint+'_time_s'],
        plate_id=record['plate_id'], source_key=record['source_key'], kind=record['kind'],
        radial_layer=record['radial_layer'], voxel=record['voxel'], constraints=posed,
        components=record['components'], physical_constraint_record=record['constraints'])


def _posed_support_record(support, record, endpoint, posed):
    return _posed_support_record_for_id(support.support_id, record, endpoint, posed)


def _posed_support_data(record, support_id, *, endpoint, budget):
    """Pose every constraint of an already-decoded support record without issuing JSON."""
    time = Q(0) if endpoint == 'start' else W._decode(record['duration_s'])
    with B._Arena(budget) as arena:
        arena.stack.callback(_reset_history)
        posed = {}
        for name, value in record['constraints'].items():
            normal, error, offset = _constraint_pose(value, time, time, 24, arena)
            posed[name] = dict(normal=_store_vec(normal), error_euclidean=_qtext(error), offset=_qtext(offset))
        return _posed_support_record_for_id(support_id, record, endpoint, posed)


def posed_support(support, *, endpoint, budget):
    """Shared rational plane representatives plus rigorously bounded true errors.

    Thermal geometry may use the representative planes; physical volumes must
    use component_volume_bounds. The returned constraints remain shared rather
    than duplicated into every convex component.
    """
    record = support.record()
    result = _posed_support_data(record, support.support_id, endpoint=endpoint, budget=budget)
    return _issue(DifferentialMeasure, result, budget)


def _mesh_pose_filter(record, booked):
    """Whether borrowed component literals permit a bounded scan without a name set.

    This is eligibility, not validation: unproven shapes take the complete pose
    path, preserving its failures before a consumer reads malformed literals.
    No name set or retained cache competes with mandatory arithmetic admission.
    At most 128 components and 128 carried literals bound each extra scan;
    larger inventories retain the original algorithm without a numerical limit.
    """
    if type(booked) is not dict or type(record.get('components')) is not list:
        return False
    if len(record['components']) > 128:
        return False
    count = 0
    for component in record['components']:
        if type(component) is not dict or type(component.get('logical_cell_id')) is not str:
            return False
        if not booked.get(component['logical_cell_id'], Q(0)):
            continue
        literals = component.get('constraints')
        if type(literals) is not list:
            return False
        for literal in literals:
            if type(literal) is not list or len(literal) != 2 or type(literal[0]) is not str:
                return False
            count += 1
            if count > 128:
                return False
    return True


def _dyadic_quaternion_matrix(quaternion):
    w, x, y, z = quaternion
    norm = w*w+x*x+y*y+z*z
    matrix = (
        (w*w+x*x-y*y-z*z, 2*(x*y-w*z), 2*(x*z+w*y)),
        (2*(x*y+w*z), w*w-x*x+y*y-z*z, 2*(y*z-w*x)),
        (2*(x*z-w*y), 2*(y*z+w*x), w*w-x*x-y*y+z*z),
    )
    return matrix, norm


def _unwrap_rotated_normal(constraint, *, _nested=False):
    kind = constraint['kind']
    if kind == 'rotated-normal':
        normal = _load_vec(constraint['normal'])
        omega = _load_vec(constraint['angular_velocity_rad_s'])
        if len(normal) == 3 and len(omega) == 3:
            return normal, ((omega, None),)
        return None
    if _nested and kind == 'fixed-plane' and W._decode(constraint['offset']) == 0:
        normal = _load_vec(constraint['normal'])
        if len(normal) == 3:
            return normal, ()
        return None
    if kind == 'snapshot-rotated':
        inner = _unwrap_rotated_normal(constraint['constraint'], _nested=True)
        if inner is not None:
            normal, steps = inner
            offset = W._decode(constraint['snapshot_offset_s'])
            omega = _load_vec(constraint['angular_velocity_rad_s'])
            if len(omega) == 3:
                return normal, tuple((w, offset if d is None else d) for w, d in steps)+((omega, None),)
    return None


def _make_mesh_constraint_pose(arena, pose_memo=None):
    """Shared pure-dyadic SO(3, Q) rotation matrices for one or more supports' thermal mesh."""
    from atlas_tectonics.integration.coupling import exterior_mesh as E
    goal = Q(1, 1 << 96)
    local_cache = {} if pose_memo is None else pose_memo

    def get_pose(steps):
        key = tuple((w, d) for w, d in steps if d != 0 and any(w))
        if key not in local_cache:
            if not key:
                matrix = ((Q(1), Q(0), Q(0)), (Q(0), Q(1), Q(0)), (Q(0), Q(0), Q(1)))
                arena.keep((*(x for row in matrix for x in row), Q(0)), objects=8)
                local_cache[key] = (matrix, Q(0))
            else:
                segments = [dict(angular_velocity_rad_s=_store_vec(w),
                                 start_time_s=_qtext(Q(0)), end_time_s=_qtext(d)) for w, d in key]
                quat, err = E._representative_pose(segments, goal, arena)
                with V._work((*quat, err), arena.resource, convert_values=False):
                    arena.work(32)
                    matrix, norm = _dyadic_quaternion_matrix(quat)
                    scaled_err = norm*err
                    scalars = (*(q for w, d in key for q in (*w, d)),
                               *(x for row in matrix for x in row), scaled_err)
                    arena.keep(scalars, objects=8+2*len(key))
                    local_cache[key] = (matrix, scaled_err)
        return local_cache[key]

    def pose_one(constraint, time_val):
        if not (type(time_val) is Q and time_val > 0):
            return _constraint_pose(constraint, time_val, time_val, 24, arena)
        if not _constraint_pose(constraint, time_val, time_val, 24, arena, _validate_only=True):
            return _constraint_pose(constraint, time_val, time_val, 24, arena)
        paths = _constraint_edge_ray_paths(constraint)
        if (paths is not None and len(paths) == 2 and
                all(len(d) == 3 and len(w) == 3 and all(len(pw) == 3 for pw, _ in pr)
                    for d, w, pr in paths)):
            values, directions, rotations = [], [], []
            for direction, omega, prior in paths:
                directions.append(direction)
                rotations.extend(pw for pw, _ in prior)
                rotations.append(omega)
                matrix, scaled_err = get_pose((*prior, (omega, time_val)))
                with V._work((*direction, scaled_err, *(x for row in matrix for x in row)),
                             arena.resource, convert_values=False):
                    arena.work(32)
                    rotated = tuple(sum(matrix[i][j]*direction[j] for j in range(3)) for i in range(3))
                    values.append((rotated, scaled_err*sum(map(abs, direction))))
            return _pose_edge_cross(values, directions, rotations, arena)
        unwrapped = _unwrap_rotated_normal(constraint)
        if unwrapped is not None:
            normal0, steps = unwrapped
            matrix, scaled_err = get_pose(tuple((w, time_val if d is None else d) for w, d in steps))
            with V._work((*normal0, scaled_err, *(x for row in matrix for x in row)),
                         arena.resource, convert_values=False):
                arena.work(32)
                rotated = tuple(sum(matrix[i][j]*normal0[j] for j in range(3)) for i in range(3))
                return rotated, scaled_err*sum(map(abs, normal0)), Q(0)
        return _constraint_pose(constraint, time_val, time_val, 24, arena)

    return pose_one


def _mesh_posed_support_data(support, record, *, endpoint, booked, budget, pose_memo=None, arena=None, _raw=False):
    """Private partial pose data for the mesh's booked components without issuing JSON.

    Visit constraints in their original order. For constraints outside the
    booked components, keep the shared decoder and shape checks and fall back
    to the full pose calculation when needed.
    """
    record, time = _support_pose_input(support, endpoint, budget, record)
    filtered = _mesh_pose_filter(record, booked)
    with (B._Arena(budget) if arena is None else nullcontext(arena)) as pose_arena:
        pose_one = _make_mesh_constraint_pose(pose_arena, pose_memo=pose_memo)
        posed = {}
        # one walk of the booked components' literals, not one per constraint
        needed = {literal[0] for component in record['components'] if booked.get(component['logical_cell_id'], Q(0))
                  for literal in component['constraints']} if filtered and record['constraints'] else ()
        for name, value in record['constraints'].items():
            if filtered:
                if name not in needed:
                    if not _constraint_pose(value, time, time, 24, pose_arena, _validate_only=True):
                        _constraint_pose(value, time, time, 24, pose_arena)
                    continue
            normal, error, offset = pose_one(value, time)
            # _raw: the values a reader of the text form would decode, without writing and parsing them
            posed[name] = ((tuple(map(Q, normal)), Q(error), Q(offset)) if _raw else
                           dict(normal=_store_vec(normal), error_euclidean=_qtext(error), offset=_qtext(offset)))
        return _posed_support_record(support, record, endpoint, posed)


def _mesh_posed_support(support, record, *, endpoint, booked, budget):
    """Private partial pose for the mesh's booked components, never public coverage.

    _mesh_posed_support_data visits constraints in their original order and
    handles validation and numerical fallback for unused constraints.
    Only needed representatives are encoded. The original issue lease owns
    the resulting bytes, including the complete physical constraint record
    and metadata. No extra collection or optional reservation is needed.
    The public posed_support is intact.
    """
    result = _mesh_posed_support_data(support, record, endpoint=endpoint, booked=booked, budget=budget)
    return _issue(DifferentialMeasure, result, budget)


# U-5: detached decoded support records in an 8 MiB accounted LRU memo, keyed by the record's own bytes,
# each with its first component per logical cell id. Lower-case: the execution identity captures upper-case
# module values. Callers only read what they get. The lock: interface and batch threads call here.
_support_records_cap_bytes = 8 << 20
_support_records = BoundedLRUMemo(lambda: _support_records_cap_bytes, ('support',))
_support_lock = threading.Lock()


def _support_memo_key(support):
    v2_key = getattr(support, '_v2_memo_key', None)
    return v2_key if v2_key is not None else support._json


def _kept_support_by_key(key):
    with _support_lock:
        return _support_records.get('support', key)


def _support_cached_or_decode(support):
    key = _support_memo_key(support)
    with _support_lock:
        kept = _support_records.get('support', key)
    if kept is not None:
        return kept[0], True
    return support.record(), False


def _support_cache_put(support, record):
    cells = {}
    for row in record['components']:
        cells.setdefault(row['logical_cell_id'], row)   # the first row of an id, as the search found it
    key = _support_memo_key(support)
    with _support_lock:
        _support_records.put('support', key, (record, cells))


def _support_kept(support):
    key = _support_memo_key(support)
    with _support_lock:
        kept = _support_records.get('support', key)
        if kept is not None:
            return kept
    record = support.record()
    cells = {}
    for row in record['components']:
        cells.setdefault(row['logical_cell_id'], row)   # the first row of an id, as the search found it
    kept = (record, cells)
    with _support_lock:
        _support_records.put('support', key, kept)
    return kept


def _find_component(cells, logical_cell_id):
    try:
        return cast(dict, cells.get(logical_cell_id))
    except TypeError:                                   # an unhashable id matched no row before either
        return None


def _unpack_support_component(kept, logical_cell_id, budget):
    record, cells = kept
    component = _find_component(cells, logical_cell_id)
    layer = V.RadialLayer(*(W._decode(record['radial_layer'][key])
                           for key in ('radius_m', 'top_depth_m', 'bottom_depth_m')), budget=budget)
    cell = V.CartesianCell.from_record(record['voxel'], budget=budget)
    return record, component, layer, cell


def _support_component(support, logical_cell_id, budget):
    return _unpack_support_component(_support_kept(support), logical_cell_id, budget)


def _build_wall_cone_graph(constraints, comp_constraints):
    keys, ids, edges, adjacency = [], {}, {}, {}
    for name, sign in comp_constraints:
        paths = _constraint_edge_ray_paths(constraints[name])
        if paths is None or len(paths) != 2 or sign not in (-1, 1):
            continue
        pair = []
        for path in paths:
            if path not in ids:
                ids[path] = len(keys)
                keys.append(path)
            pair.append(ids[path])
        i, j = pair if sign == 1 else pair[::-1]
        edges[i, j] = (name, sign)
        adjacency.setdefault(i, set()).add(j)
    if len(edges) < 3:
        return (), {}, {}
    return tuple(keys), edges, {i: frozenset(js) for i, js in adjacency.items()}


def _cone_graph_bytes(logical_cell_id, keys, edges, adjacency):
    key_bytes = 4*len(logical_cell_id)
    if len(edges) < 3:
        return V._keep_bytes((), 4) + key_bytes
    values = tuple(q for direction, omega, prior in keys
                   for q in (*direction, *omega, *(v for old, dt in prior for v in (*old, dt))))
    objects = 4 + 3*len(keys) + 2*len(edges) + sum(len(js) for js in adjacency.values())
    return V._keep_bytes(values, objects) + key_bytes + sum(4*len(name) for name, _ in edges.values())


class _WallBoxOwner:
    """Single-support byte-bounded cache for whole-interval wall constraint boxes, face clips and cone adjacency."""
    MAX_BYTES = 2 << 20
    HEADROOM_BYTES = 8 << 20

    def __init__(self, budget, *, headroom_bytes=HEADROOM_BYTES, keep_faces=False):
        self._budget = V.select_budget(budget)
        self._headroom_bytes = headroom_bytes
        # With keep_faces: the caller's own grid box for the next wall, and the cell id and six face rows of the
        # grid box last served, as the caller's kept walls hold them. Nothing of a restored box is kept.
        self._keep_faces, self._grid_box, self._slot_box, self._slot_cell_id, self._slot_faces = keep_faces, None, None, None, None
        self._stack = ExitStack()
        self._support_key = None
        self._prepared = None
        self.row_width = None
        self._boxes = {}
        self._cones = {}
        self._faces = {}
        self._retained_bytes = 0

    def _reset(self):
        self._boxes.clear()
        self._cones.clear()
        self._faces.clear()
        self._prepared = self.row_width = None
        self._support_key = None
        self._retained_bytes = 0
        self._stack.close()
        self._stack = ExitStack()

    def close(self):
        self._reset()
        self._budget = self._grid_box = self._slot_box = self._slot_cell_id = self._slot_faces = None

    def _wall_cached(self, cell, axis, end):
        box = self._grid_box
        if box is None or box._geometry() != cell._geometry():
            self._slot_box = None
            return None, None
        if box is not self._slot_box:
            self._slot_box, self._slot_cell_id, self._slot_faces = box, None, [None]*6
        return self._slot_cell_id, self._slot_faces[2*axis+end]

    def _remember_wall(self, axis, end, row):
        """Keep a wall the caller now holds; only straight after that wall's own met call, so the box is the same."""
        if self._slot_box is not None:
            self._slot_cell_id, self._slot_faces[2*axis+end] = row['physical_cell_id'], row['face']

    def _activate(self, support_id, duration):
        if self._budget is None or support_id is None:
            return False
        key = (support_id, duration)
        if key != self._support_key:
            self._reset()
            self._support_key = key
        elif self._retained_bytes and getattr(self._budget, 'available_bytes', 0) < self._headroom_bytes:
            # Shed optional bytes immediately when shared headroom drops so mandatory work is never starved.
            self._reset()
            self._support_key = key
        return True

    def _admit(self, size):
        if (self._budget is None
                or size > self.MAX_BYTES - self._retained_bytes
                or getattr(self._budget, 'available_bytes', 0) < size + self._headroom_bytes):
            return False
        with ExitStack() as admission:
            if admission.enter_context(
                self._budget.try_reserve(size, category='differential-wall-constraint-box-cache')
            ):
                self._stack.enter_context(admission.pop_all())
                self._retained_bytes += size
                return True
        return False

    def constraint_boxes(self, support_id, constraints, name, duration, scratch, *, active=None):
        if active is None:
            active = self._activate(support_id, duration)
        hit = self._boxes.get(name) if active else None
        if hit is not None:
            result, work = hit
            if work:
                scratch.work(work)      # the row records the work, so it can't depend on which wall came first
            return result
        # Nearby supports repeat most constraints under names that change, so the shared table goes by content.
        key = canonical_json(constraints[name]), duration
        kept = _ROTATION_TABLE.get('wall_cbox', key)
        if kept is None:
            before = scratch.work_units
            result = _constraint_boxes(constraints[name], Q(0), duration, 0, scratch)
            kept = result, scratch.work_units-before
            _ROTATION_TABLE.put('wall_cbox', key, kept)
        elif kept[1]:
            scratch.work(kept[1])
        box, offset = result = kept[0]
        if active and self._admit(V._keep_bytes((*(q for pair in box for q in pair), offset), 8) + 4*len(name)):
            self._boxes[name] = kept
        return result

    def cone_graph(self, support_id, logical_cell_id, constraints, comp_constraints, duration):
        active = self._activate(support_id, duration)
        usable_key = active and type(logical_cell_id) is str
        hit = self._cones.get(logical_cell_id) if usable_key else None
        if hit is not None:
            return hit
        keys, edges, adjacency = _build_wall_cone_graph(constraints, comp_constraints)
        if usable_key and self._admit(_cone_graph_bytes(logical_cell_id, keys, edges, adjacency)):
            self._cones[logical_cell_id] = (keys, edges, adjacency)
        return keys, edges, adjacency


def _wall_cone_zero_measure(record, component, face, duration, arena, *,
                            _box_owner=None, support_id=None, logical_cell_id=None):
    """A complete positive ray cone meets this origin-plane face in one ray.

    All three literal-directed cyclic edges and a strictly positive whole-
    interval determinant establish the nonnegative generator cone. If all
    generator projections onto a face normal are nonpositive, with at least
    two strictly negative throughout, a point in the face can use at most
    one generator. Its section has zero 2-D area, irrespective of the shell.
    Two generators in the face are deliberately insufficient. Ordered ray
    history and current motion use the existing componentwise rotation bounds.
    """
    with V._work((duration, *face[0], *face[3]), arena.resource, convert_values=False):
        if O._dot(face[0], face[3]) != 0:
            return None
    if _box_owner is not None:
        keys, edges, adjacency = _box_owner.cone_graph(
            support_id, logical_cell_id, record['constraints'], component['constraints'], duration)
    else:
        keys, edges, adjacency = _build_wall_cone_graph(record['constraints'], component['constraints'])
    if len(edges) < 3:
        return None
    operands = (duration, *face[3], *(q for direction, omega, prior in keys for q in
        (*direction, *omega, *(v for old, dt in prior for v in (*old, dt)))))
    with B._ChildArena(arena) as scratch, V._work(operands, arena.resource, convert_values=False):
        scratch.work(128+64*len(keys))
        boxes = {}
        def box(index):
            if index not in boxes:
                direction, omega, prior = keys[index]
                posed = tuple((q, q) for q in direction)
                for old, dt in prior:
                    posed = _rotation_boxes(posed, old, dt, dt, 0, scratch)
                posed = _rotation_boxes(posed, omega, Q(0), duration, 0, scratch)
                scratch.keep(tuple(q for pair in posed for q in pair), 4)
                boxes[index] = posed
            return boxes[index]
        normal = tuple((q, q) for q in face[3])
        for i in adjacency:
            for j in sorted(adjacency[i]):
                for k in sorted(adjacency.get(j, ())):
                    scratch.work(16)
                    if not (i < j and i < k and i in adjacency.get(k, ())):
                        continue
                    triangle = i, j, k
                    projected = tuple(_dot_bounds(normal, box(index)) for index in triangle)
                    negative = all(hi <= 0 for lo, hi in projected) and sum(hi < 0 for lo, hi in projected) >= 2
                    positive = all(lo >= 0 for lo, hi in projected) and sum(lo > 0 for lo, hi in projected) >= 2
                    scratch.work(128)
                    if not (negative or positive):
                        continue
                    determinant = _dot_bounds(box(i), _cross_bounds(box(j), box(k)))
                    scratch.work(256)
                    if determinant[0] <= 0:
                        continue
                    return dict(method='whole-interval-ray-cone-zero-area', pose_level=0,
                        triangle_literals=[list(edges[triangle[q], triangle[(q+1) % 3]]) for q in range(3)],
                        determinant_bounds=list(map(_qtext, determinant)),
                        face_normal=_store_vec(face[3]),
                        generator_projection_bounds=[list(map(_qtext, pair)) for pair in projected],
                        scope='fixed-face intersection lies in at most one ray throughout the complete time interval')
    return None


def _wall_outer_zero_measure(record, component, layer, face, duration, arena, *,
                             _box_owner=None, wall_cache=None, support_id=None):
    """Certify zero area on the actual fixed face for the WHOLE interval.

    Each boxed angular line is an upper bound on its signed constraint at
    every point of this rectangle and every query time. The radial lines
    likewise contain the true shell intersection. Their convex polygon
    therefore contains every true face section up to zero-area boundaries;
    exact zero polygon area
    proves zero flux without inferring face area from a volume certificate.
    This is a sufficient screen only: uncertain positive area falls through.
    """
    values = (duration, layer.bottom_radius_m, layer.top_radius_m,
              *(q for vector in face[:4] for q in vector),
              *(q for pair in face[4] for q in pair))
    constraints = record['constraints']
    plain = ((W._clip2, W._line, W._integral) == W._CHAIN_REFERENCE and W._radial_planes is _ORIGINAL_RADIAL_PLANES
             and _boxed_constraint_line is _ORIGINAL_BOXED_CONSTRAINT_LINE)
    # Checked once: shedding later in this proof would leave the kept polygons it is using unbooked.
    active = _box_owner is not None and _box_owner._activate(support_id, duration)
    with B._ChildArena(arena) as scratch:
        held = _box_owner._faces.get(face) if active and plain else None
        if held is None:
            with V._work(values, arena.resource, convert_values=False):
                polygon = W._rectangle(face[4])
                if W._radial_planes is _ORIGINAL_RADIAL_PLANES:
                    cached = None if wall_cache is None else wall_cache[0]
                    if cached is None:
                        dots = W._face_dots(face)
                        squares = (layer.bottom_radius_m**2, layer.top_radius_m**2)
                        cached = (dots, squares)
                        if wall_cache is not None and _optional_keep(
                            arena, V._keep_bytes((*dots, *squares), 3), 'differential-wall-radial-cache'
                        ):
                            wall_cache[0] = cached
                    dots, squares = cached
                    radial = W._radial_planes_pair(face, face[4], layer, dots, squares, _inner=False)
                else:
                    radial = W._radial_planes(face, face[4], layer, False)
                for line in radial:
                    polygon = W._clip2(polygon, line, scratch)
                    scratch.keep(tuple(q for point in polygon for q in point), len(polygon))
                extrema = _face_coordinate_extrema(face, face[4]) if polygon and plain else ()
                scratch.keep(tuple(q for pair in extrema for q in pair), len(extrema))
            held = polygon, len(radial), extrema, None
            if active and plain and _box_owner._admit(V._keep_bytes(
                    (*values, *(q for pair in (*polygon, *extrema) for q in pair)), 16+len(polygon))):
                held = _box_owner._faces[face] = (*held[:3], {})
        # Each kept clip is (polygon in, polygon out, box work). Holding the polygon it started from keeps its id unique.
        polygon, radial, extrema, clips = held
        scratch.work(128)
        examined = 0
        for name, sign in component['constraints']:
            if not polygon:
                break
            key = id(polygon), name, sign
            hit = None if clips is None else clips.get(key)
            if hit is not None:
                _, polygon, work = hit
                if work:
                    scratch.work(work)
            else:
                before = scratch.work_units
                box, offset = (_box_owner.constraint_boxes(support_id, constraints, name, duration, scratch, active=active)
                               if _box_owner is not None else _constraint_boxes(constraints[name], Q(0), duration, 0, scratch))
                work = scratch.work_units-before
                with V._work((*values, offset, *(q for pair in box for q in pair)), arena.resource, convert_values=False):
                    line = (_boxed_constraint_lines(face, extrema, box, offset, sign, False) if plain else
                            _boxed_constraint_line(face, face[4], box, offset, sign, False))
                clipped = W._clip2(polygon, line, scratch)
                scratch.keep(tuple(q for point in clipped for q in point), len(clipped))
                if clips is not None and _box_owner._admit(V._keep_bytes(
                        tuple(q for point in (*polygon, *clipped) for q in point), 8+len(polygon)+len(clipped))+4*len(name)):
                    clips[key] = polygon, clipped, work
                polygon = clipped
            examined += 1
            scratch.work(64)
        if (polygon or not plain) and W._integral(polygon, (Q(0), Q(0), Q(1)), scratch) != 0:
            return None
        return dict(method='whole-interval-outer-face-zero-area', pose_level=0,
                    angular_literals_examined=examined, radial_outer_halfplanes=radial,
                    scope='zero fixed-face area throughout the complete time interval')

def _wall_verdict_key(support_id, record, logical_cell_id, axis, end, width, max_leaves, omega, duration):
    """One framed identity header followed by exact signed, length-prefixed rational limbs."""
    try:
        header = canonical_json([support_id, record['interval_id'], logical_cell_id, axis, end,
                                 record['start_time_s'], record['end_time_s'], max_leaves])
        digest = hashlib.sha256(len(header).to_bytes(8, 'big')+header)
        for value in (width, *omega, duration):
            for limb in (value.numerator, value.denominator):
                size = limb.bit_length()//8+1
                digest.update(size.to_bytes(8, 'big'))
                digest.update(int(limb).to_bytes(size, 'big', signed=True))
        return digest.digest()
    except (TypeError, ValueError, OverflowError):
        return None


def _replay_wall_prefix(arena, entry):
    zero_flux, payload, work, peak, settle = entry
    budget = arena.resource
    # Legacy work consumes bytes on the issuing budget even when the screen used separate units.
    standard = (type(budget) is WorkBudget and budget._scope is None and 'reserve' not in budget.__dict__
                and 'reserve_predicate_work' not in budget.__dict__)
    if standard and budget.max_predicate_work_units is None:
        fits = budget.available_bytes >= max(peak, 32*work)
    else:
        fits = standard and budget.available_bytes >= peak and budget._predicate_work.available_bytes >= work
    if not fits:
        settle(False)
        return None
    if peak:
        with budget.reserve(peak, category='i03-physical-volume'):
            pass
    if work:
        arena.work(work)
    settle(True)
    return zero_flux, None if payload is None else json.loads(payload)


def _wall_inputs(kept, logical_cell_id, budget, owner, support_id):
    # Layer and cell properties spend the constructor's budget. Never put these in the process-wide support memo.
    if owner is None or not owner._keep_faces or owner._budget is not budget:
        return (*_unpack_support_component(kept, logical_cell_id, budget), None)
    if owner._prepared is not None and owner._support_key[0] == support_id:
        owner._activate(support_id, owner._support_key[1])  # shed the entry if headroom has fallen
        if owner._prepared is not None:
            return kept[0], _find_component(kept[1], logical_cell_id), *owner._prepared
    record, component, layer, cell = _unpack_support_component(kept, logical_cell_id, budget)
    omega, duration = _load_vec(record['material_angular_velocity_rad_s']), W._decode(record['duration_s'])
    if owner._activate(support_id, duration):
        values = (layer.radius_m, layer.top_depth_m, layer.bottom_depth_m, *cell._geometry(), *omega, duration)
        if owner._admit(V._keep_bytes(values, 16)):
            owner._prepared = layer, cell, (omega, duration)
    return record, component, layer, cell, (omega, duration)


def _enclose_component_wall_resolved(support_id, record, component, layer, cell, logical_cell_id, axis, end, *,
                                   max_width_m3, max_leaves, budget, moment_polynomials=(),
                                   max_moment_widths=(), endpoint=None, normal_polynomial=None,
                                   moments_only=False, _funded=None, _screen_only=False, _box_owner=None,
                                   _motion=None, _carry_out=None, _screened=None, _return_record=False):
    static = 'current_geometry_id' in record
    if _GEOMETRY_PROGRESS is not None:
        _GEOMETRY_PROGRESS.start('wall', support_id, logical_cell_id, (axis, end))
    if static and endpoint is None:
        raise V.VolumeError('instantaneous component requires spatial endpoint evaluation')
    normal = None if normal_polynomial is None else _polynomials((normal_polynomial,))[0]
    polynomials, widths = _query_inputs(layer, cell, max_width_m3, max_leaves, moment_polynomials, max_moment_widths)
    if type(axis) is not int or axis not in (0, 1, 2) or type(end) is not int or end not in (0, 1):
        raise V.VolumeError('explicit Cartesian face axis/end required')
    omega, duration = ((_load_vec(record['material_angular_velocity_rad_s']), W._decode(record['duration_s']))
                       if _motion is None else _motion)
    face = W._face(cell, axis, end)
    if endpoint not in (None, 'start', 'end'):
        raise V.VolumeError('component moment endpoint must be start or end')
    if moments_only and (endpoint is None or not polynomials or normal is not None):
        raise V.VolumeError('moments-only query requires an endpoint and explicit moments, and takes no normal')
    eligible = endpoint is None and normal is None and not polynomials and not moments_only
    capture = _screen_only and eligible and _carry_out is not None
    resource = WorkBudget(budget.max_bytes, parent=budget) if capture else budget
    with B._Arena(resource) as arena:
        replay = None
        if eligible and not _screen_only and _screened is not None:
            key = _wall_verdict_key(support_id, record, logical_cell_id, axis, end, widths[0], max_leaves, omega, duration)
            entry = None if key is None else _screened(key)
            if entry is not None:
                replay = _replay_wall_prefix(arena, entry)
        if replay is not None:
            zero_flux, zero_wall = replay
        else:
            if capture:
                started = perf_counter()
            # A mask cannot change an identically zero physical normal field.
            # Prove this in the actual world-space face frame, before constructing
            # thousands of moving polygons for walls parallel to rigid motion.
            # Requested scalar moments still require their real masked geometry.
            with V._work((*omega, *(q for point in face[:4] for q in point)), arena.resource,
                         convert_values=False):
                if normal is None:
                    velocity = W._wall_velocities(face, omega)
                zero_flux = not polynomials and not (any(velocity) if normal is None else normal)
            zero_wall = None
            wall_cache = [None]
            if not zero_flux and endpoint is None and normal is None and not polynomials:
                # The full-time OUTER face contains every instantaneous material
                # face. Exact zero area of that superset proves zero flux without
                # constructing a time history of polygons. An undecided proof
                # leaves the existing numerical integrators and limits unchanged.
                zero_wall = _wall_outer_zero_measure(
                    record, component, layer, face, duration, arena,
                    _box_owner=_box_owner, wall_cache=wall_cache, support_id=support_id)
                if zero_wall is None:
                    # Outside the first proof: this may shed the kept polygons that one was using.
                    zero_wall = _wall_cone_zero_measure(
                        record, component, face, duration, arena,
                        _box_owner=_box_owner, support_id=support_id, logical_cell_id=logical_cell_id)
        if _screen_only and (not eligible or not zero_flux and zero_wall is None):
            # A scheduling screen never substitutes an approximate answer or
            # enters an expensive integrator. Other query types stay serial.
            return None
        if capture:
            elapsed = perf_counter()-started
            key = _wall_verdict_key(support_id, record, logical_cell_id, axis, end, widths[0], max_leaves, omega, duration)
            if key is not None:
                try:
                    payload = None if zero_wall is None else canonical_json(zero_wall)
                except (TypeError, ValueError, OverflowError):
                    pass
                else:
                    _carry_out.append((key, zero_flux, payload, arena.work_units, resource.peak_reserved_bytes, elapsed))
        if eligible and not zero_flux and zero_wall is None and _funded is not None:
            # Original input checks and the exact zero proofs stay in parent
            # order. Only the unchanged unresolved body may come from a live,
            # source-bound worker funded by this same resource owner.
            request = dict(schema=MEASURE_SCHEMA, kind='component-fixed-voxel-face',
                support_id=support_id, interval_id=record['interval_id'],
                logical_cell_id=logical_cell_id, axis=axis, end=end,
                start_time_s=record['start_time_s'], end_time_s=record['end_time_s'],
                max_width_m3=_qtext(widths[0]), max_leaves=max_leaves)
            funded = _funded(request, budget)
            if funded is not None:
                from atlas_tectonics.integration.parallel.results import adopt
                return adopt(DifferentialMeasure, funded, budget)
        if not zero_flux and zero_wall is None:
            pose_cache, pose = None, [False]
            def _chain_leaf(bounds, a, b, level, chain):
                weight = b-a
                if endpoint is not None:
                    a = b = Q(0) if endpoint == 'start' else duration
                    weight = Q(1)
                original = W._rectangle(bounds)
                posed = {name: (_constraint_boxes(record['constraints'][name], a, b, level, arena)
                               if pose_cache is None else pose_cache.boxes(record['constraints'][name], a, b, level, arena))
                          for name, _ in component['constraints']}
                if endpoint is not None:
                    pose[0] = any(lo != hi for box, _ in posed.values() for lo, hi in box)
                fast = (W._radial_planes, _boxed_constraint_line, W._line) == (
                    _ORIGINAL_RADIAL_PLANES, _ORIGINAL_BOXED_CONSTRAINT_LINE, W._CHAIN_REFERENCE[1])
                if fast:
                    extrema = _face_coordinate_extrema(face, bounds)
                    radial_pair = None
                    outer_lines = []
                shapes = []
                for inner in (True, False):
                    poly = original
                    for i, (name, sign) in enumerate(component['constraints']):
                        if not fast:
                            normal_box, offset = posed[name]
                            line = _boxed_constraint_line(face, bounds, normal_box, offset, sign, inner)
                        elif inner:
                            normal_box, offset = posed[name]
                            line, out_line = _boxed_constraint_lines(face, extrema, normal_box, offset, sign)
                            outer_lines.append(out_line)
                        elif i < len(outer_lines):
                            line = outer_lines[i]
                        else:
                            normal_box, offset = posed[name]
                            line = _boxed_constraint_lines(face, extrema, normal_box, offset, sign, False)
                        poly = chain.clip(poly, line)
                        if not poly:
                            break
                    if fast:
                        if radial_pair is None:
                            cached = wall_cache[0]
                            if cached is None:
                                dots = W._face_dots(face)
                                squares = (layer.bottom_radius_m**2, layer.top_radius_m**2)
                                cached = (dots, squares)
                                if _optional_keep(arena, V._keep_bytes((*dots, *squares), 3),
                                                  'differential-wall-radial-cache'):
                                    wall_cache[0] = cached
                            dots, squares = cached
                            radial_pair = W._radial_planes_pair(face, bounds, layer, dots, squares)
                        radial = radial_pair[0 if inner else 1]
                    else:
                        radial = W._radial_planes(face, bounds, layer, inner)
                    for line in radial:
                        poly = chain.clip(poly, line)
                    shapes.append(poly)
                result = []
                still = W._one_way(velocity, bounds) if normal is None else None
                for flow_sign in (-1, 1):
                    if normal is None:
                        if still[flow_sign]:
                            result.append((Q(0), Q(0)))
                            continue
                        linear = tuple(flow_sign*q for q in velocity)
                        result.append(tuple(chain.integral(poly if still[-flow_sign] else chain.clip(poly, linear), linear)*weight
                                            for poly in shapes))
                    else:
                        # A general native Q2 trace may change sign inside a leaf.
                        # The lower Jensen bound and interval upper bound enclose
                        # its actual positive part; subdivision resolves the zero
                        # curve without pretending the nine Gauss signs are exact.
                        if flow_sign < 0:
                            polynomial = {key: -q for key, q in normal.items()}
                            low, high = _polynomial_range(polynomial, bounds)
                            # The hull tightens the termwise enclosure at the zero curve.
                            hull = _bernstein_hull(polynomial, bounds)
                            low, high = max(low, hull[0]), min(high, hull[1])
                        else:
                            # Both exact range constructions commute with sign reversal.
                            polynomial = normal
                            low, high = -high, -low
                        arena.work(32*len(polynomial))
                        if high <= 0:
                            pair = (Q(0), Q(0))
                        elif low >= 0:
                            pair = tuple(_polynomial_integral(chain.exact(poly), polynomial, arena) for poly in shapes)
                        else:
                            pair = (max(Q(0), _polynomial_integral(chain.exact(shapes[0]), polynomial, arena)),
                                    high*chain.integral(shapes[1], (0, 0, 1)))
                        result.append(tuple(q*weight for q in pair))
                inner_area, outer_area = (chain.integral(poly, (0, 0, 1)) for poly in shapes)
                if inner_area > outer_area:
                    raise V.VolumeError('physical component enclosure lost containment')
                unknown = None
                for polynomial in polynomials:
                    known = _polynomial_integral(chain.exact(shapes[0]), polynomial, arena)
                    low, high = _polynomial_range(polynomial, bounds)
                    if unknown is None:
                        unknown = outer_area-inner_area
                    result.append(((known+min(Q(0), low)*unknown)*weight,
                                   (known+max(Q(0), high)*unknown)*weight))
                arena.work(128+64*len(posed))
                return tuple(result)
            def leaf(bounds, a, b, level):
                # One clip chain per leaf, chosen at its entry (opt-prep-gmp-chain-r1 s3-s4).
                with W._chain(arena) as chain:
                    return _chain_leaf(bounds, a, b, level, chain)
        temporal, native_integral = None, None
        native_method, native_certificate = None, None
        try:
            if not zero_flux and zero_wall is None and endpoint is None and normal is not None:
                from . import masked_native as NM
                native_integral = NM.integrate(record, component, layer, face, normal, polynomials,
                    widths, duration, max_leaves=max_leaves, arena=arena)
                native_method = NM.METHOD
                if native_integral is None:
                    near_signed = NM.integrate_near_signed(record, component, layer, face, normal, polynomials,
                        widths, duration, fallback=leaf, max_leaves=max_leaves, arena=arena)
                    if near_signed is not None:
                        native_integral, native_certificate = near_signed[:3], near_signed[3]
                        native_method = NM.SIGNED_METHOD
                if native_integral is None:
                    complement = NM.integrate_signed_complement(record, component, layer, face, normal, polynomials,
                        widths, duration, fallback=leaf, max_leaves=max_leaves, arena=arena)
                    if complement is not None:
                        native_integral, native_certificate = complement[:3], complement[3]
                        native_method = NM.COMPLEMENT_METHOD
                if native_integral is None:
                    from . import masked_partition as MP
                    pose_cache = MP._PoseCache(arena)
                    partitioned = MP.integrate(record, component, layer, face, normal, polynomials,
                        widths, duration, fallback=leaf, max_leaves=max_leaves, arena=arena,_pose_cache=pose_cache)
                    if partitioned is not None:
                        native_integral, native_certificate = partitioned[:3], partitioned[3]
                        native_method = MP.METHOD
            if not zero_flux and zero_wall is None and endpoint is None and normal is None:
                from . import moving_face_moments as TM
                temporal = TM.integrate(record, component, layer, face, omega, polynomials,
                    widths, duration, fallback=leaf, max_leaves=max_leaves, arena=arena)
            reposed = None
            if zero_flux or zero_wall is not None:
                values, leaves, met = ((Q(0), Q(0)), (Q(0), Q(0))), 1, True
            elif native_integral is not None:
                values, leaves, met = native_integral
            elif temporal is None:
                root, judged = leaf, widths
                if endpoint is not None:
                    # One root evaluation serves the finer pose and the refinement.
                    # A moments-only query is judged on its moments alone; the
                    # leaf still evaluates the rates, so its work is unchanged.
                    start, first = (face[4], Q(0), Q(1), 0), leaf(face[4], Q(0), Q(1), 0)
                    cut = (lambda pairs: pairs[2:]) if moments_only else (lambda pairs: pairs)
                    judged, first = cut(widths), cut(first)
                    single = lambda box, a, b, level: cut(leaf(box, a, b, level))
                    root = lambda box, a, b, level: first if (box, a, b, level) == start else single(box, a, b, level)
                    if pose[0]:
                        reposed = _finer_static_pose(first, single, face[4], Q(1), judged, max_leaves, arena)
                if reposed is not None:
                    values, leaves, met = reposed[0], reposed[1], True
                else:
                    values, leaves, met = _refine(root, face[4], duration if endpoint is None else Q(1),
                                                  judged, max_leaves, arena, spatial_only=endpoint is not None)
                if moments_only:
                    values = ((Q(0), Q(0)), (Q(0), Q(0)), *values)
            else:
                values, leaves, met = temporal
        except Exception as error:
            query = dict(logical_cell_id=logical_cell_id, axis=axis, end=end, endpoint=endpoint,
                moment_polynomials=[[[i, j, _qtext(q)] for (i, j), q in sorted(p.items())] for p in polynomials],
                max_moment_widths=list(map(_qtext, widths[2:])),
                max_width_m3=_qtext(widths[0]), max_leaves=max_leaves, moments_only=moments_only)
            if normal is not None:
                query['normal_polynomial'] = [[i, j, _qtext(q)] for (i, j), q in sorted(normal.items())]
            # R-1 (N-14): `record` is the shared held decode; the payload only reads it, no copy is taken.
            error.component_moment_failure = _wall_failure_payload(record, query, budget, error,
                budget_scope='component arena still live; failed integration scratch has unwound')
            raise
        values = tuple(map(W._outward_own, values, widths))
        # An unmet wall leaves in an error, so it always gets rows of its own.
        known_id, known_face = (_box_owner._wall_cached(cell, axis, end)
                                if met and _box_owner is not None and _box_owner._keep_faces else (None, None))
        result = dict(schema=MEASURE_SCHEMA, kind='component-fixed-voxel-face', support_id=support_id,
            interval_id=record['interval_id'], logical_cell_id=logical_cell_id, axis=axis, end=end,
            physical_cell_id=known_id or cell.cell_id, start_time_s=record['start_time_s'], end_time_s=record['end_time_s'],
            inward_volume_bounds_m3=[_qtext(q) for q in values[0]], outward_volume_bounds_m3=[_qtext(q) for q in values[1]],
            face=known_face or dict(origin_m=_store_vec(face[0]), tangent_u=_store_vec(face[1]), tangent_v=_store_vec(face[2]),
                outward_normal=_store_vec(face[3]), coordinate_bounds_m=[list(map(_qtext, b)) for b in face[4]],
                area_jacobian=_qtext(Q(1))),
            moment_polynomials=[[[i, j, _qtext(q)] for (i, j), q in sorted(poly.items())] for poly in polynomials],
            moment_bounds=[list(map(_qtext, pair)) for pair in values[2:]], max_widths=list(map(_qtext, widths)),
            max_width_m3=_qtext(widths[0]), max_leaves=max_leaves, leaves=leaves, met=met, work_units=arena.work_units,
            moment_time_measure='integrated over the complete physical interval')
        if zero_flux:
            result['exact_zero_normal_flux'] = (
                'all three exact world-space rigid normal coefficients vanish' if normal is None else
                'every coefficient of the explicitly supplied normal polynomial vanishes')
        if zero_wall is not None:
            result['exact_zero_wall_measure'] = zero_wall
        if temporal is not None:
            result['temporal_integration'] = dict(method='fixed-topology-interval-Taylor',
                order=TM.ORDER, decimal_precision=80,
                endpoint_topology='exact same-sign Taylor prefix plus enclosed remainder, or closed one-sign bound with strict monotonicity; departure sign only on a nondegenerate open interval',
                    edge_intersection='exact whole-jet-zero endpoint reused; exact homogeneous origin with strict opposite crossing signs; retained common edge with closed nonzero determinant, or exact half-angle/certified endpoint-series cancellation with closed nonzero reduced denominator; otherwise interpolation/fallback',
                    radial_zero_rule='actual homogeneous halfspace cone with certified nonzero whole-time determinant; fixed-plane section or actual rectangle-capped cone strictly inside inner sphere',
                unresolved_topology='original geometric enclosure, same leaf limit')
        if native_integral is not None:
            result['native_mask_integration'] = dict(method=native_method)
            if native_certificate is not None:
                result['native_mask_integration']['signed_moment_certificate'] = native_certificate
        if normal is not None:
            result['normal_polynomial'] = [[i, j, _qtext(q)] for (i, j), q in sorted(normal.items())]
            result['normal_trace_authority'] = 'exact supplied polynomial; caller must bind to actual issued native flow'
        if endpoint is not None:
            result.update(kind='component-instantaneous-voxel-face', endpoint=endpoint,
                evaluation_time_s=record[endpoint+'_time_s'], moment_time_measure='spatial only; no interval division')
            result['inward_volume_rate_bounds_m3_s'] = result.pop('inward_volume_bounds_m3')
            result['outward_volume_rate_bounds_m3_s'] = result.pop('outward_volume_bounds_m3')
            if reposed is not None:
                result['static_pose'] = dict(level=reposed[2], levels=[0, *STATIC_POSE_LEVELS[:reposed[1]-1]],
                    rule='undivided face posed again at finer rational precision; enclosures intersected')
        if static:
            result.update(current_geometry_id=record['current_geometry_id'], network_id=record['network_id'])
            if normal is None:
                result.pop('inward_volume_rate_bounds_m3_s')
                result.pop('outward_volume_rate_bounds_m3_s')
                result['physical_velocity'] = 'not supplied, not inferred'
        elif moments_only:
            # A static support's record already carries no rate and says so;
            # it is issued exactly as before. An interval support's spatial
            # query records that no rate criterion was requested.
            result.pop('inward_volume_rate_bounds_m3_s')
            result.pop('outward_volume_rate_bounds_m3_s')
            result['query'] = 'spatial moments only; no rate acceptance criterion requested'
    if _GEOMETRY_PROGRESS is not None:
        _GEOMETRY_PROGRESS.end(result)
    if _return_record:
        # The caller keeps this row as its own: the id _issue would give it, and no shared time pair of the held decode.
        for key in ('start_time_s', 'end_time_s', 'evaluation_time_s'):
            if key in result:
                result[key] = list(result[key])
        body = _without(result, DifferentialMeasure._EFFORT[1])
        if eligible:
            # Fixed interval flux rows contain no code fields. Reuse the full row width for ALE retention.
            from atlas_tectonics.integration.coupling.regional_inventory import _width
            width = _width(result)
            if _box_owner is not None:
                _box_owner.row_width = width
            with budget.try_reserve(_restore_scratch(widest=width), category='differential-effort-encoding') as funded:
                if funded:
                    return json_sha256(body), result
            return _record_hash(body), result
        return _record_hash(content_record(body)), result
    return _issue(DifferentialMeasure, result, budget)


def enclose_component_wall(support, logical_cell_id, axis, end, *, max_width_m3, max_leaves, budget,
                           moment_polynomials=(), max_moment_widths=(), endpoint=None,
                           normal_polynomial=None, moments_only=False, _funded=None, _screen_only=False,
                           _box_owner=None, _screened=None, _return_record=False):
    """True component-masked Cartesian flux and separately bounded moments.

    The chart is identical to the whole-owner face API. With ``endpoint`` the
    moments are SPATIAL and the velocity integral is a rate; otherwise all
    quantities are integrated over the complete actual interval. This is the
    mask needed for componentwise work-conjugate native trace constraints.
    With ``moments_only`` (endpoint queries) the query is judged on its
    moments alone, as the whole-owner face API does when no rate width is
    requested: the leaf still evaluates the rates, so the work and every
    other field are those of the full query, and the record carries no rate.
    """
    record, component, layer, cell, motion = _wall_inputs(
        _support_kept(support), logical_cell_id, budget, _box_owner, support.support_id)
    return _enclose_component_wall_resolved(
        support.support_id, record, component, layer, cell, logical_cell_id, axis, end,
        max_width_m3=max_width_m3, max_leaves=max_leaves, budget=budget, _motion=motion,
        moment_polynomials=moment_polynomials, max_moment_widths=max_moment_widths,
        endpoint=endpoint, normal_polynomial=normal_polynomial,
        moments_only=moments_only, _funded=_funded, _screen_only=_screen_only, _box_owner=_box_owner, _screened=_screened,
        **({'_return_record': True} if _return_record else {}))


def _enclose_v2_kept_wall(support, v2_key, admit, logical_cell_id, axis, end, *, max_width_m3, max_leaves, budget,
                          moment_polynomials=(), max_moment_widths=(), endpoint=None,
                          normal_polynomial=None, moments_only=False, _funded=None, _screen_only=False,
                          _box_owner=None, _screened=None, _return_record=False):
    """Bypass stream materialisation for a proven in-memory PartitionV2 handle whose decode is held."""
    kept = _kept_support_by_key(v2_key)
    if kept is None:
        return None
    with admit():
        record, component, layer, cell, motion = _wall_inputs(kept, logical_cell_id, budget, _box_owner, support.support_id)
        return _enclose_component_wall_resolved(
            support.support_id, record, component, layer, cell, logical_cell_id, axis, end,
            max_width_m3=max_width_m3, max_leaves=max_leaves, budget=budget, _motion=motion,
            moment_polynomials=moment_polynomials, max_moment_widths=max_moment_widths,
            endpoint=endpoint, normal_polynomial=normal_polynomial,
            moments_only=moments_only, _funded=_funded, _screen_only=_screen_only, _box_owner=_box_owner, _screened=_screened,
            **({'_return_record': True} if _return_record else {}))


def _moving_interface_leaf(layer, voxel, first, second, outward_sign, omega, constraints,
                            literals, bounds, t0, t1, level, arena, *,
                            root_posed_rays=None, root_ray_charges=(), _voxel_planes=None):
    # One clip chain per leaf, chosen at its entry (opt-prep-gmp-chain s3-s4).
    with W._chain(arena) as chain:
        return _moving_interface_chain_leaf(layer, voxel, first, second, outward_sign, omega, constraints,
                                            literals, bounds, t0, t1, level, arena, chain,
                                            root_posed_rays=root_posed_rays,
                                            root_ray_charges=root_ray_charges, _voxel_planes=_voxel_planes)


def _moving_interface_chain_leaf(layer, voxel, first, second, outward_sign, omega, constraints,
                                 literals, bounds, t0, t1, level, arena, chain, *,
                                 root_posed_rays=None, root_ray_charges=(), _voxel_planes=None):
    if root_posed_rays is not None:
        _replay(arena, root_ray_charges)
        posed_rays = root_posed_rays
    else:
        posed_rays = tuple(_ray_box(_load_vec(ray['direction']), _load_vec(ray['angular_velocity_rad_s']),
                                   t0, t1, level, arena, _history(ray.get('prior_rotations', ()))) for ray in (first, second))
    (a, ea, ia), (b, eb, ib) = posed_rays
    area_interval = _cross_bounds(ia, ib)
    relative = tuple(tuple(p-q for p, q in zip(omega, _load_vec(ray['angular_velocity_rad_s']))) for ray in (first, second))
    coefficients = []
    for w, box in zip(relative, (ia, ib)):
        velocity = _wp23_cross_fixed(w, box)
        pair = _dot_bounds(velocity, area_interval)
        coefficients.append(tuple(outward_sign*q for q in pair) if outward_sign > 0 else tuple(outward_sign*q for q in reversed(pair)))
    face = ((Q(0),)*3, a, b, O._cross(a, b), bounds)
    original = W._rectangle(bounds)
    vertices = tuple(W._point(face, p) for p in original)
    absolute = sum(max(abs(p[j]) for p in vertices) for j in range(3))
    position_error = bounds[0][1]*ea+bounds[1][1]*eb
    radial_error = 2*absolute*position_error+position_error**2
    posed = {name: _constraint_pose(constraints[name], t0, t1, level, arena) for name, _ in literals}
    # Both flow signs use the same ordered halfspaces. Only the initial velocity cut changes.
    fast = W._line is W._CHAIN_REFERENCE[1]
    lines = ([], []) if fast else ([],)

    def add_line(normal, offset, error):
        if not fast:
            lines[0].append((normal, offset, error))
            return
        line = W._line(face, normal, offset)
        u, v, c = line
        lines[0].append((u, v, c-error) if error else line)
        lines[1].append((u, v, c+error) if error else line)

    for name, sign in literals:
        normal, error, offset = posed[name]
        total_error = error*absolute+position_error*sum(map(abs, normal))+error*position_error
        add_line(tuple(sign*q for q in normal), sign*offset, total_error)
    for plane in O._box_planes(voxel) if _voxel_planes is None else _voxel_planes:
        normal = tuple(-q for q in plane[:3])
        add_line(normal, -plane[3], position_error*sum(map(abs, normal)))
    radial = None
    result = []
    # Only the private starting rectangle repeats across all four clips.
    original_widths = []
    for flow_sign in (-1, 1):
        values = []
        pair = coefficients if flow_sign > 0 else tuple((-hi, -lo) for lo, hi in coefficients)
        for index in (0, 1):
            linear = (pair[0][index], pair[1][index], Q(0))
            poly = chain.clip(original, linear, width_cache=original_widths)
            if fast:
                for line in lines[index]:
                    poly = chain.clip(poly, line)
                if radial is None:
                    radial = _quadratic_radial_planes(face, bounds, layer, padding=radial_error, vertices=vertices)
                planes = radial[index]
            else:
                side = 1 if index == 0 else -1
                for normal, offset, error in lines[0]:
                    poly = chain.clip(poly, W._line(face, normal, offset+side*error))
                planes = _quadratic_radial_planes(face, bounds, layer, index == 0, radial_error, vertices=vertices)
            for line in planes:
                poly = chain.clip(poly, line)
            values.append(chain.integral(poly, linear)*(t1-t0))
        result.append(tuple(values))
    arena.work(256+64*len(posed))
    return tuple(result)


# Complementary moving cuts are described in tectonics/docs/how-it-works/06-physical-integration.md.
def _cp_identity(constraint):
    """(identity, orientation) of a snapshot-rotated fan edge, or None.

    Equal identities: the same record apart from the order of the two inner rays.
    """
    if type(constraint) is not dict or constraint.get('kind') != 'snapshot-rotated':
        return None
    inner = constraint.get('constraint')
    if type(inner) is not dict or inner.get('kind') != 'moving-ray-edge':
        return None
    rays = inner.get('rays')
    if type(rays) is not list or len(rays) != 2:
        return None
    forward, reverse = canonical_json(rays), canonical_json([rays[1], rays[0]])
    if forward == reverse:
        return None
    rest = canonical_json(dict((k, v) for k, v in constraint.items() if k != 'constraint'))
    inner_rest = canonical_json(dict((k, v) for k, v in inner.items() if k != 'rays'))
    return (rest, inner_rest, min(forward, reverse)), (1 if forward < reverse else -1)


def _cp_ray(ray):
    return (_load_vec(ray['direction']), _load_vec(ray['angular_velocity_rad_s']),
            tuple(w for w, _ in _history(ray.get('prior_rotations', ()))))


def _cp_dot(a, b):
    return sum(x*y for x, y in zip(a, b, strict=True))


def _cp_prove(interface, cut, duration):
    """Conditions C2-C4 of the transform's proof, exactly; a certificate dict or None."""
    plane = _load_vec(cut['angular_velocity_rad_s'])
    inner = tuple(_cp_ray(ray) for ray in cut['constraint']['rays'])
    rays = tuple(_cp_ray(ray) for ray in interface['rays'])
    vectors = (plane, *(v for d, w, prior in inner+rays for v in (w, *prior)))
    axis = next((v for v in vectors if any(v)), None)
    if axis is None or any(any(O._cross(axis, v)) for v in vectors):
        return None
    (d1, _, _), (d2, _, _) = inner
    a1, a2 = _cp_dot(d1, axis), _cp_dot(d2, axis)
    left, right = a1*a1*_cp_dot(d2, d2), a2*a2*_cp_dot(d1, d1)
    if left == right or not (a1 or a2):
        return None
    for index, (d, w, _) in enumerate(rays):
        transverse = O._cross(d, axis)
        if w == plane or not any(transverse):
            continue
        return dict(method='exact-complementary-moving-cuts-coaxial-transverse-generator',
            open_interval='0 <= t <= duration; the finitely many instants where the generator meets '
                          'the cut plane have zero time measure',
            axis=_store_vec(axis), cut_snapshot_rate_rad_s=_store_vec(plane),
            cut_ray_axis_components=[_qtext(a1), _qtext(a2)],
            cut_ray_parallel_test=[_qtext(left), _qtext(right)],
            interface_generator=index, generator_rate_rad_s=_store_vec(w),
            generator_cross_axis=_store_vec(transverse), duration_s=_qtext(duration),
            area_rule='complementary signed copies of one moving plane hold the face in that plane; '
                      'a coaxial generator with a different rate and a nonzero transverse part leaves it '
                      'except at finitely many instants, so the face is at most a line almost everywhere')
    return None


def _complementary_cut_certificate(constraint, constraints, literals, duration):
    """Certificate for the face of ``constraint`` clipped by ``literals``, or None (no change)."""
    if (type(constraint) is not dict or constraint.get('kind') != 'moving-ray-edge'
            or len(constraint.get('rays', ())) != 2 or not duration > 0):
        return None
    seen = {}
    for name, s in literals:
        if s not in (-1, 1):
            continue
        item = constraints.get(name)
        found = _cp_identity(item)
        if found is None:
            continue
        identity, orientation = found
        for other_name, other_s, other_side in seen.get(identity, ()):
            if other_side == -s*orientation:
                proof = _cp_prove(constraint, item, duration)
                if proof is not None:
                    return dict(proof, constraint_names=[other_name, name], halfspace_signs=[other_s, s])
        seen.setdefault(identity, []).append((name, s, s*orientation))
    return None


def interface_request(support_id, interval_id, start_time_s, end_time_s, logical_cell_id, constraint_name,
                      other_support_id, other_logical_cell_id, width_text, max_leaves):
    """The one request a moving-interface measure is dispatched, answered and claimed under."""
    return dict(schema=MEASURE_SCHEMA, kind='component-moving-radial-interface',
        support_id=support_id, interval_id=interval_id,
        logical_cell_id=logical_cell_id, constraint_name=constraint_name,
        other_support_id=other_support_id, other_logical_cell_id=other_logical_cell_id,
        start_time_s=start_time_s, end_time_s=end_time_s,
        max_width_m3=width_text, max_leaves=max_leaves)


def enclose_component_interface(support, logical_cell_id, constraint_name, *,
                                 other_support=None, other_logical_cell_id=None,
                                 max_width_m3, max_leaves, budget, _funded=None, _screen_only=False,
                                 _checkpoint=None):
    """Relative material flux through an actual moving radial component face.

    The face may be an artificial fan separator: its speed is NOT assumed to
    equal material speed. If a neighbour is supplied, the face is clipped to
    both physical components and one paired geometric receipt is issued.
    Radial shell surfaces and rigid material-cone faces have exactly zero
    relative normal flux. Fixed excluded-box walls use their own FV coupling,
    not an invented rigid basal boundary condition.
    """
    kept = _support_kept(support)
    record, component, layer, cell = _unpack_support_component(kept, logical_cell_id, budget)
    _, widths = _query_inputs(layer, cell, max_width_m3, max_leaves, (), ())
    sign = next((s for name, s in component['constraints'] if name == constraint_name), None)
    if _GEOMETRY_PROGRESS is not None:
        _GEOMETRY_PROGRESS.start('interface', support.support_id, logical_cell_id, constraint_name,
                                 other=other_logical_cell_id)
    if sign is None:
        raise V.VolumeError('component does not use this interface')
    constraint = record['constraints'][constraint_name]
    omega = _load_vec(record['material_angular_velocity_rad_s'])
    duration = W._decode(record['duration_s'])
    constraints = dict(record['constraints'])
    literals = tuple((name, s) for name, s in component['constraints'] if name != constraint_name)
    other_id = None
    if other_support is not None:
        other_kept = kept if other_support is support else _support_kept(other_support)
        if other_kept is kept and other_support.support_id == support.support_id:
            # The same held decode: its interval, plate, layer and voxel are this support's, already unpacked.
            other = record
            try:
                other_component = kept[1].get(other_logical_cell_id)
            except TypeError:
                other_component = None
        else:
            other, other_component, other_layer, other_cell = _unpack_support_component(
                other_kept, other_logical_cell_id, budget)
            if (other['interval_id'] != record['interval_id'] or other['plate_id'] != record['plate_id'] or
                    other_layer.layer_id != layer.layer_id or other_cell.cell_id != cell.cell_id):
                raise V.VolumeError('paired moving faces must share actual interval, plate, layer and voxel')
        other_id = other_support.support_id
        matched = False
        left_set = False
        for name, s in other_component['constraints']:
            item = other['constraints'][name]
            # Same/reversed ray paths name the identical physical moving plane.
            if not left_set:
                left = _support_plane(support.support_id, constraint_name, constraint)
                left_set = True
            right = _support_plane(other_id, name, item)
            equivalent = left is not None and right is not None and left[0] == right[0]
            same = item == constraint or equivalent and cast(tuple, left)[1] == cast(tuple, right)[1]
            reverse = equivalent and cast(tuple, left)[1] != cast(tuple, right)[1]
            if same or reverse:
                if s*(1 if same else -1) != -sign:
                    raise V.VolumeError('paired components do not use opposite sides of the physical plane')
                matched = True
                continue
            key = 'neighbour:'+name
            constraints[key] = item
            literals += ((key, s),)
        if not matched:
            raise V.VolumeError('paired components have no identical opposite physical interface')
    # A live parent-owned dispatch may supply the unchanged body's result HERE,
    # after every prefix check and admission above, for a caller that has not
    # already asked. The compact route (partition_routing_patch.interface) asks
    # once before decoding and, unanswered, passes no _funded: a request is
    # claimed once. Optional failure/absence runs the original body below.
    # A store of completed measures is asked first, under the same request. Its caller saves a completed miss.
    if _screen_only:
        _checkpoint = None
    if _funded is not None or _checkpoint is not None:
        request = interface_request(support.support_id, record['interval_id'], record['start_time_s'],
            record['end_time_s'], logical_cell_id, constraint_name, other_id, other_logical_cell_id,
            _qtext(widths[0]), max_leaves)
        if _checkpoint is not None:
            saved = _checkpoint.interface_before(support, other_support, request, budget)
            if saved is not None:
                return saved
        funded = None if _funded is None else _funded(request, budget)
        if funded is not None:
            from atlas_tectonics.integration.parallel.results import adopt
            return adopt(DifferentialMeasure, funded, budget)
    with B._Arena(budget) as arena:
        from . import interface_exclusion as IE
        interface_moments = None
        material_plane = _material_plane(constraint, omega)
        rigid_fan = constraint['kind'] == 'moving-ray-edge' and all(
            _load_vec(ray['angular_velocity_rad_s']) == omega for ray in constraint['rays'])
        # The voxel clips this face as well; only its walls through the sphere
        # centre are homogeneous halfspaces of the same positive ray cone.
        exclusion = None
        if not material_plane and not rigid_fan:
            planes = O._box_planes(cell)
            walls = tuple(('fixed-voxel-wall:%d:%d' % (index//2, 1-index % 2), tuple(Q(-q) for q in plane[:3]))
                          for index, plane in enumerate(planes) if not plane[3])
            exclusion = IE.zero_area(constraint, constraints, literals, duration, arena, fixed=walls)
        if exclusion is None and not material_plane and not rigid_fan:
            exclusion = IE.radial_cap_zero_area(constraint, layer, cell, duration, arena, planes=planes)
        if exclusion is not None:
            values, leaves, met = ((Q(0), Q(0)), (Q(0), Q(0))), 1, True
            rule = ('exact-zero-area-from-actual-voxel-radial-cap'
                    if exclusion['method'] == 'exact-voxel-cap-inside-inner-radius' else
                    'exact-zero-area-from-actual-halfspace-pair' if 'constraint_names' in exclusion else
                    'exact-zero-area-from-actual-fixed-voxel-wall' if 'halfspace_kind' in exclusion else
                    'exact-zero-area-from-actual-moving-halfspace')
        elif material_plane:
            values, leaves, met = ((Q(0), Q(0)), (Q(0), Q(0))), 1, True
            rule = 'exact-zero-relative-flux-on-material-transported-plane'
        elif constraint['kind'] == 'moving-ray-edge':
            first, second = constraint['rays']
            if rigid_fan:
                values, leaves, met = ((Q(0), Q(0)), (Q(0), Q(0))), 1, True
                rule = 'exact-zero-relative-flux-on-rigid-material-fan-edge'
            else:
                if _screen_only:
                    # Optional scheduling probe: exact shortcuts above did
                    # not decide this contact. No approximation is returned.
                    return None
                root_ray_charges = W._Charges(arena)
                directions = tuple(_load_vec(ray['direction']) for ray in (first, second))
                omegas = tuple(_load_vec(ray['angular_velocity_rad_s']) for ray in (first, second))
                histories = tuple(_history(ray.get('prior_rotations', ())) for ray in (first, second))
                a_full, b_full = tuple(_ray_box(direction, rate, Q(0), duration, 0, root_ray_charges, history)
                    for direction, rate, history in zip(directions, omegas, histories, strict=True))
                (a, ea, ia), (b, eb, ib) = a_full, b_full
                root_posed_rays = (a_full, b_full)
                root_ray_counts = tuple(root_ray_charges.counts)
                normal = O._cross(a, b)
                error = ea*sum(map(abs, b))+eb*sum(map(abs, a))+ea*eb
                lower = max((abs(q)-error for q in normal), default=Q(0))
                if lower <= 0:
                    raise V.VolumeError('moving face needs a finer time bracket to certify a finite radial parameter chart')
                exclusion = IE.offset_wall_zero_area(*directions, layer, cell, ia, ib, duration, arena, planes)
                if exclusion is not None:
                    values, leaves, met = ((Q(0), Q(0)), (Q(0), Q(0))), 1, True
                    rule = 'exact-zero-area-from-actual-offset-voxel-wall'
                else:
                    from atlas_tectonics.integration.coupling.regional_inventory import _width
                    size = 8192+32*_width((constraint, [constraints.get(name) for name, _ in literals]))
                    with arena.resource.reserve(size, category='interface-exclusion-paths'):
                        exclusion = _complementary_cut_certificate(constraint, constraints, literals, duration)
                    if exclusion is not None:
                        with V._work((duration, *(W._decode(q) for q in exclusion['cut_ray_parallel_test'])),
                                     arena.resource, convert_values=False):
                            arena.work(256)
                        values, leaves, met = ((Q(0), Q(0)), (Q(0), Q(0))), 1, True
                        rule = 'exact-zero-area-from-complementary-moving-cuts'
                    else:
                        # Euclidean norm is preserved for each exact ray. Its L1 norm
                        # is bounded by 3 times the original L1 norm, without sqrt.
                        bounds = ((Q(0), 3*layer.top_radius_m*sum(map(abs, directions[1]))/lower),
                                  (Q(0), 3*layer.top_radius_m*sum(map(abs, directions[0]))/lower))
                        from . import moving_interface_moments as IM
                        # Equal actual literals are one physical cut, as in IM.integrate: a boundary both sides
                        # share is clipped once by the geometric leaf. Everything else keeps the full list.
                        leaf_literals = []
                        for name, s in literals:
                            if not any(s == t and constraints[name] == constraints[kept] for kept, t in leaf_literals):
                                leaf_literals.append((name, s))
                        root_key = (bounds, Q(0), duration, 0)
                        root_leaf_memo = None
                        def physical_leaf(box, t0, t1, level):
                            nonlocal root_leaf_memo
                            is_root = (box, t0, t1, level) == root_key
                            if is_root and root_leaf_memo is not None:
                                result, charges = root_leaf_memo
                                _replay(arena, charges)
                                return result
                            target_arena = W._Charges(arena) if is_root else arena
                            result = _moving_interface_leaf(
                                layer, cell, first, second, -sign, omega, constraints, leaf_literals,
                                box, t0, t1, level, target_arena,
                                root_posed_rays=root_posed_rays if is_root else None,
                                root_ray_charges=root_ray_counts if is_root else (), _voxel_planes=planes)
                            if is_root:
                                root_leaf_memo = (result, tuple(target_arena.counts))
                            return result
                        # The Taylor route encloses the SAME physical face. An
                        # unresolved result does not replace the original adaptive
                        # geometric integrator or borrow any of its width allowance.
                        attempt = IM.integrate(layer=layer, cell=cell, first=first, second=second,
                            outward_sign=-sign, omega=omega, constraints=constraints, literals=literals,
                            duration=duration, widths=widths, max_leaves=max_leaves,
                            fallback=lambda t0,t1,level: physical_leaf(bounds,t0,t1,level),
                            arena=arena, _voxel_planes=planes,
                            _decoded_rays=tuple(zip(directions, omegas, histories, strict=True)))
                        if attempt[2]:
                            values, leaves, met = attempt
                        else:
                            values, leaves, met = _refine(
                                physical_leaf, bounds, duration, widths, max_leaves, arena)
                        interface_moments = dict(order=IM.ORDER,
                            method='moving-orthonormal-chart-annular-first-moments-certified-time-Taylor',
                            attempt_leaves=attempt[1], attempt_met=attempt[2],
                            unresolved='original physical geometric kernel and original limits')
                        rule = 'material-velocity-minus-actual-two-ray-face-velocity'
        else:
            raise V.VolumeError('fixed reservoir/native box interface needs its actual supplied FV flow, not rigid continuation')
        values = tuple(map(W._outward_own, values, widths))
        result = dict(schema=MEASURE_SCHEMA, kind='component-moving-radial-interface', support_id=support.support_id,
            interval_id=record['interval_id'], logical_cell_id=logical_cell_id, constraint_name=constraint_name,
            other_support_id=other_id, other_logical_cell_id=other_logical_cell_id,
            start_time_s=record['start_time_s'], end_time_s=record['end_time_s'],
            inward_volume_bounds_m3=[_qtext(q) for q in values[0]], outward_volume_bounds_m3=[_qtext(q) for q in values[1]],
            max_width_m3=_qtext(widths[0]), max_leaves=max_leaves, leaves=leaves, met=met,
            rule=rule, work_units=arena.work_units)
        if exclusion is not None:
            result['zero_area_certificate'] = exclusion
        if interface_moments is not None:
            result['moving_interface_moments'] = interface_moments
    if _GEOMETRY_PROGRESS is not None:
        _GEOMETRY_PROGRESS.end(result)
    return _issue(DifferentialMeasure, result, budget)


def _close_dual_differential_record(record, start_volumes_m3, material_quadrature_m3,
                                    stock_record, budget, geometry_volume_errors, physical_surfaces=None):
    """Select G0/G1/streams inside physical bounds independently of carried B.

    This private arithmetic seam issues nothing. Original endpoint and face
    bounds remain intact; only start geometry intersects retained true-minus-G
    errors. Finite geometric capacity constrains the same circulation.
    """
    from . import dual_geometry as D
    physical = {r['cell_id'] for r in record['cells'] if r['kind'] != 'algebraic-port'}
    exchanges = record.get('finite_exchange_intervals', [])
    required = {'stock_id', 'physical_cell_id', 'direction', 'face_id',
                'volume_bounds_m3', 'physical_certificate_id', 'stock_lineage'}
    for row in exchanges:
        if (type(row) is not dict or set(row) != required or
                type(row['physical_certificate_id']) is not str or not row['physical_certificate_id']):
            raise V.VolumeError('complete issued finite exchange geometry and lineage required')
    finite_measures = {}
    for row in stock_record['stocks']:
        finite_measures[row['stock_id']] = dict(geometric_start_m3=W._decode(row['volume_m3']),
            material_quadrature_m3=W._decode(row['exact']['material_quadrature_m3']))
    preferred = dict(start_volumes_m3)
    preferred.update({'finite-stock:'+key: values['geometric_start_m3']
                      for key, values in finite_measures.items()})
    try:
        augmented, _ = D.physical_record(record, material_quadrature_m3, geometry_volume_errors,
            stock_record, geometric_starts=start_volumes_m3, finite_measures=finite_measures)
        for row in augmented['cells']:
            low, high = map(W._decode, row['start_volume_bounds_m3'])
            if low != high and row['cell_id'] in preferred:
                # Rounded down, so a cell that could empty still can. A start too small for that is kept.
                value, step = Q(preferred[row['cell_id']]), W._own_step(low, high)
                if value >= step*2**64:
                    preferred[row['cell_id']] = value//step*step
        closed = D.select_geometry(augmented, budget=budget, preferred_starts=preferred,
                                   physical_surfaces=physical_surfaces)
    except V.VolumeError:
        raise
    except ValueError as error:
        raise V.VolumeError(str(error)) from error
    originals = {r['cell_id']: r for r in record['cells']}
    errors = {}
    for row in closed['cells']+closed['inactive_zero_measure_cells']:
        key = row['cell_id']
        if key not in physical:
            continue
        selected = W._decode(row['start_volume_m3'])
        low, high = map(W._decode, row['start_volume_bounds_m3'])
        errors[key] = [low-selected, high-selected]
        row['admissible_start_volume_bounds_m3'] = row['start_volume_bounds_m3']
        row['start_volume_bounds_m3'] = originals[key]['start_volume_bounds_m3']
        row['true_start_volume_bounds_m3'] = originals[key]['start_volume_bounds_m3']
        row['true_end_volume_bounds_m3'] = originals[key]['end_volume_bounds_m3']
        row['carried_start_geometry_volume_m3'] = _qtext(Q(start_volumes_m3[key]))
        row['geometric_rebase_m3'] = _qtext(selected-Q(start_volumes_m3[key]))
        row['start_geometry_volume_error_m3'] = list(map(_qtext, errors[key]))
    ports = {r['cell_id']: r['collar_cell_id'] for r in record['cells'] if r['kind'] == 'algebraic-port'}
    for face in closed['selected_face_representatives']:
        if face.get('partition_total'):
            continue
        selected = W._decode(face['volume_m3'])
        low, high = (v-selected for v in map(W._decode, face['volume_bounds_m3']))
        donor, receiver = ports.get(face['donor'], face['donor']), ports.get(face['receiver'], face['receiver'])
        if donor in errors:
            errors[donor][0] -= high; errors[donor][1] -= low
        if receiver in errors:
            errors[receiver][0] += low; errors[receiver][1] += high
    for row in closed['cells']+closed['inactive_zero_measure_cells']:
        key = row['cell_id']
        if key not in errors:
            continue
        selected = W._decode(row['end_volume_m3'])
        low, high = map(W._decode, row['true_end_volume_bounds_m3'])
        low, high = W._outward_own((max(low-selected, errors[key][0]), min(high-selected, errors[key][1])))
        row['geometry_volume_error_m3'] = list(map(_qtext, (low, high)))
    selected = {r['face_id']: r for r in closed['selected_face_representatives']}
    issued = []
    for row in exchanges:
        chosen = selected[row['face_id']]['volume_m3']
        if W._decode(chosen):
            issued.append({k: row[k] for k in ('stock_id', 'physical_cell_id', 'direction',
                                              'face_id', 'physical_certificate_id')} | {'volume_m3': chosen})
    finite_cells = [r for r in closed['cells']+closed['inactive_zero_measure_cells'] if r['kind'] == 'finite-inventory']
    closed['cells'] = [r for r in closed['cells'] if r['kind'] != 'finite-inventory']
    closed['inactive_zero_measure_cells'] = [r for r in closed['inactive_zero_measure_cells'] if r['kind'] != 'finite-inventory']
    closed['transfers'] = [r for r in closed['transfers'] if not r.get('finite_exchange')]
    closed.update(schema='atlas.source-bound-spatial-ale-graph.v1',
        finite_exchanges=issued, finite_exchange_intervals=exchanges,
        finite_state_id=stock_record['state_id'], finite_owner_id=stock_record['owner_id'],
        selected_finite_inventory_volumes=finite_cells,
        material_quadrature_m3={key: _qtext(Q(value)) for key, value in material_quadrature_m3.items()},
        geometry_error_method='true-minus-selected G; carried signed start error rebased to selected G0 plus original directed stream intervals, intersected with original endpoint geometry',
        physical_outer_boundary='open only at issued finite supply/export interfaces; exact GCL includes retained finite inventories',
        inventory_selection='finite geometric source caps and sink storage in the same exact circulation; carried material B is independent',
        selection='joint geometric G0/G1/face representatives in original physical bounds; minimum exact L1 rebase from carried G')
    return closed


def _circulation_failure(bounds_id, record, stock_record, start_volumes_m3, geometry_volume_errors, error):
    """Failure-only replay operands of the private closure seam.

    They are the already issued inputs of ``_close_dual_differential_record`` and
    the exact cut it reported. Nothing is repaired, widened or admitted from
    them; replaying them reproduces the same refusal without native mechanics.
    """
    return dict(schema='atlas.differential-circulation-failure.v1',
        scope='reproducer operands only, never an issued graph or acceptance',
        bounds_id=bounds_id, bounds=LIVE_SPATIAL.materialize_receipts_record(LIVE_SPATIAL.reference(record)),
        finite_stock_state=stock_record,
        start_volumes_m3={key: _qtext(Q(value)) for key, value in start_volumes_m3.items()},
        geometry_volume_errors={key: list(map(_qtext, map(W._q, pair)))
                                for key, pair in geometry_volume_errors.items()},
        cut_cell_ids=list(error.cut_cell_ids), incoming_lower_m3=_qtext(error.incoming_lower_m3),
        outgoing_upper_m3=_qtext(error.outgoing_upper_m3), unsatisfied_m3=_qtext(error.unsatisfied_m3))


def close_differential_ale(bounds, start_volumes_m3, finite_stock_state, *, budget, geometry_volume_errors,
                           material_quadrature_m3):
    """Close an issued interval against actual carried geometry and inventory.

    Returned graph keeps the physical prefix only. Its immutable selected
    ``finite_exchanges`` is precisely what PreparedFiniteStocks.prepare must
    attach; inventories have already constrained that selection.
    start_volumes_m3 is G, retained errors are true-minus-G and material
    quadrature B is an independent extensive field.
    """
    from atlas_tectonics.integration.coupling import spatial_ale as A
    with LIVE_SPATIAL.record_access(bounds) as record:
        receipts = record.get('physical_measure_receipts') if type(record) is dict else None
        borrowed = len(receipts.view) if type(receipts) is LIVE_SPATIAL.ReceiptSpan else 0
        with LIVE_SPATIAL.workspace(budget, 65536+4*(LIVE_SPATIAL.holder_bytes(bounds)-borrowed)
                                    +4*len(finite_stock_state._encoded)):
            try:
                result = _close_dual_differential_record(record, start_volumes_m3, material_quadrature_m3,
                    finite_stock_state.record(), budget, geometry_volume_errors,
                    physical_surfaces=getattr(bounds, '_physical_surfaces', None))
            except A.GCLInfeasible as error:
                try:
                    failure = _circulation_failure(bounds.bounds_id, record,
                        finite_stock_state.record(), start_volumes_m3, geometry_volume_errors, error)
                    failure['material_quadrature_m3'] = {
                        key: _qtext(Q(value)) for key, value in material_quadrature_m3.items()}
                    error.circulation_failure = failure
                except MemoryLimitError:
                    error.add_note('circulation replay omitted: shared memory budget exhausted')
                raise
            result['bounds_id'] = bounds.bounds_id
            issued_graph = A._issue(A.SpatialALEGraph, result, budget,
                                   physical_surfaces=getattr(bounds, '_physical_surfaces', None))
            del result
            return issued_graph


def enclose_differential_ale(*args, **kwargs):
    """Source-issued interval graph; implementation kept beside its FV seam."""
    from atlas_tectonics.integration.geometry.differential_ale import enclose_differential_ale as issue
    return issue(*args, **kwargs)


def _voxel_projection_maximum(cell, normal):
    """max normal.(origin + basis*q) over the same closed Cartesian box.

Linearity separates the three local coordinates. A zero coefficient can
choose either endpoint, including exact contact. All inputs and results
remain rational. This does not rely on approximate orthogonality.
"""
    local = tuple(sum(normal[i] * cell.basis[i][j] for i in range(3))
                  for j in range(3))
    return sum(normal[i] * cell.origin_m[i] for i in range(3)) + sum(
        local[j] * (cell.upper_m[j] if local[j] >= 0 else cell.lower_m[j])
        for j in range(3))


def _collinear_int(a, b):
    return a[1]*b[2] == a[2]*b[1] and a[2]*b[0] == a[0]*b[2] and a[0]*b[1] == a[1]*b[0]


def _clear_int_box(box):
    from atlas_tectonics.integration.coupling.exterior_mesh import _cleared
    vals, d = _cleared((box[0][0], box[0][1], box[1][0], box[1][1], box[2][0], box[2][1]))
    return ((vals[0], vals[1]), (vals[2], vals[3]), (vals[4], vals[5])), d


def _corotating_plane_pair_zero_volume(cell, literals, constraints, arena, *, _query=None):
    """Exact axial positive combination of two co-rotating halfspaces.

    _rigid_plane_path supplies only homogeneous planes with proved coaxial
    histories. Equal (theta, omega) means the SAME rotation acts on both
    original normals. If positive weights cancel their transverse parts,
    the remaining nonzero axial normal is fixed by that rotation. A voxel
    on its nonpositive side then intersects the two positive literals only
    in a plane. This certifies zero 3-D volume, not zero wall area or flux.
    """
    # Supplied only by one immutable decoded component query. The first
    # pass keeps original parsing, arithmetic admissions and proof order.
    if _query is not None:
        if _query.impossible_pair_families & 1:
            return None
    possible = False
    shared = getattr(_query, '_shared', None)
    # Plain moving-edge pairs already have their dedicated proof below.
    # Avoid repeating path algebra for that common case.
    if all(constraints[name]['kind'] == 'moving-ray-edge' for name, _ in literals):
        if _query is not None:
            _query.impossible_pair_families |= 1
        return None
    from atlas_tectonics.integration.coupling.exterior_mesh import _cleared
    entries = []
    group_ids = {}
    for name, sign in literals:
        if sign not in (-1, 1):
            continue
        path = _rigid_plane_path(constraints[name]) if shared is None else shared.plane_path(name, constraints[name])
        if path is not None:
            normal, theta, omega = path
            axis = next((v for v in (omega, theta) if any(v)), None)
            if axis is not None and _collinear_int(_cleared(theta)[0], _cleared(omega)[0]):
                gid = group_ids.setdefault((theta, omega), len(group_ids))
                entries.append((name, sign, tuple(sign*q for q in normal), theta, omega, axis, gid))
    crosses = [None]*len(entries)
    for i, (name1, sign1, first, theta, omega, axis, gid) in enumerate(entries):
        for idx2 in range(i+1, len(entries)):
            name2, sign2, second, _, _, _, gid2 = entries[idx2]
            if gid != gid2:
                continue
            with V._work((*first, *second, *theta, *omega, *axis), arena.resource, convert_values=False):
                arena.work(128)
                c1 = crosses[i]
                if c1 is None:
                    ai, da = _cleared(axis)
                    fi, d1 = _cleared(first)
                    c1 = crosses[i] = (ai, da, d1, O._cross(ai, fi))
                c2 = crosses[idx2]
                if c2 is None:
                    si, d2 = _cleared(second)
                    c2 = crosses[idx2] = (c1[0], c1[1], d2, O._cross(c1[0], si))
                _, da, d1, ui = c1
                _, _, d2, vi = c2
                j = next((j for j in range(3) if (ui[j] < 0 < vi[j]) or (vi[j] < 0 < ui[j])), None)
                if j is None:
                    continue
                au, bu = abs(vi[j]), abs(ui[j])
                if ((j != 0 and au*ui[0]+bu*vi[0]) or (j != 1 and au*ui[1]+bu*vi[1]) or
                        (j != 2 and au*ui[2]+bu*vi[2])):
                    continue
                alpha, beta = Q(au, da*d2), Q(bu, da*d1)
                inward = tuple(alpha*x+beta*y for x, y in zip(first, second))
                if not any(inward):
                    continue
                # Beyond this point a decline is not query-global.
                possible = True
                maximum = _voxel_projection_maximum(cell, inward)
                if maximum <= 0:
                    return dict(kind='exact-corotating-two-plane-zero-volume',
                        literals=[[name1, sign1], [name2, sign2]],
                        positive_weights=list(map(_qtext, (alpha, beta))),
                        inward_axis=_store_vec(inward), voxel_axis_maximum=_qtext(maximum))
    if _query is not None and not possible:
        # No pair reached cell projection.
        # Store no operands or certificate; exceptions never reach this write.
        _query.impossible_pair_families |= 1
    return None


def _coaxial_edge_pair_zero_volume(cell, literals, constraints, a, b, level, arena, *, _query=None):
    """Certify zero 3-D volume from two true owner halfspaces and the voxel.

    For a shared ray p perpendicular to a common rotation axis A,
      (A.q)(f cross p) + (A.f)(p cross q) = det(f,p,q) A.
    Exact coaxial histories preserve all axial projections. Literal signs
    and edge ordering determine the combination weights; only positive
    weights and a strictly certified determinant sign are admitted. This is
    a volume certificate, NOT zero face area/flux or a rigid-vector identity.
    """
    # Supplied only by one immutable decoded component query. The first
    # pass keeps original parsing, arithmetic admissions and proof order.
    if _query is not None:
        if _query.impossible_pair_families & 2:
            return None
    possible = False
    entries = []
    for name, sign in literals:
        constraint = constraints[name]
        if constraint['kind'] != 'moving-ray-edge' or sign not in (-1, 1):
            continue
        paths = tuple((_load_vec(ray['direction']), _load_vec(ray['angular_velocity_rad_s']),
                       _history(ray.get('prior_rotations', ()))) for ray in constraint['rays'])
        entries.append((name, sign, paths))
    for i, (name1, sign1, first) in enumerate(entries):
        for name2, sign2, second in entries[i+1:]:
            shared = [(j, k) for j in range(2) for k in range(2) if first[j] == second[k]]
            if len(shared) != 1:
                continue
            j, k = shared[0]
            f, p, q = first[1-j], first[j], second[1-k]
            rotations = tuple(w for _, omega, prior in (f, p, q)
                              for w in (*(v for v, _ in prior), omega))
            axis = next((w for w in rotations if any(w)), None)
            if axis is None:
                continue
            operands = (*axis, a, b, *(x for path in (f, p, q) for x in path[0]),
                        *(x for w in rotations for x in w))
            with V._work(operands, arena.resource, convert_values=False):
                arena.work(64+32*len(rotations))
                if (any(any(O._cross(axis, w)) for w in rotations) or O._dot(axis, p[0])):
                    continue
                # raw first edge = o1*(f cross p), raw second = o2*(p cross q).
                o1, o2 = (1 if j == 1 else -1), (1 if k == 0 else -1)
                alpha = sign1*o1*O._dot(axis, q[0])
                beta = sign2*o2*O._dot(axis, f[0])
                if alpha < 0 and beta < 0:
                    axis, alpha, beta = tuple(-x for x in axis), -alpha, -beta
                if alpha <= 0 or beta <= 0:
                    continue
                # Beyond this point a decline is not query-global.
                possible = True
                boxes = tuple(_ray_box(direction, omega, a, b, level, arena, prior)[2]
                              for direction, omega, prior in (f, p, q))
                determinant = _dot_bounds(boxes[0], _cross_bounds(boxes[1], boxes[2]))
                if determinant[0] > 0:
                    inward = axis
                elif determinant[1] < 0:
                    inward = tuple(-x for x in axis)
                else:
                    continue
                # Flipping the combination axis does not change determinant.
                # Positive combination implies inward.x>=0. A voxel entirely
                # on its nonpositive side intersects only the boundary plane.
                maximum = _voxel_projection_maximum(cell, inward)
                if maximum <= 0:
                    return dict(kind='exact-coaxial-two-edge-zero-volume',
                        literals=[[name1, sign1], [name2, sign2]],
                        combination_axis=_store_vec(axis), positive_weights=list(map(_qtext, (alpha, beta))),
                        determinant_bounds=list(map(_qtext, determinant)), inward_axis=_store_vec(inward),
                        voxel_axis_maximum=_qtext(maximum))
    if _query is not None and not possible:
        # No pair reached precision-dependent ray poses.
        # Store no operands or certificate; exceptions never reach this write.
        _query.impossible_pair_families |= 2
    return None


def _constraint_edge_ray_paths(constraint, *, decoded_key=None, normals=False):
    """Exact ray paths underlying a homogeneous edge, including snapshots.

    ``normals``: a plane stored by its normal gives that normal's one path instead of None.
    """
    if decoded_key is not None:
        kind = decoded_key[0]
        if kind == 3:
            return decoded_key[1]
        if kind == 2:
            paths = _constraint_edge_ray_paths(None, decoded_key=decoded_key[3])
            if paths is not None:
                offset, omega = decoded_key[1], decoded_key[2]
                return tuple((direction, omega, (*prior, (old_omega, offset)))
                             for direction, old_omega, prior in paths)
        return None
    if constraint['kind'] == 'moving-ray-edge':
        return tuple(map(_ray_key, constraint['rays']))
    if normals and constraint['kind'] == 'rotated-normal':
        return (_load_vec(constraint['normal']), _load_vec(constraint['angular_velocity_rad_s']), ()),
    if constraint['kind'] == 'snapshot-rotated':
        paths = _constraint_edge_ray_paths(constraint['constraint'], normals=normals)
        if paths is not None:
            offset = W._decode(constraint['snapshot_offset_s'])
            omega = _load_vec(constraint['angular_velocity_rad_s'])
            # A proper rotation carries a cross product into the cross
            # product of its rotated rays. Preserve the full ordered path.
            return tuple((direction, omega, (*prior, (old_omega, offset)))
                         for direction, old_omega, prior in paths)
    return None


def _common_ray_cone_zero_volume(literals, constraints, a, b, level, arena, *, cell=None, _shared=None):
    """Prove zero 3-D contact using literal edges or two separated ray cones.

    All THREE literal-directed cyclic edges and a strictly positive
    determinant establish each nonnegative ray cone by Cramer's rule.
    First try an active edge halfspace sharing an exact ray with a cone.
    Matched edge generators have structurally zero normal projection; all
    other cone generators must have strictly negative certified projection.
    The active edge requires the opposite sign, confining their intersection
    to its plane. This includes shared-edge and shared-ray contacts.

    If no such literal edge certifies zero, retain the two-cone separator:
    For a shared exact path f, N(t)=axis cross f(t) is exactly perpendicular
    to f. Strict opposite signs on the other generators separate the cones;
    their intersection is at most the shared ray, hence has zero 3-D volume.
    Finally, coaxial rotations preserve every generator's projection on the
    rotation axis. Cones in opposite closed axial halfspaces intersect only
    in their separating plane, even without a shared ray path. Both complete
    cycles must still have strictly positive certified determinants.
    A supplied voxel may instead supply the opposing halfspace: every cone
    generator must have nonpositive projection onto a voxel supporting axis
    whose minimum over the voxel is nonnegative. No shared ray is required.
    This says nothing about wall area/flux or rigid-plane identity.
    """
    shared_planes = _shared.planes if _shared is not None else None
    entries = []
    for name, sign in literals:
        plane = shared_planes.get(name) if shared_planes is not None else None
        paths = (_constraint_edge_ray_paths(constraints[name]) if plane is None
                 else _constraint_edge_ray_paths(None, decoded_key=plane[0]))
        if paths is not None and len(paths) == 2 and sign in (-1, 1):
            entries.append((name, sign, paths))
    if len(entries) < (3 if cell is not None else 4):
        return None
    paths = tuple(path for _, _, pair in entries for path in pair)
    rotations = tuple(w for _, omega, prior in paths for w in (*(v for v, _ in prior), omega))
    axis = next((w for w in rotations if any(w)), None)
    if axis is None:
        return None
    from atlas_tectonics.integration.coupling.exterior_mesh import _cleared
    zero_vec = (Q(0), Q(0), Q(0))
    operands = (a, b, *(cell._geometry() if cell is not None else ()), *(q for direction, omega, prior in paths for q in
        (*direction, *omega, *(x for w, dt in prior for x in (*w, dt)))))
    with V._work(operands, arena.resource, convert_values=False):
        arena.work(128+64*len(paths))
        axis_i, axis_d = _cleared(axis)
        seen = {axis, zero_vec}
        for w in rotations:
            if w in seen:
                continue
            if not _collinear_int(axis_i, _cleared(w)[0]):
                return None
            seen.add(w)
        # Only the exact coaxial premise permits ordered history to become
        # one phase vector. Equal keys now mean equal rays for every t.
        prior_theta = {}
        def canonical(path):
            direction, omega, prior = path
            theta = prior_theta.get(prior)
            if theta is None:
                if not prior:
                    theta = zero_vec
                elif len(prior) == 1:
                    w, dt = prior[0]
                    theta = (w[0]*dt, w[1]*dt, w[2]*dt)
                else:
                    tx = ty = tz = Q(0)
                    for w, dt in prior:
                        tx += w[0]*dt
                        ty += w[1]*dt
                        tz += w[2]*dt
                    theta = (tx, ty, tz)
                prior_theta[prior] = theta
            return direction, omega, theta
        keys, ids, edges, adjacency = [], {}, {}, {}
        for name, sign, pair in entries:
            ij = []
            for path in pair:
                key = canonical(path)
                if key not in ids:
                    ids[key] = len(keys)
                    keys.append(key)
                ij.append(ids[key])
            i, j = ij if sign == 1 else ij[::-1]
            edges[i, j] = (name, sign)
            adjacency.setdefault(i, set()).add(j)
        triangles = []
        for i in adjacency:
            for j in sorted(adjacency[i]):
                for k in sorted(adjacency.get(j, ())):
                    arena.work(16)
                    if i < j and i < k and i in adjacency.get(k, ()):
                        triangles.append((i, j, k))
        boxes = {}
        int_boxes = {}
        def box(i):
            if i not in boxes:
                direction, omega, theta = keys[i]
                prior = ((theta, Q(1)),) if any(theta) else ()
                boxes[i] = _ray_box(direction, omega, a, b, level, arena, prior)[2]
            return boxes[i]
        def int_box(i):
            entry = int_boxes.get(i)
            if entry is None:
                entry = int_boxes[i] = _clear_int_box(box(i))
            return entry
        determinants = {}
        def determinant(t):
            if t not in determinants:
                # Preserve original ordered pose/cache/validation calls even
                # when their interval coordinates are not needed below.
                box(t[0]), box(t[1]), box(t[2])
                if (keys[t[0]][1] == keys[t[1]][1] == keys[t[2]][1] and
                        keys[t[0]][2] == keys[t[1]][2] == keys[t[2]][2]):
                    # All histories were proved coaxial before canonical keys.
                    # Equal omega and phase give the SAME proper rotation R(t).
                    # det(Ru,Rv,Rw)=det(R)*det(u,v,w)=det(u,v,w), for every t.
                    # This encloses TRUE rays, not the approximate posed vectors.
                    value = O._dot(keys[t[0]][0], O._cross(keys[t[1]][0], keys[t[2]][0]))
                    determinants[t] = (value.numerator, value.numerator, value.denominator)
                else:
                    first, second, third = int_box(t[0]), int_box(t[1]), int_box(t[2])
                    lo, hi = _dot_bounds(first[0], _cross_bounds(second[0], third[0]))
                    determinants[t] = (lo, hi, first[1]*second[1]*third[1])
                arena.work(256)
            return determinants[t]
        # An edge is an ACTUAL active positive halfspace, already oriented
        # by its literal sign. Exact path matching, never a fitted pose,
        # makes each shared generator dot product identically zero.
        edge_normals = {}
        for triangle in triangles:
            for edge, literal in edges.items():
                arena.work(32)
                shared = tuple(i for i in triangle if i in edge)
                if not shared or edge[0] == edge[1]:
                    continue
                orientation = determinant(triangle)
                if orientation[0] <= 0:
                    continue
                # A forward cycle edge's only unshared projection is the
                # same cyclic positive determinant. It cannot be negative.
                # Retain determinant/ray validation and the original 32-unit
                # edge admission; omit only its impossible separator work.
                if ((edge[0] == triangle[0] and edge[1] == triangle[1]) or
                        (edge[0] == triangle[1] and edge[1] == triangle[2]) or
                        (edge[0] == triangle[2] and edge[1] == triangle[0])):
                    continue
                normal = edge_normals.get(edge)
                if normal is None:
                    b0, b1 = int_box(edge[0]), int_box(edge[1])
                    normal = edge_normals[edge] = (_cross_bounds(b0[0], b1[0]), b0[1]*b1[1])
                nb, nd = normal
                dots = tuple((0, 0, 1) if i in shared else (*_dot_bounds(nb, bi[0]), nd*bi[1])
                             for i in triangle for bi in ((None,) if i in shared else (int_box(i),)))
                arena.work(128*(3-len(shared)))
                if all(dots[j][1] < 0 for j, i in enumerate(triangle) if i not in shared):
                    # A positive triangle has three independent generators;
                    # at least one is not an edge generator. Its strict
                    # negative projection also proves the edge normal nonzero.
                    return dict(kind='exact-literal-edge-cone-zero-volume',
                        triangle_literals=[list(edges[triangle[i], triangle[(i+1) % 3]]) for i in range(3)],
                        separator_literal=list(literal),
                        structural_zero_generator_indices=[j for j, i in enumerate(triangle) if i in shared],
                        determinant_bounds=[_qtext(Q(orientation[0], orientation[2])),
                                            _qtext(Q(orientation[1], orientation[2]))],
                        separator_dot_bounds=[[_qtext(Q(lo, d)), _qtext(Q(hi, d))] for lo, hi, d in dots])
        axis_box = tuple((q, q) for q in axis_i)
        for at, first in enumerate(triangles):
            for second in triangles[at+1:]:
                arena.work(32)
                shared = set(first).intersection(second)
                if len(shared) != 1:
                    continue
                common = next(iter(shared))
                # Coaxial paths preserve an axial ray: its meridian normal
                # is identically zero and cannot separate positive cones.
                if _collinear_int(axis_i, _cleared(keys[common][0])[0]):
                    continue
                orientation = tuple(determinant(t) for t in (first, second))
                if any(bounds[0] <= 0 for bounds in orientation):
                    continue
                cb = int_box(common)
                normal = _cross_bounds(axis_box, cb[0])
                nd = axis_d*cb[1]
                dots = tuple(tuple((*_dot_bounds(normal, bi[0]), nd*bi[1])
                                   for i in t if i != common for bi in (int_box(i),))
                             for t in (first, second))
                sides = tuple(-1 if all(v[1] < 0 for v in row) else
                              1 if all(v[0] > 0 for v in row) else 0 for row in dots)
                arena.work(256)
                if sides[0]*sides[1] == -1:
                    return dict(kind='exact-common-ray-cone-zero-volume',
                        triangle_literals=[[list(edges[t[i], t[(i+1) % 3]]) for i in range(3)]
                                           for t in (first, second)],
                        rotation_axis=_store_vec(axis),
                        common_ray_direction=_store_vec(keys[common][0]),
                        common_ray_angular_velocity=_store_vec(keys[common][1]),
                        common_ray_prior_phase=_store_vec(keys[common][2]),
                        determinant_bounds=[[_qtext(Q(lo, d)), _qtext(Q(hi, d))] for lo, hi, d in orientation],
                        separator_dot_bounds=[[[_qtext(Q(lo, d)), _qtext(Q(hi, d))] for lo, hi, d in row] for row in dots])
        # Distinct histories can move along the same invariant plane without
        # sharing a ray PATH. No approximate equality of normals or endpoints
        # is needed: all ordered rotations were proved coaxial above, hence
        # axis.R(t).direction == axis.direction exactly. Cramer's rule turns
        # the three active oriented halfspaces into the nonnegative cone only
        # when its determinant stays strictly positive on this whole query.
        projections = tuple(O._dot(axis, direction) for direction, _, _ in keys)
        arena.work(32*len(keys))
        sides = tuple(1 if all(projections[i] >= 0 for i in t) and any(projections[i] > 0 for i in t)
                      else -1 if all(projections[i] <= 0 for i in t) and any(projections[i] < 0 for i in t)
                      else 0 for t in triangles)
        for at, first in enumerate(triangles):
            for bt in range(at+1, len(triangles)):
                if sides[at]*sides[bt] != -1:
                    continue
                second = triangles[bt]
                orientation = tuple(determinant(t) for t in (first, second))
                if any(bounds[0] <= 0 for bounds in orientation):
                    continue
                return dict(kind='exact-axial-cones-zero-volume',
                    triangle_literals=[[list(edges[t[i], t[(i+1) % 3]]) for i in range(3)]
                                       for t in (first, second)],
                    rotation_axis=_store_vec(axis),
                    determinant_bounds=[[_qtext(Q(lo, d)), _qtext(Q(hi, d))] for lo, hi, d in orientation],
                    invariant_axis_projections=[list(map(_qtext, (projections[i] for i in t)))
                                                for t in (first, second)],
                    scope='zero volume only; no face-area, flux or material-debit claim')
        if cell is not None:
            # Columns of the exact orthogonal voxel basis give nonzero
            # candidate separating normals. Their planes pass through the
            # sphere origin; a cone is homogeneous, so an offset is not fitted.
            vertices = cell._vertices()
            for j in range(3):
                for sign in (-1, 1):
                    normal = tuple(sign*cell.basis[i][j] for i in range(3))
                    minimum = min(O._dot(normal, p) for p in vertices)
                    arena.work(128)
                    if minimum < 0 or not any(normal):
                        continue
                    # A separator along the proved common axis is fixed by every
                    # rotation, so normal.R(t)d == normal.d exactly: no pose box.
                    axial = not any(O._cross(axis, normal))
                    normal_box = None if axial else tuple((q, q) for q in normal)
                    for triangle in triangles:
                        dots = (tuple((q, q) for q in (O._dot(normal, keys[i][0]) for i in triangle)) if axial
                                else tuple(_dot_bounds(normal_box, box(i)) for i in triangle))
                        arena.work(128)
                        if not all(v[1] <= 0 for v in dots):
                            continue
                        orientation = determinant(triangle)
                        if orientation[0] <= 0:
                            continue
                        return dict(kind='exact-cone-voxel-zero-volume',
                            triangle_literals=[list(edges[triangle[i], triangle[(i+1) % 3]]) for i in range(3)],
                            separator_normal=_store_vec(normal), voxel_minimum=_qtext(minimum),
                            determinant_bounds=[_qtext(Q(orientation[0], orientation[2])),
                                                _qtext(Q(orientation[1], orientation[2]))],
                            separator_dot_bounds=[list(map(_qtext, pair)) for pair in dots],
                            scope='zero volume only; no face-area, flux or material-debit claim')
    return None


def _clipped_voxel_edge_zero_volume(cell, literals, constraints, time, level, arena):
    """Separate an active edge from a voxel clipped by an exact fixed plane.

    Every true point lies in that clipped convex polyhedron P. If a nonzero
    active edge normal has nonpositive projection on EVERY vertex of P,
    its positive halfspace intersects P only in its plane: zero 3-D volume.
    Interval projections must prove the sign, not merely approximate zero.
    All clip-intersection vertices count. This proves no face-area/flux claim.
    """
    fixed, moving = [], []
    for name, sign in literals:
        if sign not in (-1, 1):
            continue
        constraint = constraints[name]
        path = _rigid_plane_path(constraint)
        if path is not None and not any(path[1]) and not any(path[2]):
            fixed.append((name, sign, path[0], Q(0)))
        elif constraint['kind'] == 'fixed-plane':
            normal = _load_vec(constraint['normal'])
            if any(normal):
                fixed.append((name, sign, normal, W._decode(constraint['offset'])))
        paths = _constraint_edge_ray_paths(constraint)
        if paths is not None and len(paths) == 2:
            moving.append((name, sign, paths))
    if not fixed or not moving:
        return None
    # A bounded one-plane clip, only after the existing root enclosure failed
    # to decide contact. Its polygons live in scratch, not in the certificate.
    with B._ChildArena(arena) as scratch:
        box = B._owned_box(cell, scratch)
        normals = {}
        for fixed_name, fixed_sign, normal, offset in fixed:
            with V._work((*normal, offset), arena.resource, convert_values=False):
                plane = (*( -fixed_sign*q for q in normal), -fixed_sign*offset)
            clipped = B._clip(box, plane, scratch)
            if not clipped:
                return dict(kind='exact-fixed-plane-voxel-zero-volume',
                    literal=[fixed_name, fixed_sign])
            points = B._points(clipped)
            for name, sign, paths in moving:
                if name == fixed_name:
                    continue
                cache_key = name, sign
                if cache_key not in normals:
                    boxes = tuple(_ray_box(direction, omega, time, time, level, arena, prior)[2]
                                  for direction, omega, prior in paths)
                    with V._work(tuple(q for box in boxes for pair in box for q in pair), arena.resource, convert_values=False):
                        raw = _cross_bounds(*boxes)
                        normals[cache_key] = tuple(tuple(sorted(sign*q for q in pair)) for pair in raw)
                        scratch.keep(tuple(q for pair in normals[cache_key] for q in pair), objects=8)
                        arena.work(256)
                bounds = normals[cache_key]
                # Without a strictly nonzero component the equality set might
                # be all of space, so decline rather than discard material.
                if not any(lo > 0 or hi < 0 for lo, hi in bounds):
                    continue
                with V._work((*(q for pair in bounds for q in pair),
                              *(q for point in points for q in point)), arena.resource, convert_values=False):
                    maxima = tuple(_dot_bounds(bounds, tuple((q, q) for q in point))[1] for point in points)
                    arena.work(64*len(points))
                    maximum = max(maxima)
                if maximum <= 0:
                    return dict(kind='exact-clipped-voxel-edge-zero-volume',
                        fixed_literal=[fixed_name, fixed_sign], separator_literal=[name, sign],
                        separator_normal_bounds=[list(map(_qtext, pair)) for pair in bounds],
                        clipped_vertex_count=len(points), maximum_projection=_qtext(maximum),
                        scope='zero volume only; no face-area, flux or material-debit claim')
    return None


_EMPTY_SHELL = object()


def _shell_centre(kernel, poly, vertices, centre, squares, arena):
    """Return a strict point, _EMPTY_SHELL for a radial exclusion, or None if undecided.

    A strict convex combination with the vertex mean stays inside. Squared
    distance is continuous along the segment, even when it isn't monotone.
    Keep one endpoint on each side until the exact cube can be attempted.
    """
    lower, upper = squares
    arena.work(12)
    squared = O._dot(centre, centre)
    if lower < squared < upper:
        return centre
    inside_hole = squared <= lower
    extreme = max if inside_hole else min
    arena.work(8*len(vertices))
    radius2, end = extreme((O._dot(v, v), v) for v in vertices)
    if inside_hole and radius2 <= lower:
        return _EMPTY_SHELL
    if not inside_hole and radius2 >= upper:
        from .shell_volume import nearest_to_origin
        radius2, end = nearest_to_origin(poly, (radius2, end), arena)
        if radius2 >= upper:
            return _EMPTY_SHELL
    if kernel is not B:
        end = tuple(map(kernel._exact, end))
    # Even a radially admissible endpoint can be on a face. Only use strict mixtures.
    # A miss after bounded bisection falls back to spatial subdivision.
    for _ in range(48):
        arena.work(24)
        point = tuple((a+b)/2 for a, b in zip(centre, end, strict=True))
        squared = O._dot(point, point)
        if lower < squared < upper:
            return point
        if (squared <= lower) == inside_hole:
            centre = point
        else:
            end = point
    return None


def _component_cube_from_poly(kernel, poly, layer, cell, literals, posed, mask, arena, *, shell=None):
    """Keep the centre funded through BOTH the work and arithmetic admissions.

    The existing admitted barycentre helpers return Fractions but do not retain
    them. Use their identical arithmetic admissions and computation here, and
    keep that lease open until the cube either retains its result or declines.
    A failure transfers the already held lease, without a new reservation.
    """
    from atlas_shared.execution.budgets import _preserve_workspace
    with ExitStack() as admitted:
        centre = vertices = None
        if kernel is B:
            vertices = kernel._points(poly)
            admitted.enter_context(kernel._arithmetic(
                (*(v for point in vertices for v in point), len(vertices)), arena.resource))
        else:
            vertices = poly.points
            admitted.enter_context(kernel._work(
                poly.bits+V._bits(len(poly.points)), 3*len(poly.points)+1, arena.resource))
        try:
            centre = kernel._barycentre(poly)
            if shell is not None:
                admitted.enter_context(V._work((*centre, *shell), arena.resource, convert_values=False))
                centre = _shell_centre(kernel, poly, vertices, centre, shell, arena)
                if centre is None or centre is _EMPTY_SHELL:
                    return centre
            return _component_interior_cube(layer, cell, literals, posed, mask, arena, centre)
        except BaseException as failure:
            _failure_owner = _preserve_workspace(failure, admitted)
            raise
        finally:
            # On a decline no centre escapes. On success the cube's own keep
            # has admitted it before this arithmetic lease can be released.
            centre = vertices = None


def _component_interior_cube(layer, cell, literals, posed, mask, arena, centre):
    """Positive rational cube inside the SAME padded halfspaces and true shell.

    The Cartesian frame is an exact isometry. In local coordinates centred at
    q, |u+d|^2-|u|^2 is bounded by 2*r*sum|u|+3*r^2 for |d_j|<=r.
    Choose r<=1 and half the strict radial margin divided by 2*sum|u|+3.
    For each padded halfspace use half its strict centre slack divided by the
    L1 norm of its local normal. Convexity includes the whole cube in the
    padded angular halfspaces. The uniform radial bound holds at EVERY point
    of the cube, establishing shell inclusion without assuming a convex shell.
    Its exact volume is 8*r^3 and its exact vertex barycentre is the centre.
    A failed strict test declines; neither contact nor a missed sliver is zero.
    """
    from atlas_shared.execution.budgets import _preserve_workspace
    values = (*cell._geometry(), *centre, layer.bottom_radius_m, layer.top_radius_m,
              *(q for normal, error, offset in posed.values() for q in (*normal, error, offset)))
    arena.work(160+64*len(literals))
    with ExitStack() as admitted:
        admitted.enter_context(V._work(values, arena.resource))
        local = radial_local = normal = local_normal = None
        radius = margin = squared = absolute = slack = coefficient = volume = upper = None
        try:
            local = tuple(sum(cell.basis[i][j]*(centre[i]-cell.origin_m[i]) for i in range(3)) for j in range(3))
            radial_local = tuple(sum(cell.basis[i][j]*centre[i] for i in range(3)) for j in range(3))
            squared = sum(q*q for q in radial_local)
            margin = min(squared-layer.bottom_radius_m**2, layer.top_radius_m**2-squared)
            if margin <= 0:
                return None
            radius = min(Q(1), *(min(q-a, b-q) for a, q, b in zip(cell.lower_m, local, cell.upper_m)),
                         margin/(2*(2*sum(abs(q) for q in radial_local)+3)))
            if radius <= 0:
                return None
            # Identical whole-cell padding to the existing inner clip plane.
            # It remains valid throughout this cube because the cube is inside
            # the original cell. No normal/rotation uncertainty is discarded.
            absolute = _voxel_absolute_scale(cell)
            for index, (name, sign) in enumerate(literals):
                if mask & (1 << index):
                    continue
                normal, error, offset = posed[name]
                slack = sign*(sum(n*p for n, p in zip(normal, centre))-offset)-error*absolute
                if slack <= 0:
                    return None
                local_normal = tuple(sum(normal[i]*cell.basis[i][j] for i in range(3)) for j in range(3))
                coefficient = sum(abs(q) for q in local_normal)
                if coefficient:
                    radius = min(radius, slack/(2*coefficient))
            # An exact dyadic radius no larger than the proved radius avoids
            # cubing a product of unrelated clipping denominators. This only
            # shrinks the new inner subset; it has no minimum size or float.
            exponent = radius.numerator.bit_length()-radius.denominator.bit_length()
            dyadic = Q(1 << exponent) if exponent >= 0 else Q(1, 1 << -exponent)
            if dyadic > radius:
                dyadic /= 2
            volume = 8*dyadic**3
            upper = math.prod(b-a for a, b in zip(cell.lower_m, cell.upper_m))
            # The clipping arena owns escaped values until the caller admits
            # its answer slots; no proof graph survives the scratch workspace.
            arena.keep((*centre, volume, upper), objects=3)
            return volume, centre
        except BaseException as failure:
            _failure_owner = _preserve_workspace(failure, admitted)
            raise
        finally:
            values = local = centre = radial_local = normal = local_normal = None
            radius = margin = squared = absolute = slack = coefficient = volume = upper = dyadic = None


def _layer_square(layer, index, arena, layer_squares=None, *, category='component-volume-layer-squares'):
    if layer_squares is not None and layer_squares[index] is not None:
        return layer_squares[index]
    value = (layer.bottom_radius_m if index == 0 else layer.top_radius_m)**2
    if type(layer_squares) is list and _optional_keep(arena, V._keep_bytes((value,), 1), category):
        layer_squares[index] = value
    return value


def _component_zero_proofs(cell, literals, constraints, time, level, arena, detail, _mask,
                           _cone_query, _bounds_memo, handoff):
    # One sufficient proof at the endpoint root only. It does not certify
    # wall area/flux, change material accounts, or recur on every child.
    shared = getattr(_cone_query, '_shared', None)
    if detail is not None and level == 0:
        from atlas_tectonics.integration.geometry.cone_zero import certificate
        if certificate(cell, literals, constraints, time, arena, detail=detail,
                       bounds_memo=_bounds_memo, root_handoff=handoff, shared=shared) is not None:
            return True
    contained = _mask == (1 << len(literals))-1
    zero_certificate = None if contained else _corotating_plane_pair_zero_volume(cell, literals, constraints, arena, _query=_cone_query)
    if zero_certificate is not None:
        if detail is not None:
            detail['corotating_pair_zero_volume'] = zero_certificate
        return True
    zero_certificate = None if contained else _coaxial_edge_pair_zero_volume(cell, literals, constraints, time, time, level, arena, _query=_cone_query)
    if zero_certificate is not None:
        if detail is not None:
            detail['coaxial_pair_zero_volume'] = zero_certificate
        return True
    cone_bit = 1 << level if _cone_query is not None and 0 <= level < 64 else 0
    zero_certificate = None
    if not contained and (not cone_bit or not (_cone_query.declined_cone_levels & cone_bit)):
        zero_certificate = _common_ray_cone_zero_volume(literals, constraints, time, time, level, arena, _shared=shared)
        if zero_certificate is None and cone_bit:
            # Bounded integer bookkeeping only; no geometric arithmetic or
            # expandable level collection is performed by a reuse hit.
            _cone_query.declined_cone_levels |= cone_bit
    if zero_certificate is not None:
        if detail is not None:
            detail['common_ray_cone_zero_volume'] = zero_certificate
        return True
    # Keep all existing successful proofs first. This root-only test can also
    # recognise a single rotating plane touching the voxel on an edge/point.
    # A decline changes neither the padded geometry nor subsequent refinement.
    if detail is not None and level == 0 and not contained:
        from atlas_tectonics.integration.geometry.cone_zero import plane_certificate
        if plane_certificate(cell, literals, constraints, time, arena, detail=detail,
                             bounds_memo=_bounds_memo, root_handoff=handoff, shared=shared) is not None:
            return True
    return False


def _component_volume_leaf(layer, cell, literals, constraints, time, level, arena, *, witness_point=False,
                           detail=None, _clip_arena=None, _posed=None, _mask=0, _radial=None, _cone_query=None,
                           _loose_witness=False, _bounds_memo=None, _layer_squares=None, _tight_out=None,
                           _shell_out=None):
    clipping = arena if _clip_arena is None else _clip_arena
    minimum, maximum = cell._radial_bounds() if _radial is None else _radial
    lower2 = _layer_square(layer, 0, arena, _layer_squares)
    upper2 = _layer_square(layer, 1, arena, _layer_squares)
    if minimum >= upper2 or maximum <= lower2:
        return ((Q(0), Q(0)), None) if witness_point else (Q(0), Q(0))
    root = detail is not None and level == 0 and _bounds_memo is None
    if root:
        from atlas_tectonics.integration.geometry.cone_zero import MAX_LITERALS, _RootConeHandoff
    if root and 3 <= len(literals) <= MAX_LITERALS:
        with B._ChildArena(arena) as owner:
            handoff = _RootConeHandoff(owner)
            try:
                zero = _component_zero_proofs(cell, literals, constraints, time, level, arena,
                                              detail, _mask, _cone_query, None, handoff)
            finally:
                handoff.vertices = handoff.planes = handoff.owner = None
    else:
        zero = _component_zero_proofs(cell, literals, constraints, time, level, arena,
                                      detail, _mask, _cone_query, _bounds_memo, None)
    if zero:
        return ((Q(0), Q(0)), None) if witness_point else (Q(0), Q(0))
    posed = _posed if _posed is not None else {
        name: _component_point_pose(name, constraints[name], time, level, arena) for name, _ in literals}
    radial_partial = not (minimum >= lower2 and maximum <= upper2)
    if radial_partial:
        centre = tuple(cell.origin_m[i]+sum(cell.basis[i][j]*(cell.lower_m[j]+cell.upper_m[j])/2 for j in range(3)) for i in range(3))
        squared = O._dot(centre, centre)
        residual = sum(((b-a)/2)**2 for a, b in zip(cell.lower_m, cell.upper_m))
        gradient = tuple(2*q for q in centre)
    values = []
    point = None
    # One exact kernel from the box to both volumes. Planes enter once; the
    # two volumes and the witness point leave as Fractions; no polyhedron does.
    K = B._resident()
    box = K._owned_box(cell, clipping)
    # The mask already removes a literal from BOTH angular clip loops.
    # Issued child certificates pose/validate every active constraint before
    # reaching here; a newly contained inexact pose is now inactive. Preserve
    # the original no-mask selector for root/detail and ordinary direct calls.
    exact_angular = (all(not posed[name][1] for index, (name, _) in enumerate(literals)
                         if not _mask & (1 << index)) if _mask else
                     all(not error for _, error, _ in posed.values()))
    angular, scale = None, []
    angular_candidate = None
    angular_volume = False
    # Plan19 diagnostic successor: this is an already funded immutable
    # intermediate from the ORIGINAL inner clipping path. Keep every
    # original clip, volume, witness and zero-proof call before using it.
    bottom_surrogate_candidate = None
    repeat_volume = getattr(K, '_repeat_volume_exact', None)
    for inner in (True, False):
        if not inner and exact_angular:
            # Zero pose error makes the two angular halfspace lists identical.
            # _clip returns immutable tuples: retain this pre-radial polyhedron,
            # never the inner radial result, for the unchanged outer branch.
            poly = angular
        else:
            poly = box
            for index, literal in enumerate(literals):
                if _mask & (1 << index):
                    continue
                poly = K._clip(poly, K._plane(_literal_plane(literal, posed, cell, inner, scale)), clipping)
                if not poly:
                    break
            if exact_angular:
                angular = poly
        if inner and _loose_witness:
            angular_candidate = poly
        if inner and detail is not None:
            # The inner polyhedron of the literal (angular) planes alone,
            # before either radial plane. Only this part depends on the pose.
            # A cell that misses the shell returns above and reports nothing.
            detail['angular_inner_empty'] = not poly
        if radial_partial:
            for radial_index, plane in enumerate((
                    (*gradient, upper2+squared-(residual if inner else 0)),
                    (*(-q for q in gradient), -lower2-squared+(0 if inner else residual)))):
                poly = K._clip(poly, K._plane(plane), clipping)
                if inner and radial_index == 0 and minimum >= lower2:
                    # radial_partial plus the satisfied bottom boundary
                    # means an actual top crossing (early misses returned).
                    bottom_surrogate_candidate = poly
                elif inner and radial_index == 1 and poly is bottom_surrogate_candidate:
                    # The original bottom clip was an identity no-op.
                    # Its funded volume/witness below already use this
                    # exact object, so no strengthening is possible.
                    bottom_surrogate_candidate = None
        if not inner and angular_volume and poly is angular and repeat_volume is not None:
            # The same angular object is already retained by this leaf.
            # Its exact first result is already present in values.
            values.append(repeat_volume(poly, clipping, values[0]))
        else:
            values.append(K._volume_exact(poly, clipping))
        if inner:
            angular_volume = poly is angular
        if witness_point and inner and values[-1] > 0:
            # Positive convex inner volume guarantees this positive-weight
            # barycentre lies strictly inside its non-redundant faces. It is
            # inside TRUE radial/cone support, not only the thermal surrogate.
            point = K._barycentre_admitted(poly, clipping)
    if (detail is not None and level == 0 and not values[0] and values[1]
            and detail['angular_inner_empty']):
        certificate = _common_ray_cone_zero_volume(literals, constraints, time, time, level, arena, cell=cell)
        proof_key = 'common_ray_cone_zero_volume'
        if certificate is None:
            certificate = _clipped_voxel_edge_zero_volume(cell, literals, constraints, time, level, arena)
            proof_key = 'clipped_voxel_edge_zero_volume'
        if certificate is not None:
            detail[proof_key] = certificate
            return ((Q(0), Q(0)), None) if witness_point else (Q(0), Q(0))
    if (_loose_witness and witness_point and angular_candidate and
            not values[0] and values[1]):
        cube = _component_cube_from_poly(K, angular_candidate, layer, cell,
                                         literals, posed, _mask, clipping)
        if cube is not None:
            volume, point = cube
            # Preserve the original exact outer bound, strengthening only the
            # old zero lower bound with an independently certified inner cube.
            values[0] = volume
    if bottom_surrogate_candidate and values[1]:
        # The full original leaf, including late contact proofs and the
        # loose cube witness, has completed. This extra work is funded;
        # its refusal propagates and never falls back to an old result.
        clipping.work(16)
        stronger = K._volume_exact(bottom_surrogate_candidate, clipping)
        if stronger > values[0]:
            if witness_point:
                point = K._barycentre_admitted(bottom_surrogate_candidate, clipping)
            values[0] = stronger
    if (_shell_out is not None and radial_partial and exact_angular and angular
            and values[0] < values[1]):
        if not values[0]:
            cube = _component_cube_from_poly(K, angular, layer, cell, literals, posed, _mask,
                                             clipping, shell=(lower2, upper2))
            if cube is _EMPTY_SHELL:
                return (Q(0), Q(0)), None
            if cube is not None:
                values[0], point = cube
        if values[0]:
            from .shell_volume import shell_volume
            _shell_out[0] = shell_volume(angular, layer.bottom_radius_m, layer.top_radius_m, 96, clipping)
    if _tight_out is not None and values[0] != values[1] and poly is not box:
        # The loop ends on the outer polyhedron, which holds all of the true component in this cell.
        _tight_out[0] = K._tight_local_bounds(poly, cell, clipping)
    return (tuple(values), point) if witness_point else tuple(values)


def _padded_box_contained(cell, normal, error, offset, sign, arena):
    # For every x in the cell, |(n_true-n).x| <= error*sum_j max_cell|x_j|.
    # Max(-sign*n.x) <= -sign*offset-padding therefore proves the TRUE
    # halfspace contains the entire box. Every descendant is a subset of it;
    # the bit records this geometric fact, not equality of rounded poses.
    from atlas_shared.execution.budgets import _preserve_workspace
    arena.work(128)
    with ExitStack() as admitted:
        n = local = absolute = maximum = threshold = None
        low = high = None
        admitted.enter_context(V._work((*normal, error, offset, *cell._geometry()), arena.resource))
        try:
            absolute = Q(0)
            for i in range(3):
                low = cell.origin_m[i]+sum(cell.basis[i][j]*(cell.lower_m[j] if cell.basis[i][j] >= 0 else cell.upper_m[j]) for j in range(3))
                high = cell.origin_m[i]+sum(cell.basis[i][j]*(cell.upper_m[j] if cell.basis[i][j] >= 0 else cell.lower_m[j]) for j in range(3))
                absolute += max(abs(low), abs(high))
            n = tuple(-sign*q for q in normal)
            local = tuple(sum(n[i]*cell.basis[i][j] for i in range(3)) for j in range(3))
            maximum = sum(n[i]*cell.origin_m[i] for i in range(3))+sum(
                local[j]*(cell.upper_m[j] if local[j] >= 0 else cell.lower_m[j]) for j in range(3))
            threshold = -sign*offset-error*absolute
            return maximum <= threshold
        except BaseException as failure:
            _failure_owner = _preserve_workspace(failure, admitted)
            raise
        finally:
            n = local = absolute = maximum = threshold = None
            low = high = cell = normal = None


def _component_volume_certificate(layer, cell, literals, constraints, time, level, arena, *,
                                  detail=None, _clip_arena=None, mask=0, _cone_query=None,
                                  _loose_witness=False, _radial=None, _bounds_memo=None, _layer_squares=None,
                                  _tight_out=None, _initial_shell=False):
    """Volume enclosure, explicit point, inherited mask and independent witness.

    Bits prove whole-box containment in the TRUE angular halfspace. Descendant
    boxes inherit them; inexact poses must include their full error pad. The root
    and pose-detail calls keep the old zero-first path. Only clean single-sphere
    children use quadrature; all other cases retain the original enclosure.
    """
    clipping = arena if _clip_arena is None else _clip_arena
    if detail is not None:
        shell = [None] if _initial_shell else None
        bounds, point = _component_volume_leaf(layer, cell, literals, constraints, time, level,
            arena, witness_point=True, detail=detail, _clip_arena=clipping,
            _cone_query=_cone_query, _loose_witness=_loose_witness, _radial=_radial,
            _bounds_memo=_bounds_memo, _layer_squares=_layer_squares, _tight_out=_tight_out, _shell_out=shell)
        # Only the original inner polyhedron or cube witnesses physical support.
        witness = bounds[0]
        if shell is not None and shell[0] is not None:
            low, high = shell[0]
            bounds = max(witness, low), min(bounds[1], high)
            if bounds[0] > bounds[1]:
                raise V.VolumeError('disjoint radial shell and clipped component enclosures')
        return bounds, point, mask, witness
    radial_bounds = cell._radial_bounds() if _radial is None else _radial
    minimum, maximum = radial_bounds
    upper2 = _layer_square(layer, 1, arena, _layer_squares)
    if minimum >= upper2:
        return (Q(0), Q(0)), None, mask, Q(0)
    lower2 = _layer_square(layer, 0, arena, _layer_squares)
    if maximum <= lower2:
        return (Q(0), Q(0)), None, mask, Q(0)
    pair_squares = (lower2, upper2)
    zero_volume = False
    posed = {}
    geometry = cell._geometry()
    for index, (name, sign) in enumerate(literals):
        if mask & (1 << index):
            continue
        normal, error, offset = _component_point_pose(name, constraints[name], time, level, arena)
        posed[name] = (normal, error, offset)
        if error:
            continue  # D1: item 15 off (no padded containment for inexact poses, as r7)
        clipping.work(64)
        with V._work((*normal, offset, *geometry), clipping.resource, convert_values=False):
            # The literal means (-sign*n).x <= -sign*offset. Maximise this
            # linear functional over the Cartesian box in its exact frame.
            n = tuple(-sign*q for q in normal)
            local = tuple(sum(n[i]*cell.basis[i][j] for i in range(3)) for j in range(3))
            maximum = sum(n[i]*cell.origin_m[i] for i in range(3)) + sum(
                local[j]*(cell.upper_m[j] if local[j] >= 0 else cell.lower_m[j]) for j in range(3))
            if maximum <= -sign*offset:
                mask |= 1 << index
            elif not zero_volume and any(n):
                # Same exact functional; the least value on the box excludes
                # its positive-volume interior when it is >= the clip offset.
                # A zero normal could make equality all of space, so decline.
                # Admit the additional endpoint arithmetic before evaluating it.
                clipping.work(32)
                plane_minimum = sum(n[i]*cell.origin_m[i] for i in range(3)) + sum(
                    local[j]*(cell.lower_m[j] if local[j] >= 0 else cell.upper_m[j]) for j in range(3))
                zero_volume = plane_minimum >= -sign*offset
                del plane_minimum
    clipping.keep((mask,), objects=1)
    # Finish every active pose and containment admission before returning.
    # In particular, an earlier exclusion cannot conceal a malformed later
    # literal or its mandatory pose/containment resource refusal.
    if zero_volume:
        return (Q(0), Q(0)), None, mask, Q(0)
    if mask == (1 << len(literals))-1:
        answer = SQ.enclose(layer, cell, clipping)
        if answer is not None:
            bounds, witness, point, _ = answer
            if not witness and bounds[1]:
                # A positive integral bound is not an interior-point proof.
                # Try the old witness once; if still absent the driver must
                # keep subdividing or return an unmet result.
                old, point = _component_volume_leaf(layer, cell, literals, constraints, time, level,
                    arena, witness_point=True, _clip_arena=clipping, _posed=posed, _mask=mask, _radial=radial_bounds, _cone_query=_cone_query, _loose_witness=_loose_witness, _layer_squares=pair_squares)
                witness = old[0]
            return bounds, point, mask, witness
    bounds, point = _component_volume_leaf(layer, cell, literals, constraints, time, level,
        arena, witness_point=True, _clip_arena=clipping, _posed=posed, _mask=mask, _radial=radial_bounds, _cone_query=_cone_query, _loose_witness=_loose_witness, _layer_squares=pair_squares, _tight_out=_tight_out)
    return bounds, point, mask, bounds[0]


def _wall_failure_payload(support_record, query, budget, error, *, measure=None,
                          budget_scope='failed inner scratch has unwound'):
    """One failure-only wall replay contract for resource and precision refusals."""
    requests, arithmetic, tb = [], [], error.__traceback__
    while tb is not None:
        frame = tb.tb_frame
        if frame.f_code.co_name == '_admit_budgets':
            requests.append(dict(requested_bytes=frame.f_locals.get('count'),
                                 category=frame.f_locals.get('category')))
        if frame.f_code.co_name == '_work' and 'bits' in frame.f_locals:
            arithmetic.append(dict(input_bits=frame.f_locals['bits'], pairs=frame.f_locals.get('pairs')))
        tb = tb.tb_next
    return dict(support=support_record, query=query, measure=measure,
        exception_type=type(error).__name__, requested_reservations=requests,
        arithmetic_requests=arithmetic, budget_at_dispatch_unwind=budget.statistics(), budget_scope=budget_scope)


def _volume_outward(pair, quantum):
    """Pack outward, without erasing a positive volume's entire size scale.

    The absolute error allocation is a ceiling, not a minimum cell volume.
    If its grid would replace a sub-quantum upper bound by one whole quantum,
    keep 53 binary significant bits in that upper bound instead. The exponent
    is unbounded and all rounding is rational/outward: no positive volume is
    zeroed and no physical criterion changes. The lower bound and ordinary
    records retain their existing encoding. This only narrows an enclosure.
    """
    low, high = W._outward(pair, quantum)
    upper = pair[1]
    if quantum and 0 < upper < quantum:
        # _quantum(u, 2**50) <= u * 2**-52. Thus the extra upper
        # padding is < u * 2**-52, and below the absolute allocation.
        fine = W._quantum(upper, 1 << 50)
        high = W._outward((Q(0), upper), fine)[1]
    return low, high


class _ComponentVolumeStorage:
    """Reusable local slots plus exactly the currently queued leaf capacity.

    Four local slots cover root/parent/two children and their escaped answers;
    queued leaves have a separate charge. Replaced leaves never accumulate in
    the byte ledger. Predicate work remains cumulative on the original arena.
    """
    def __init__(self, arena):
        from atlas_shared.execution.budgets import _ResizableLease
        self.arena = arena
        self.local = {'cell': 0, 'answer': 0}
        self.queue = arena.stack.enter_context(_ResizableLease(
            arena.resource, category='component-volume-live-queue'))

    @staticmethod
    def size(values, objects):
        return V._keep_bytes(values, objects)

    def workspace(self, kind, values, objects):
        capacity = 4*self.size(values, objects)
        if capacity > self.local[kind]:
            self.arena.stack.enter_context(self.arena.resource.reserve(
                capacity-self.local[kind], category='component-volume-live-workspace'))
            self.local[kind] = capacity

    def push(self, queue, item):
        priority, serial, cell, depth, low, high, mask = item
        size = self.size((*cell._geometry(), priority, serial, depth, low, high, mask), 16)
        self.queue.resize(self.queue.count+size)
        # serial is unique, so ordering never compares cells or this charge.
        # On an exceptional partial heap mutation keep the admitted capacity
        # until the operation/error owner dies, rather than assume rollback.
        heapq.heappush(queue, (*item, size))

    def pop(self, queue):
        *item, size = heapq.heappop(queue)
        # Popped cell/answer aliases now belong to the prepaid local slots.
        self.queue.resize(self.queue.count-size)
        return item


def component_volume_bounds(support, logical_cell_id, *, endpoint, max_width_m3,
                            max_leaves, positive_witness=False, budget, relative_error=None, _funded=None):
    """Physical volume of the SAME convex component used by graph and heat.

    Positive witnesses are exact inner subsets of true geometry, never the
    thermal facet's positive volume. Unmet error/work bounds remain explicit.
    Explicit relative accuracy shares the same subdivision queue and requires
    both width limits before stopping; it never raises the caller's leaf ceiling.
    """
    from atlas_tectonics.integration.coupling.routing_views import RoutingArena, _decode_workspace
    with RoutingArena(budget) as arena:
        # Encoded ownership is separate from this actual decoded query input.
        # Reserve it BEFORE decode, including the record() identity field.
        arena.stack.enter_context(budget.reserve(4096+support.decoded_capacity,
                                               category='component-volume-decoded-input'))
        decoder = ExitStack()
        try:
            decoder.enter_context(budget.reserve(_decode_workspace(support._json),
                                                 category='component-volume-decoder'))
            record = support.record()
        except BaseException:
            arena.stack.callback(decoder.close)
            raise
        else:
            decoder.close()
        return _component_volume_bounds_decoded(support, logical_cell_id, record, arena,
            endpoint=endpoint, max_width_m3=max_width_m3, max_leaves=max_leaves,
            positive_witness=positive_witness, budget=budget, relative_error=relative_error, _funded=_funded)


def _component_longest_side(cell, arena, depth=None, _query=None):
    # Every depth-d descendant has the same local side lengths: all ancestors
    # at the same depth choose the same axis, then exactly halve it. Location
    # and refinement-queue order do not enter this effort-only rule.
    if _query is not None:
        if _query.split_axis_bits >> 128:
            return cast(int, depth) % 3
        if cast(int, depth) < 64:
            code = (_query.split_axis_bits >> (2*cast(int, depth))) & 3
            if code:
                return code-1
    from atlas_shared.execution.budgets import _preserve_workspace
    arena.work(16)
    with ExitStack() as admitted:
        widths = None
        admitted.enter_context(V._work((*cell.lower_m, *cell.upper_m), arena.resource))
        try:
            widths = tuple(b-a for a, b in zip(cell.lower_m, cell.upper_m, strict=True))
            longest = max(range(3), key=widths.__getitem__)
            if depth is None:
                return longest
            cyclic = depth % 3
            axis = longest if widths[longest] >= 2*widths[cyclic] else cyclic
            if _query is not None:
                # If all root sides differ by less than one halving, the
                # cyclic axis can never be a full halving too small at any
                # descendant. Preserve that entire original schedule.
                if depth == 0 and widths[longest] < 2*min(widths):
                    _query.split_axis_bits = 1 << 128
                elif depth < 64:
                    _query.split_axis_bits |= (axis+1) << (2*depth)
            return axis
        except BaseException as error:
            _failure_owner = _preserve_workspace(error, admitted)
            raise
        finally:
            widths = cell = None


def _component_split_failure(record, logical_cell_id, endpoint, width,
        max_leaves, positive_witness, relative_error, parent, depth, offset,
        arena, storage, error):
    # The caller has discarded obsolete child/list local aliases. The two
    # original child-cell slots now fund this fixed-size metadata graph, not
    # another copy of the decoded support or any new rational/hex encoding.
    # The other two local slots still cover the root and selected parent.
    metadata_bytes = 8192
    available = storage.local['cell']//2
    request = arithmetic = predicate = None
    if hasattr(error, 'requested_units'):
        predicate = dict(requested_units=error.requested_units,
                         category=error.category)
    tb = error.__traceback__
    while tb is not None:
        frame = tb.tb_frame
        name = frame.f_code.co_name
        if name == '_admit_budgets' and request is None:
            request = dict(requested_count=frame.f_locals.get('count'),
                           category=frame.f_locals.get('category'))
        elif name == '_work' and arithmetic is None and 'bits' in frame.f_locals:
            arithmetic = dict(input_bits=frame.f_locals['bits'],
                              pairs=frame.f_locals.get('pairs'))
        elif name == 'work' and predicate is None and frame.f_locals.get('self') is arena:
            predicate = dict(requested_units=frame.f_locals.get('count'),
                             category='curved-volume-work')
        tb = tb.tb_next
    frame = None
    return dict(schema='atlas.differential-component-split-failure.v1',
        failed_operation='component_split_axis_selection',
        recording_contract='borrowed exact Fraction geometry; encode only under a separately funded recorder',
        support=record,
        query=dict(logical_cell_id=logical_cell_id, endpoint=endpoint,
                   max_width_m3=width, max_leaves=max_leaves,
                   positive_witness=positive_witness, relative_error=relative_error),
        failed_split=dict(parent_cell=dict(lower_m=parent.lower_m, upper_m=parent.upper_m,
            origin_m=parent.origin_m, basis=parent.basis), depth=depth, pose_offset=offset),
        exception_type=type(error).__name__, requested_reservation=request,
        arithmetic_request=arithmetic, predicate_work_request=predicate,
        budget_at_split_unwind=dict(reserved_bytes=arena.resource.reserved_bytes,
            max_bytes=arena.resource.max_bytes, work_units=arena.work_units,
            max_predicate_work_units=arena.resource.max_predicate_work_units),
        funding=dict(category='component-volume-live-workspace',
                     reused_child_slot_bytes=available, metadata_limit_bytes=metadata_bytes),
        budget_scope='outer operation owner remains live; no child was attempted at this split')


def _encode_component_split_failure(payload, budget):
    # Explicit new recorder boundary. Historical component_volume_failure
    # reporters and their failed_leaf schema are untouched.
    from atlas_tectonics.integration.coupling.routing_views import _FailureOwner, _OwnedPayload
    raw = payload['failed_split']['parent_cell']
    query = payload['query']
    values = (*raw['lower_m'], *raw['upper_m'], *raw['origin_m'],
              *(v for row in raw['basis'] for v in row), query['max_width_m3'])
    if query['relative_error'] is not None:
        values += (query['relative_error'],)
    stack = ExitStack()
    owner = _FailureOwner(stack)
    stack.enter_context(V._work(values, budget))
    # Encoded support is borrowed, not recopied. The encoded result therefore
    # also retains the source diagnostic's original input/parent owner.
    stack.callback(lambda _source=payload: None)
    legacy = all(v in (-1, 0, 1) for row in raw['basis'] for v in row)
    cell = dict(schema='atlas.exact-cartesian-cell.v1' if legacy else 'atlas.exact-cartesian-cell.v2',
        lower_m=list(map(_qtext, raw['lower_m'])), upper_m=list(map(_qtext, raw['upper_m'])),
        origin_m=list(map(_qtext, raw['origin_m'])),
        basis=[[(int(v) if legacy else _qtext(v)) for v in row] for row in raw['basis']],
        number_encoding='rational-hex-v1',
        frame_rule='basis columns are local axes in sphere-centred Cartesian XYZ')
    encoded_query = dict(query, max_width_m3=_qtext(query['max_width_m3']))
    if query['relative_error'] is None:
        del encoded_query['relative_error']
    else:
        encoded_query['relative_error'] = _qtext(Q(query['relative_error']))
    encoded = dict(payload, schema='atlas.differential-component-split-replay.v1',
        recording_contract='JSON-compatible exact parent descriptor; not a failed_leaf record',
        query=encoded_query, failed_split=dict(payload['failed_split'], parent_cell=cell))
    return _OwnedPayload(encoded, owner)


def _wp20_zero_in_hull(vectors, arena):
    """Exact positive weights over <=4 rational 3-vectors summing to zero, or None."""
    from itertools import combinations
    vs = [v for v in vectors if any(v)]
    with V._work(tuple(q for v in vs for q in v), arena.resource, convert_values=False):
        for k in range(2, min(4, len(vs))+1):
            for subset in combinations(range(len(vs)), k):
                arena.work(64*k)
                pts = [vs[i] for i in subset]
                eqs = [[p[j] for p in pts] for j in range(3)]+[[Q(1)]*k]
                rhs = [Q(0), Q(0), Q(0), Q(1)]
                for rows in combinations(range(4), k):
                    if 3 not in rows:
                        continue
                    m = [list(eqs[r])+[rhs[r]] for r in rows]
                    singular = False
                    for c in range(k):
                        p = next((r for r in range(c, k) if m[r][c] != 0), None)
                        if p is None:
                            singular = True
                            break
                        m[c], m[p] = m[p], m[c]
                        for r in range(k):
                            if r != c and m[r][c] != 0:
                                f = m[r][c]/m[c][c]
                                m[r] = [a-f*b for a, b in zip(m[r], m[c])]
                    if singular:
                        continue
                    w = [m[r][k]/m[r][r] for r in range(k)]
                    if any(x < 0 for x in w):
                        continue
                    if all(sum(e*x for e, x in zip(eqs[r], w)) == rhs[r] for r in range(4)):
                        return [subset[i] for i in range(k)], w
    return None


def _wp20_corotating_zero(literals, constraints, arena):
    """WP20 exact Gordan certificate: co-rotating homogeneous literals with no interior.

    See the transform module docstring for the proof. Returns a certificate
    dict (never recorded in the measure) or None. Declines all other shapes.
    """
    groups, fixed = {}, []
    for name, sign in literals:
        if sign not in (-1, 1):
            continue
        path = _rigid_plane_path(constraints[name])
        if path is None:
            continue
        normal, theta, omega = path
        oriented = tuple(sign*q for q in normal)
        if not any(theta) and not any(omega):
            fixed.append((name, sign, oriented))
        else:
            groups.setdefault((theta, omega), []).append((name, sign, oriented))
    pools = []
    for (theta, omega), members in groups.items():
        axis = omega if any(omega) else theta
        if any(any(O._cross(axis, v)) for v in (theta, omega) if any(v)):
            continue
        pools.append(members+[m for m in fixed if not any(O._cross(axis, m[2]))])
    if len(fixed) >= 2:
        pools.append(fixed)
    for pool in pools:
        if not 2 <= len(pool) <= 16:
            continue  # bounded search: a larger pool declines (never forced)
        hit = _wp20_zero_in_hull([m[2] for m in pool], arena)
        if hit is not None:
            indices, weights = hit
            return dict(kind='exact-gordan-corotating-zero-volume',
                        literals=[[pool[i][0], pool[i][1]] for i in indices], weights=weights)
    return None


def _wp20_rotations(constraint):
    """(axis-containing structure, every rotation vector) of one literal, or None.

    Structure 'ray': an edge with one ray exactly parallel to every rotation, so
    the plane always contains that axis. 'normal': a rotated normal exactly
    perpendicular to its rotation. Snapshots add their own rotation vector.
    """
    rotations, inner = [], constraint
    while inner['kind'] == 'snapshot-rotated':
        rotations.append(_load_vec(inner['angular_velocity_rad_s']))
        inner = inner['constraint']
    if inner['kind'] == 'moving-ray-edge':
        directions = []
        for ray in inner['rays']:
            directions.append(_load_vec(ray['direction']))
            rotations.append(_load_vec(ray['angular_velocity_rad_s']))
            rotations.extend(w for w, _ in _history(ray.get('prior_rotations', ())))
        return 'ray', directions, rotations
    if inner['kind'] == 'rotated-normal':
        rotations.append(_load_vec(inner['angular_velocity_rad_s']))
        return 'normal', [_load_vec(inner['normal'])], rotations
    return None


def _wp20_axial_meridian_zero(literals, constraints, time, arena):
    """WP20 exact pole-contact certificate: planes containing the rotation axis.

    Every rotation is about one axis A (exactly parallel vectors). A literal whose
    plane contains A at all times (an edge with a ray parallel to A, or a rotated
    normal perpendicular to A) has a true normal perpendicular to A. If, at this
    endpoint time, three such oriented normals have 2-D barycentric determinants
    det(A,v,w), det(A,w,u), det(A,u,v) certified strictly of one sign over the
    original pose error boxes, 0 is strictly inside their convex hull in the plane
    perpendicular to A. Then only points on the axis line satisfy all three, so
    the component has zero 3-D volume (no face-area or flux claim).
    """
    meridian, axis = [], None
    for name, sign in literals:
        if sign not in (-1, 1):
            continue
        shape = _wp20_rotations(constraints[name])
        if shape is None:
            continue
        kind, vectors, rotations = shape
        moving = [w for w in rotations if any(w)]
        if not moving:
            continue
        if axis is None:
            axis = moving[0]
        if any(any(O._cross(axis, w)) for w in moving):
            return None
        if kind == 'ray' and not any(not any(O._cross(axis, d)) for d in vectors):
            continue
        if kind == 'normal' and O._dot(axis, vectors[0]) != 0:
            continue
        meridian.append((name, sign))
    if axis is None or not 3 <= len(meridian) <= 16:
        return None
    axis_box = tuple((q, q) for q in axis)
    for level in (0, 24):
        boxes = []
        for name, sign in meridian:
            normal, error, offset = _component_point_pose(name, constraints[name], time, level, arena)
            if offset:
                continue
            boxes.append((name, sign, tuple(tuple(sorted((sign*q-error, sign*q+error))) for q in normal)))
        from itertools import combinations
        for (n1, s1, u), (n2, s2, v), (n3, s3, w) in combinations(boxes, 3):
            arena.work(512)
            with V._work(tuple(q for box in (u, v, w) for pair in box for q in pair)+axis, arena.resource, convert_values=False):
                dets = (_dot_bounds(axis_box, _cross_bounds(v, w)), _dot_bounds(axis_box, _cross_bounds(w, u)),
                        _dot_bounds(axis_box, _cross_bounds(u, v)))
            if all(d[0] > 0 for d in dets) or all(d[1] < 0 for d in dets):
                return dict(kind='exact-axial-meridian-zero-volume', literals=[[n1, s1], [n2, s2], [n3, s3]],
                            level=level, determinant_bounds=dets)
    return None


# Optional bounded progress recorder (runner option; None = off, no effect).
_GEOMETRY_PROGRESS = None


def _require_component_id(component, logical_cell_id):
    if component is None or component['logical_cell_id'] != logical_cell_id:
        raise V.VolumeError('unknown physical support component')


def _component_shell_range(layer, cell, literals, constraints, time, level, arena):
    """Exact shell volume of the polyhedra just inside and just outside the posed planes."""
    from atlas_shared.execution.budgets import _preserve_workspace
    from .shell_volume import shell_volume
    K, scale, box, poly, found = B._resident(), [], None, None, []
    posed = {name: _component_point_pose(name, constraints[name], time, level, arena) for name, _ in literals}
    with B._ChildArena(arena) as scratch:
        try:
            box = K._owned_box(cell, scratch)
            # Without a pose error both polyhedra are the same one.
            for inner in ((True, False) if any(error for _, error, _ in posed.values()) else (True,)):
                poly = box
                for literal in literals:
                    poly = K._clip(poly, K._plane(_literal_plane(literal, posed, cell, inner, scale)), scratch)
                    if not poly:
                        break
                found.append(shell_volume(poly, layer.bottom_radius_m, layer.top_radius_m, 96, scratch) if poly else (Q(0), Q(0)))
            arena.keep((found[0][0], found[-1][1]), 2)
            return found[0][0], found[-1][1]
        except BaseException as error:      # its frames may still hold a polyhedron: keep that paid for
            _failure_owner = _preserve_workspace(error, scratch.stack)
            raise
        finally:
            box = poly = found = None


def _component_volume_bounds_decoded(support, logical_cell_id, record, arena, *,
        endpoint, max_width_m3, max_leaves, positive_witness, budget, relative_error, _funded=None, _checkpoint=None, _component_index=None,
        _geometry=None, _shared_geometry=None, _shared_cache=None, _end_shell=False):
    if _component_index is None:
        candidate_id = None
        component = next((c for c in record['components']
                          if (candidate_id := c['logical_cell_id']) == logical_cell_id), None)
        if component is None:
            raise V.VolumeError('unknown physical support component')
        if type(candidate_id) is not str or type(logical_cell_id) is not str:
            _require_component_id(component, logical_cell_id)
    else:
        component = record['components'][_component_index]
        _require_component_id(component, logical_cell_id)
    width = W._q(max_width_m3)
    if _GEOMETRY_PROGRESS is not None:
        _GEOMETRY_PROGRESS.start('endpoint', support.support_id, logical_cell_id, endpoint,
                                 literals=len(component['constraints']))
    if _geometry is not None:
        layer, cell = _geometry                     # the caller built this record's layer and box and still holds them
    elif _shared_geometry:
        layer, cell = _shared_geometry[0]
    else:
        layer_record = record['radial_layer']
        layer = V.RadialLayer(*(W._decode(layer_record[key]) for key in ('radius_m', 'top_depth_m', 'bottom_depth_m')), budget=budget)
        cell = V.CartesianCell.from_record(record['voxel'], budget=budget)
        if _shared_geometry is not None:
            _shared_geometry.append((layer, cell))
    time = Q(0) if endpoint == 'start' else W._decode(record['duration_s'])
    quantum = W._quantum(width, max_leaves)
    # Durable completed-query reuse has distinct provenance from a live worker.
    request = None
    if _checkpoint is not None and positive_witness is True and relative_error is None:
        from atlas_tectonics.integration.geometry.component_volume_parallel import request_for
        request = request_for(support, logical_cell_id, endpoint,
                              record[endpoint+'_time_s'], width, max_leaves)
        if _end_shell:
            request['end_shell'] = True
        resumed = _checkpoint.before(support, request, budget)
        if resumed is not None:
            return resumed
    # Optional endpoint adoption comes only after the unchanged mandatory
    # component/query/layer/cell/time/quantum prefix. Other modes stay serial.
    if _funded is not None and positive_witness is True and relative_error is None:
        from atlas_tectonics.integration.geometry.component_volume_parallel import request_for
        if request is None:
            request = request_for(support, logical_cell_id, endpoint,
                                  record[endpoint+'_time_s'], width, max_leaves)
        funded = _funded(request, budget)
        if funded is not None:
            from atlas_tectonics.integration.parallel.results import adopt
            return adopt(DifferentialMeasure, funded, budget)
    # The full root box plus outward packing must already fit the absolute
    # allowance. Relative targets and ordinary volume-only requests keep the
    # original algorithm. Each child is a subset; no accuracy target changes.
    loose_witness = (positive_witness and relative_error is None and
                     width >= 2*cell.volume_m3)
    initial_shell = (endpoint == 'start' and positive_witness and width > 0
                     and relative_error is not None and relative_error > 0)
    def outward(pair):
        if relative_error is None:
            return _volume_outward(pair, quantum)
        # A loose absolute request must not impose a rounding floor on local
        # accuracy, particularly for tiny positive components. Both grids are
        # outward; the new grid is never coarser. Also support requests tighter
        # than 53 significant bits, including exact (zero-error) requests.
        fine = min(W._quantum(pair[1], 1 << 50),
                   W._quantum(relative_error*pair[1], max_leaves))
        return _volume_outward(pair, min(quantum, fine))
    _end_shell = _end_shell and positive_witness and relative_error is None and not loose_witness
    layer_squares = [None, None]
    def measure_leaf(current_cell, level, arena, detail=None, mask=0, shrink=True):
        tight = [None] if shrink else None
        try:
            storage.workspace('cell', (*current_cell._geometry(), level, 2*max_leaves), 12)
            with B._ChildArena(arena) as scratch:
                answer = _component_volume_certificate(layer, current_cell, component['constraints'],
                    record['constraints'], time, level, arena, detail=detail,
                    _clip_arena=scratch, mask=mask, _cone_query=arena._component_ray_cache, _loose_witness=loose_witness,
                    _layer_squares=layer_squares, _tight_out=tight,
                    _initial_shell=initial_shell and level == 0)
                bounds, at, mask, witness_volume = answer
                packed = outward(bounds)
                # The leaf frame/polygons have returned. Admit every exact
                # escaped value BEFORE its clipping scratch is released.
                # Packed bounds/priority and tuple space cover the queue;
                # level and 2*max_leaves bound its depth/serial bit widths.
                storage.workspace('answer', (*bounds, *packed, packed[0]-packed[1], mask,
                                             witness_volume, *(at or ())), 8)
                tight = tight and tight[0]
                if tight:
                    # The tighter box takes a local cell slot before the scratch that holds its ends goes.
                    storage.workspace('cell', (*tight[0], *tight[1], *current_cell._geometry()[6:],
                                               level, 2*max_leaves), 12)
            if tight:
                tight = V.CartesianCell(*tight, current_cell.origin_m, current_cell.basis, budget=budget)
            return answer, packed, tight
        except Exception as error:
            # No result is issued. Retain bounded original operands so resource
            # failures can be replayed without rebuilding the accepted parent.
            try:
                requests, arithmetic, tb = [], [], error.__traceback__
                while tb is not None:
                    frame = tb.tb_frame
                    if frame.f_code.co_name == '_admit_budgets':
                        requests.append(dict(requested_bytes=frame.f_locals.get('count'),
                                             category=frame.f_locals.get('category')))
                    if frame.f_code.co_name == '_work' and 'bits' in frame.f_locals:
                        arithmetic.append(dict(input_bits=frame.f_locals['bits'],
                                               pairs=frame.f_locals.get('pairs')))
                    tb = tb.tb_next
                # The deepest frame leads back to this handler. Holding it made a
                # cycle that kept the failed leaf's polyhedra alive after the
                # error itself had been dropped, until a cyclic collection.
                frame = None
                error.component_volume_failure = dict(support=record,
                    query=dict(logical_cell_id=logical_cell_id, endpoint=endpoint,
                        max_width_m3=_qtext(width), max_leaves=max_leaves, positive_witness=positive_witness),
                    failed_leaf=dict(cell=V._cartesian_cell_record(current_cell), level=level),
                    exception_type=type(error).__name__, requested_reservations=requests,
                    arithmetic_requests=arithmetic, budget_at_leaf_unwind=budget.statistics(),
                    budget_scope='outer operation arena is still live; failed inner scratch has unwound')
                if relative_error is not None:
                    error.component_volume_failure['query']['relative_error'] = _qtext(Q(relative_error))
            except Exception as capture_error:
                tb = frame = None
                error.add_note('component_volume_failure capture failed: '+repr(capture_error))
            raise
    # Public wrapper owns decoded input, queue, output admission and failure
    # payload under ONE arena. Exiting this helper does not release it early.
    with nullcontext(arena):
        storage = _ComponentVolumeStorage(arena)
        arena._component_ray_cache = _ComponentRayCache(arena, _shared=_shared_cache)
        aggregate_peak = 0
        def retain_aggregate(low, high, witness):
            nonlocal aggregate_peak
            # Only growth of these live scalar slots is retained; old
            # totals are replaced. This remains physical byte accounting.
            values = (low, high, witness)
            size = V._keep_bytes(values)
            if size > aggregate_peak:
                delta = size-aggregate_peak
                if arena.lease is None:
                    arena.stack.enter_context(budget.reserve(delta, category='component-volume-aggregate'))
                else:
                    arena.lease.add(delta, category='component-volume-aggregate')
                aggregate_peak = size
        detail = {}
        (exact, witness_at, mask, root_witness), (low, high), root = measure_leaf(cell, 0, arena, detail)
        leaves, poses = 1, [0]
        if positive_witness and not exact[0] and exact[1]:
            # Neither empty nor given a positive inner subset: undecided by
            # the radial linearisation, which does not depend on the pose and
            # which halving resolves, or because the padded literal planes
            # alone leave no inner polyhedron (a gap, a contact or a sliver
            # narrower than their pose enclosure). Only the second is
            # escalated, and only while it lasts. A finer pose of the SAME
            # whole voxel proves a separated gap empty and can expose a sliver
            # when the inner radial slab is non-empty. Where the voxel
            # straddles the shell that slab is empty at every pose and the
            # sliver's positive subset is found by the halved children, which
            # inherit the finer pose level. All enclosures bound the one true
            # volume, so they are intersected. Each evaluation spends a leaf
            # of the ceiling.
            for finer in (16, 32):
                if leaves >= max_leaves or not exact[1] or exact[0] or not detail['angular_inner_empty']:
                    break
                again, at, mask, again_witness = measure_leaf(cell, finer, arena, detail, mask, False)[0]
                root = None  # one pose's box is not shared by the others: the children shrink instead
                leaves += 1; poses.append(finer)
                if again_witness > root_witness:
                    witness_at = at
                    root_witness = again_witness
                exact = (max(exact[0], again[0]), min(exact[1], again[1]))
        witness = root_witness if positive_witness else Q(0)
        if len(poses) > 1:
            low, high = outward(exact)   # poses were intersected: round the new pair
        retain_aggregate(low, high, witness)
        # The queue carries depth for pose precision; side lengths select the axis.
        # A leaf at depth d is posed at level d+offset.
        queue, serial, offset = [], 0, poses[-1]
        # serial is 0 only on the first turn: a root that already stops is never queued or charged.
        while (not serial or queue) and (high-low > width or positive_witness and not witness and high > 0 or
                relative_error is not None and high > 0 and (not low or high-low > relative_error*low)) and leaves < max_leaves:
            if not serial:
                storage.push(queue, (low-high, 0, root or cell, 0, low, high, mask))
                root = None
            # No waiting box can hold a larger inner polyhedron: the point is final, so the shell gives the volume.
            if _end_shell and witness and not any(item[5] > witness for item in queue):
                _end_shell = False
                a, b = _component_shell_range(layer, cell, component['constraints'], record['constraints'], time, offset, arena)
                a, b = outward((max(low, a), min(high, b)))
                if b-a <= width:
                    low, high = a, b
                    break
            if leaves == 16 and positive_witness and relative_error is None and not witness and not low and high:
                try:
                    proved = (_wp20_corotating_zero(component['constraints'], record['constraints'], arena) is not None or
                              _wp20_axial_meridian_zero(component['constraints'], record['constraints'], time, arena) is not None)
                except Exception as error:
                    error.add_note('WP20 zero-certificate attempt: '+str(dict(logical_cell_id=logical_cell_id,
                        endpoint=endpoint, support_id=support.support_id, leaves=leaves)))
                    raise
                if proved:
                    # WP20: the true component has zero 3-D volume (exact proof);
                    # its exact enclosure is [0, 0] and the query ends met.
                    low = high = Q(0)
                    break
            if _GEOMETRY_PROGRESS is not None:
                _GEOMETRY_PROGRESS.step(leaves, len(queue), low, high, witness, width, positive_witness)
            _, _, parent, depth, lo, hi, mask = storage.pop(queue)
            try:
                k = _component_longest_side(parent, arena)
            except Exception as error:
                # Retain the original owner even when only this traceback is
                # kept after RoutingArena has detached its exception owner.
                _split_failure_owner = getattr(arena, '_failure_owner', None)
                child = aa = bb = values = None
                try:
                    from atlas_tectonics.integration.coupling.routing_views import _OwnedPayload
                    payload = _component_split_failure(record,
                        logical_cell_id, endpoint, width, max_leaves, positive_witness,
                        relative_error, parent, depth, offset, arena, storage, error)
                    error.component_split_failure = _OwnedPayload(payload, _split_failure_owner)
                except BaseException:
                    # Optional diagnostic construction must never replace the
                    # original resource/arithmetic exception or its traceback.
                    pass
                raise
            middle = (parent.lower_m[k]+parent.upper_m[k])/2
            values = []
            for upper in (False, True):
                aa, bb = list(parent.lower_m), list(parent.upper_m)
                (aa if upper else bb)[k] = middle
                child = V.CartesianCell(tuple(aa), tuple(bb), parent.origin_m, parent.basis, budget=budget)
                (exact, candidate_at, child_mask, candidate_witness), (a, b), tight = measure_leaf(
                    child, depth+1+offset, arena, mask=mask)
                if positive_witness and candidate_witness > witness:
                    witness_at = candidate_at
                # Keep one explicit certificate, including parents whose
                # descendants replace them. Never add parent/child witnesses.
                witness = max(witness, candidate_witness) if positive_witness else witness
                serial += 1
                if a != b:
                    storage.push(queue, (a-b, serial, tight or child, depth+1, a, b, child_mask))
                values.append((a, b))
            low += sum(v[0] for v in values)-lo
            high += sum(v[1] for v in values)-hi
            retain_aggregate(low, high, witness)
            leaves += 1
        if witness and relative_error is None:
            # A shorter proven minimum, unless the range would then be too wide.
            step = Q(2)**(W._floor_log2(witness)-W.OWN_GAP_BITS)
            short = witness//step*step
            if high-max(low, short) <= width:
                witness = short
        low = max(low, witness)
        retain_aggregate(low, high, witness)
        result = dict(schema='atlas.differential-component-volume.v1', support_id=support.support_id,
            logical_cell_id=logical_cell_id, endpoint=endpoint, time_s=record[endpoint+'_time_s'],
            lower_m3=_qtext(low), upper_m3=_qtext(high), max_width_m3=_qtext(width),
            max_leaves=max_leaves, leaves=leaves,
            met=high-low <= width and (not positive_witness or high == 0 or witness > 0),
            positive_witness_m3=_qtext(witness), work_units=arena.work_units)
        if relative_error is not None:
            error = (high-low)/low if low else (Q(0) if not high else None)
            result.update(relative_error=_qtext(Q(relative_error)),
                relative_error_bound=None if error is None else _qtext(error),
                met=result['met'] and error is not None and error <= relative_error)
        if positive_witness and witness_at is not None:
            result.update(positive_witness_point_m=_store_vec(witness_at),
                positive_witness_point_rule='exact vertex barycentre of a positive-volume certified inner convex polyhedron')
        if len(poses) > 1:
            # Present only when used, so every other record keeps its bytes.
            result['whole_voxel_pose_levels'] = poses
        if _GEOMETRY_PROGRESS is not None:
            _GEOMETRY_PROGRESS.end(result)
    return _issue(DifferentialMeasure, result, budget)


def _transferred_collar_binding(body, funding, collar, budget, transfer):
    if body.get('collar_plan_id') == collar.plan_id:
        return True
    if transfer is None:
        return False
    from atlas_tectonics._private.integration.geometry.geometry_transfer import collar_binding_matches
    return collar_binding_matches(body, funding, collar, budget, transfer)


def _transferred_partition_binding(partition, header, funding, collar, budget, transfer):
    if header.get('collar_plan_id') == collar.plan_id:
        return True
    if transfer is None:
        return False
    if getattr(partition, '_compact', None) is None:
        from atlas_tectonics._private.integration.geometry.geometry_transfer import collar_binding_matches
        return collar_binding_matches(header, funding, collar, budget, transfer)
    from atlas_tectonics._private.integration.geometry.partition_native_patch import compact_view
    from atlas_tectonics._private.integration.geometry.geometry_transfer import collar_binding_matches_compact
    return collar_binding_matches_compact(compact_view(partition), funding, collar, budget, transfer)


def _merge_snapshot_step(layer_w_raw, dt_outer, collapsed, dt_mid):
    base = collapsed['constraint']
    if (dt_outer > 0 and dt_mid > 0 and type(base) is dict
            and base.get('kind') in ('rotated-normal', 'snapshot-rotated')):
        w_mid = _load_vec(collapsed['angular_velocity_rad_s'])
        w_base = _load_vec(base['angular_velocity_rad_s'])
        if len(w_mid) == 3 and len(w_base) == 3 and w_mid == w_base:
            total = dt_outer + dt_mid
            return dict(kind='snapshot-rotated', constraint=base,
                        snapshot_offset_s=_qtext(total),
                        angular_velocity_rad_s=layer_w_raw), total
    return None, None


def _collapse_snapshot_rotated(constraint):
    """Collapse adjacent coaxial constant-rate snapshot-rotated nesting without mutating inputs."""
    if type(constraint) is not dict or constraint.get('kind') != 'snapshot-rotated':
        return constraint
    first = constraint['constraint']
    if type(first) is not dict or first.get('kind') != 'snapshot-rotated':
        return constraint
    second = first['constraint']
    if type(second) is not dict or second.get('kind') != 'snapshot-rotated':
        if type(second) is not dict or second.get('kind') != 'rotated-normal':
            return constraint
        merged, _ = _merge_snapshot_step(
            constraint['angular_velocity_rad_s'],
            W._decode(constraint['snapshot_offset_s']),
            first,
            W._decode(first['snapshot_offset_s']),
        )
        return constraint if merged is None else merged
    layers = [constraint, first, second]
    node = second['constraint']
    while type(node) is dict and node.get('kind') == 'snapshot-rotated':
        layers.append(node)
        node = node['constraint']
    collapsed = node
    dt_mid = None
    changed = False
    for layer in reversed(layers):
        dt_outer = W._decode(layer['snapshot_offset_s'])
        if dt_mid is not None:
            merged, total = _merge_snapshot_step(
                layer['angular_velocity_rad_s'], dt_outer, collapsed, dt_mid)
            if merged is not None:
                collapsed, dt_mid, changed = merged, total, True
                continue
        collapsed = dict(layer, constraint=collapsed) if changed else layer
        dt_mid = dt_outer
    return collapsed


def _carried_partition_regions(parent_partition, step, old_time, retained_rows, compact_scope, collapsed=None):
    """``collapsed`` gains the key of each chart with a merged cut. Its slot fits in the region's own booking."""
    from atlas_tectonics._private.integration.geometry.live_partition_patch import carried_parent_supports
    regions = {}
    plate_rates = step['plate_angular_velocity_rad_s']
    omega_store = {}
    old_time_text = _qtext(old_time)
    with closing(carried_parent_supports(parent_partition, compact_scope)) as rows:
        for support_owner, get_meta, get_constraint in rows:
            retained_rows.keep(support_owner)
            r = support_owner.value
            plate = r['plate_id']
            omega_vec = omega_store.get(plate)
            if omega_vec is None:
                omega_vec = omega_store[plate] = _store_vec(_load_vec(plate_rates[plate]))
            has_meta = False
            source_key = radial_band = meta_owner = None
            for component in r['components']:
                identity = dict(parent_partition_id=parent_partition.partition_id,
                    parent_source_chart_id=r['source_chart_id'], parent_partition_path=component['partition_path'],
                    plate_id=plate, radial_layer=r['radial_layer'])
                # Content key: the parent partition id stays in parent_chart as provenance only.
                key = W._hash({k: v for k, v in identity.items() if k != 'parent_partition_id'})
                if key not in regions:
                    if not has_meta:
                        source_key, radial_band, meta_owner = get_meta()
                        if meta_owner is not None:
                            retained_rows.keep(meta_owner)
                        has_meta = True
                    constraints, literals = {}, []
                    for name, sign in component['constraints']:
                        # Fixed exclusions are spatial compartments, never material
                        # charts. The aligned-grid issuer removes whole voxels.
                        value, constraint_owner = get_constraint(name)
                        if constraint_owner is not None:
                            retained_rows.keep(constraint_owner)
                        merged = _collapse_snapshot_rotated(value)
                        if collapsed is not None and merged is not value:
                            collapsed.add(key)
                        constraints[name] = dict(kind='snapshot-rotated',
                            constraint=merged,
                            snapshot_offset_s=old_time_text, angular_velocity_rad_s=omega_vec)
                        literals.append((name, sign))
                    regions[key] = dict(source_chart_id=key, kind='inherited', source_key=source_key,
                        plate_id=plate, radial_band=radial_band, chart=key,
                        radial_layer=r['radial_layer'], source_constraint_chart=dict(constraints=constraints, literals=literals),
                        parent_owner_ray_ids=component['owner_ray_ids'], parent_cells={}, parent_chart=identity)
                    regions[key] = retained_rows.detach(regions[key])
                cells = regions[key]['parent_cells']
                at = ','.join(map(str, r['voxel_index']))
                cells[at] = component['logical_cell_id']
                retained_rows.cell()
            meta_owner = None
    return regions
