"""Explicit compact-support retention at native routing/scheduling boundaries.

Runtime helpers for the text edits in partition_routing_transform. Not a
replacement scientific issuer: native queries receive an actual native
DifferentialSupport with the identical canonical bytes (identity checked),
except exterior fixed-wall queries on proven _Memory-backed PartitionV2 RecordRef
handles via differential_geometry._enclose_v2_kept_wall, which bypass redundant
DifferentialSupport stream materialisation when its verified (record, cells)
decode is held in _support_records while preserving exact liveness/identity
checks, cancellation check, and per-call transient WorkBudget admission.
_Segment-backed PartitionV2, native-contacts, and NodeRef handles stay on their
full streaming/materialisation routes. Only retained routing definitions/handles
are DAG references. A failed query is replayed from the arena's prepaid
two-operand capacity, with no reservation after the refusal. Worker input copies
have their own retained charges; native source/request/result binding, transport
ceilings, worker adoption and cancellation are unchanged. A plain native support
or partition takes the original statements: no new decode, reservation or
retained object.
"""
from contextlib import ExitStack, contextmanager
import copy
from dataclasses import dataclass
import hashlib
import sys
import weakref
from typing import cast

from atlas_shared.execution.run_logging import emit
from atlas_tectonics._private.codecs import mesh_tables as M
from atlas_tectonics._private.integration.geometry import partition_native_patch as P
from atlas_tectonics._private.codecs.partition_tables import NodeRef, LIST, OBJECT, MAX_DEPTH
from atlas_tectonics.integration.resources import canonical_json as _canonical


HEADER = ('interval_id', 'start_time_s', 'end_time_s')
CONTINUATION_FIELDS = ('scope', 'interval_id', 'endpoint_network_id', 'end_time_s')


def _routing():
    from atlas_tectonics.integration.coupling import routing_views as R
    return R


@dataclass(frozen=True, slots=True, init=False, eq=False)
class CompactSupport:
    """Private retained reference, deliberately NOT a native issued support.

    Identity semantics (eq=False): the owned header holds a dict, and two
    handles of one support are distinct owners, not equal values.
    """
    _ref: NodeRef
    _resource: object
    support_id: str
    encoded_size: int
    decoded_capacity: int
    _header: object
    _owner: object

    def __init__(self, *args, **kwargs):
        raise TypeError('retain an actual native compact support')


def _bound_ref(support):
    """The validated compact reference of an actual native support, or None."""
    P._native()
    ref = getattr(support, '_compact_ref', None)
    from atlas_tectonics._private.codecs.record_views import RecordRef
    if isinstance(ref, RecordRef):
        origin = getattr(ref, '_partition', None)
        node, held = origin.support_entry(support.support_id)    # one freshness check
        ref._live()
        return ref
    return ref


def retain_compact_ref(ref, support_id, resource, *, encoded_size, decoded_capacity=None, header_values=None):
    """Build a slim CompactSupport handle from an authenticated compact ref."""
    partition = getattr(ref, '_partition', None)
    if P._is_v2(partition):
        # Only the ancestry actually retained by this handle uses the partition
        # allowance. Temporary exports and generic child borrows stay fixed.
        from atlas_tectonics._private.codecs.content_cache import Owned
        held, stack = {}, [ref._owner, ref._selection_owner]
        while stack:
            share = stack.pop()
            if isinstance(share, Owned) and id(share) not in held:
                held[id(share)] = share
                stack.append(share._parent)
        partition._carrier_pool.adopt(partition._index.value[1][support_id], held.values())
    owner = M._Allocation(resource, 4096)
    if header_values is None:
        exported = P._view_fields(ref._view, ref, HEADER)
        # The routing rows keep this handle for the whole interval. Keep plain copies of the three small
        # header values, charged at their measured size against the run budget, and release the field
        # exports (charged to the scope's fixed retained budget) and the fixed estimate once that is held.
        values = copy.deepcopy(exported.value)
        del exported
    else:
        values = copy.deepcopy({k: header_values[k] for k in HEADER if k in header_values})
    header = M.OwnedRow(values, (M._Allocation(resource, _plain_bytes(values)), ref._view))
    result = object.__new__(CompactSupport)
    for key, value in dict(_ref=ref, _resource=resource, support_id=support_id,
            encoded_size=encoded_size, decoded_capacity=decoded_capacity,
            _header=header, _owner=owner).items():
        object.__setattr__(result, key, value)
    return result


def retain_support(support):
    """Small owned handle for a compact native support; anything native else unchanged."""
    if type(support) is CompactSupport:
        return support
    ref = _bound_ref(support)
    if ref is None:
        return support
    size = getattr(support, 'encoded_size', None)    # a support decoded from columns has no canonical bytes
    return retain_compact_ref(ref, support.support_id, support._resource,
                              encoded_size=len(support._json) if size is None else size,
                              decoded_capacity=support.decoded_capacity)


def retain_compact_by_id(view, support_id):
    """Retain one slim CompactSupport handle by support_id without iterating all supports."""
    if P._is_v2(view):
        view.identity()
        index = view._index.value[1][support_id]
        ref = view.support(index)
        encoded_size = view._index.value[2][index].canonical_bytes
    else:
        a, b = 0, view.support_count
        while a < b:
            m = (a+b)//2
            if view.support_id(int(view._arrays['support.lookup'][m])) < support_id:
                a = m+1
            else:
                b = m
        if a >= view.support_count or view.support_id(int(view._arrays['support.lookup'][a])) != support_id:
            raise KeyError(support_id)
        ref = view.support(int(view._arrays['support.lookup'][a]))
        encoded_size = P._size(view, ref, P.MAX_NATIVE_SUPPORT_BYTES)
    try:
        return retain_compact_ref(ref, support_id, view.budget, encoded_size=encoded_size)
    except BaseException:
        from atlas_tectonics._private.codecs.record_views import RecordRef
        if isinstance(ref, RecordRef):
            ref.__exit__(*sys.exc_info())
        raise


def _plain_bytes(value):
    """Measured bytes of plain decoded JSON data; each object counted once, small shared ones included."""
    seen, total, stack = set(), 0, [value]
    while stack:
        item = stack.pop()
        if id(item) in seen:
            continue
        seen.add(id(item))
        kind = type(item)
        if kind is dict:
            stack.extend(item.keys())
            stack.extend(item.values())
        elif kind is list:
            stack.extend(item)
        elif kind not in (str, int, float, bool, type(None)):
            raise TypeError('plain decoded header data required, not %s' % kind.__name__)
        total += sys.getsizeof(item)
    return total


def _guard_charges(guard):
    """(budget, category, bytes) admitted by an entered reserve or try_reserve guard; None once it has exited.

    While entered, a reservation guard holds its admitted (budget, category) pairs and byte count directly on
    ``_charged``/``_count`` (or on its suspended generator frame for ``try_reserve``).
    """
    charged = getattr(guard, '_charged', None)
    if charged is not None:
        count = guard._count
        return [(node, label, count) for node, label in charged]
    frame = getattr(getattr(guard, 'gen', None), 'gi_frame', None)
    if frame is None:
        return None
    local = frame.f_locals
    return [(node, label, local.get('count')) for node, label in local.get('charged') or ()]


def _ownership_graph(handle):
    """Shares, base allocations and run-budget allocations reachable through a handle's ownership attributes.

    From handle._owner, the header's owner and handle._ref it follows RecordRef owners, selection owners and
    fields; OwnedRow owners; share allocations and parents; base-allocation dependencies; and plain containers.
    It never enters a record view or a budget, which are shared: a view's owner is reached as a share's
    allocation instead. It follows only tuple, list and dict containers and the types named here, so an
    allocation held behind a set, frozenset, weakref or any other object is not seen.
    """
    from atlas_tectonics._private.codecs.content_cache import Owned, _Allocation as Base
    from atlas_tectonics._private.codecs.record_views import RecordRef
    shares, bases, rows, seen = [], [], [], set()
    stack = [handle._owner, handle._header._owner, handle._ref]
    while stack:
        item = stack.pop()
        if item is None or id(item) in seen:
            continue
        seen.add(id(item))
        kind = type(item)
        if kind in (tuple, list):
            stack.extend(item)
        elif kind is dict:
            stack.extend(item.values())
        elif isinstance(item, Owned):
            shares.append(item)
            stack.extend((item._allocation, item._parent))
        elif kind is Base:
            bases.append(item)
            stack.extend(item.dependencies)
        elif kind is M._Allocation:
            rows.append(item)
        elif kind is M.OwnedRow:
            stack.append(item._owner)
        elif isinstance(item, RecordRef):
            stack.extend((item._owner, item._selection_owner, item._fields))
    return shares, bases, rows


def _run_allocation_problems(handle, name, allocation):
    charges = _guard_charges(allocation.guard)
    if charges is None:
        return ['%s allocation is released' % name]
    if not any(node is handle._resource and label == 'compact-mesh-owned' and count == allocation.size
               for node, label, count in charges):
        return ['%s allocation is not charged in full to the support budget' % name]
    return []


def _ownership_problems(handle, header_allocation):
    """The ownership half of retained_header_problems."""
    from atlas_tectonics._private.codecs.content_cache import Owned
    ref = handle._ref
    shares, bases, rows = _ownership_graph(handle)
    held, stack = {}, [getattr(ref, '_owner', None), getattr(ref, '_selection_owner', None)]
    while stack:
        share = stack.pop()
        if isinstance(share, Owned) and id(share) not in held:
            held[id(share)] = share
            stack.append(share._parent)
    problems = []
    expected = {key for key, share in held.items() if share._carrier is not None}
    reachable = {id(share) for share in shares if share._carrier is not None}
    if not expected:
        problems.append('the record reference holds no retained share')
    if reachable != expected:
        problems.append('%d carriers are reachable from the handle, but its record reference holds %d'
                        % (len(reachable), len(expected)))
    try:
        scope = ref.scope
        retained = scope.retained_budget
    except (RuntimeError, AttributeError) as error:
        return problems + ['record reference scope unavailable: %s' % error]
    for key in sorted(expected):
        carrier = held[key]._carrier
        charges = _guard_charges(carrier.context)
        pool = carrier._support_pool
        charged_budget = retained if pool is None else pool.budget
        partition = getattr(ref, '_partition', None)
        if P._is_v2(partition):
            if (pool is not partition._carrier_pool or pool is None or pool.scope is not scope or
                    carrier._support_index != partition._index.value[1].get(handle.support_id)):
                problems.append('a carrier has foreign partition or support pool attribution')
        elif pool is not None:
            problems.append('a carrier pool has no actual reference partition')
        if carrier.spec.purpose != 'owner-carrier' or carrier.scope is not scope:
            problems.append('a carrier is not an owner-carrier charge of the reference scope')
        elif not charges or not any(node is charged_budget and label == 'retained:owner-carrier'
                                    and count == carrier.spec.total_bytes for node, label, count in charges):
            problems.append('a carrier is released or not charged in full to the retained budget')
    if any(base.charge.spec.purpose == 'record-export' for base in bases):
        problems.append('a record-export allocation is reachable from the handle')
    extra = [row for row in rows if row is not handle._owner and row is not header_allocation]
    if extra:
        problems.append('%d other run-budget allocations are reachable; an export estimate may be retained'
                        % len(extra))
    if type(handle._owner) is not M._Allocation:
        problems.append('the handle does not own a run-budget allocation')
    else:
        problems.extend(_run_allocation_problems(handle, 'handle', handle._owner))
    return problems


def _key_problems(side, value):
    """The key-set problem of one side of the header comparison; [] when value is a dict with exactly HEADER."""
    if type(value) is dict and set(value) == set(HEADER):
        return []
    return ['%s keys %s are not exactly %s' % (
        side, sorted(map(repr, value)) if type(value) is dict else type(value).__name__, list(HEADER))]


def retained_header_problems(handle):
    """Problems with a retained CompactSupport; [] when its header and ownership graph are exactly as built.

    Header: the value is plain JSON data whose keys are exactly HEADER, and whose canonical JSON bytes equal those
    of the support record's fields, which must have exactly the HEADER keys too. It is owned by exactly (a live
    run-budget allocation charged in full to handle._resource at no less than the value's measured size, the
    view).
    Ownership graph (_ownership_graph): the carriers reachable from the handle are exactly those of the record
    reference's own owner and selection shares and their parents. Each is live and charged in full as
    'retained:owner-carrier' to the reference scope's retained budget. No reachable allocation is a record export.
    The only run-budget allocations reachable are the handle's fixed one and the header's, both live and charged
    in full to handle._resource. The end-of-pass check that no record-export reservation remains is separate.
    The check is diagnostic: _ownership_graph does not follow every kind of container (see its docstring), so []
    does not prove that nothing else is retained.
    Before the fresh read, the record reference must be usable as partition_native_patch._view_fields uses it:
    it has a view; a RecordRef gives its scope's run budget, and any other reference has a callable row(). A
    closed, scope-less or stand-in reference that fails there with RuntimeError or AttributeError is reported as
    unavailable, and the read and the value comparison are skipped; the header's keys and the ownership checks
    still run. An error raised inside the read itself propagates unchanged.
    """
    header = getattr(handle, '_header', None)
    if type(handle) is not CompactSupport or type(header) is not M.OwnedRow:
        return ['not a retained compact support header']
    problems, owner = [], header._owner
    allocation = owner[0] if type(owner) is tuple and owner else None
    if (type(owner) is not tuple or len(owner) != 2 or type(allocation) is not M._Allocation
            or owner[1] is not getattr(handle._ref, '_view', None)):
        problems.append('owner is not exactly (run-budget allocation, view); an export owner may be retained')
    if type(allocation) is M._Allocation:
        problems.extend(_run_allocation_problems(handle, 'header', allocation))
    try:
        real = _plain_bytes(header.value)
    except TypeError as error:
        problems.append(str(error))
        real = None
    if real is not None and type(allocation) is M._Allocation and allocation.size < real:
        problems.append('charge %d is below the measured %d bytes' % (allocation.size, real))
    from atlas_tectonics._private.codecs.record_views import RecordRef
    try:
        ref = handle._ref
        view = ref._view
        if isinstance(ref, RecordRef):
            _ = ref.scope.run_budget  # what _view_fields dereferences first
        elif not callable(ref.row):
            raise AttributeError('%s.row is not callable' % type(ref).__name__)
    except (RuntimeError, AttributeError) as error:
        problems.append('record reference unavailable: %s' % error)
        problems.extend(_key_problems('header', header.value))
    else:
        fresh = P._view_fields(view, ref, HEADER)
        try:
            problems.extend(_key_problems('header', header.value))
            problems.extend(_key_problems('support record', fresh.value))
            try:
                if _canonical(header.value) != _canonical(fresh.value):
                    problems.append('values differ from the support record')
            except (TypeError, ValueError) as error:
                problems.append('values are not canonical JSON: %s' % error)
        finally:
            del fresh
    problems.extend(_ownership_problems(handle, allocation))
    return problems


def support_fields(support, fields):
    """Owned selected fields; a plain native support pays one charged full decode."""
    if type(support) is CompactSupport:
        return P._view_fields(support._ref._view, support._ref, fields)
    ref = _bound_ref(support)
    if ref is not None:
        return P._view_fields(ref._view, ref, fields)
    return P.owned_support_record(support)


def support_header(support):
    """(interval_id, start_time_s, end_time_s) owner; a plain support is read as before."""
    if type(support) is CompactSupport:
        return support._header
    if getattr(support, '_compact_ref', None) is not None:
        return support_fields(support, HEADER)
    return M.OwnedRow(support.record(), None)


def as_native_with_record(support):
    """(native support, its owned decoded record) for a handle; others pass through."""
    if type(support) is not CompactSupport:
        return support, None
    D, ref = P._native(), support._ref
    from atlas_tectonics._private.codecs.record_views import RecordRef
    is_record = isinstance(ref, RecordRef)
    if is_record:
        ref._live()
        ref._view._live()
    else:
        ref._view._check()
    P._size(ref._view, ref, P.MAX_NATIVE_SUPPORT_BYTES)
    owned = (ref.export(max_logical_bytes=P.MAX_NATIVE_SUPPORT_BYTES, max_owned_bytes=256 << 20)
             if is_record else ref._view.legacy_record(ref))
    result = D._issue(D.DifferentialSupport, owned.value, support._resource)
    if result.support_id != support.support_id:
        raise ValueError('materialised native support identity differs')
    object.__setattr__(result, '_compact_ref', ref)
    if support.decoded_capacity is not None:
        object.__setattr__(result, '_decoded_capacity', support.decoded_capacity)
    return result, owned


def _verified_v2_ref(ref, resource, support_id, encoded_size, *, marked=True):
    """(live entry of its own partition, memory key). ``marked`` also needs the partition's proven
    mark, tested before the entry lookup so an unmarked handle pays for no identity check."""
    from atlas_tectonics._private.codecs.record_views import RecordRef, _Memory
    partition = getattr(ref, '_partition', None)
    if isinstance(ref, RecordRef) and P._is_v2(partition):
        ref._live()
        ref._view._live()
        if partition.budget is resource and ref._view is partition._record:
            index = partition._index.value[1].get(support_id)
            proven = getattr(partition, '_proven', None)
            if index is not None and (not marked or proven is not None and proven[index]):
                node, held = partition.support_entry(support_id)
                if (node == ref.index and held.sha256 == support_id and
                        held.canonical_bytes == encoded_size <= P.MAX_NATIVE_SUPPORT_BYTES):
                    memory_key = (('v2-memory-proven', id(partition._record), ref.index, support_id, encoded_size)
                                  if type(partition._record._columns) is _Memory else None)
                    return True, memory_key
    return False, None


def _stream_native_support(ref, identity, size, capacity, resource, *, proven=None, index=None, _v2_memo_key=None):
    """Issue a native DifferentialSupport directly from its bounded canonical stream."""
    D = P._native()
    retained = resource.reserve(8192+size, category='differential-geometry-retained')
    retained.__enter__()
    try:
        # Both stream implementations own their walk stack and chunk. The retained
        # lease funds the final bytes. Only the fixed writable buffer overlaps them.
        # Released on every exit, before the handle is issued or while a failure's traceback is live.
        with resource.reserve(4096+size, category='compact-mesh-owned'):
            raw, position = memoryview(bytearray(size)), 0
            def write(piece, raw=raw):
                nonlocal position
                end = position+len(piece)
                if end > size:
                    raise ValueError('materialised native support length differs')
                raw[position:end] = piece
                position = end
            try:
                from atlas_tectonics._private.codecs.record_views import RecordRef
                if isinstance(ref, RecordRef):
                    # The funded column renderer, not the per-chunk iter_json stream; same bound-before-copy.
                    ref._feed_json(write, raw=True)
                else:
                    parts = _iter_ref(ref)
                    try:
                        for piece in parts:
                            write(piece)
                    finally:
                        parts.close()
                if position != size:
                    raise ValueError('materialised native support length differs')
                encoded = bytes(raw)
            finally:
                # A failing renderer's traceback can still hold write(); its default view must not reach the buffer.
                raw.release()
                del raw, write
        if proven is not None:
            proven[index] = 1
        result = object.__new__(D.DifferentialSupport)
        attrs = dict(_json=encoded, _resource=resource, _support_id=identity, _compact_ref=ref)
        if capacity is not None:
            attrs['_decoded_capacity'] = capacity
        if _v2_memo_key is not None:
            attrs['_v2_memo_key'] = _v2_memo_key
        for key, value in attrs.items():
            object.__setattr__(result, key, value)
        weakref.finalize(result, retained.__exit__, None, None, None)
        return result
    except BaseException:
        retained.__exit__(None, None, None)
        raise


def as_native(support):
    if type(support) is not CompactSupport:
        return support
    ok, memory_key = _verified_v2_ref(
        support._ref, support._resource, support.support_id, support.encoded_size)
    if ok:
        return _stream_native_support(
            support._ref, support.support_id, support.encoded_size,
            support.decoded_capacity, support._resource, _v2_memo_key=memory_key)
    return as_native_with_record(support)[0]


class _ConstraintRef:
    """Lazy reference to one constraint inside a retained constraints RecordRef."""
    __slots__ = ('_constraints_ref', '_name')

    def __init__(self, constraints_ref, name):
        self._constraints_ref = constraints_ref
        self._name = name

    def export(self, *, max_logical_bytes, max_owned_bytes):
        if self._constraints_ref is None:
            raise RuntimeError('constraint reference is closed')
        with self._constraints_ref.field(self._name) as target:
            return target.export(max_logical_bytes=max_logical_bytes,
                                 max_owned_bytes=max_owned_bytes)

    def close(self):
        self._constraints_ref = None


def owned_constraint(value):
    """A retained DAG definition decoded and owned while borrowed; others unchanged."""
    from atlas_tectonics._private.codecs.record_views import RecordRef
    if isinstance(value, (RecordRef, _ConstraintRef)):
        return value.export(max_logical_bytes=P.MAX_NATIVE_SUPPORT_BYTES, max_owned_bytes=256 << 20)
    if type(value) is NodeRef:
        return value._view.legacy_record(value)
    return M.OwnedRow(value, None)


def wall(support, *args, **kwargs):
    return P._native().enclose_component_wall(as_native(support), *args, **kwargs)


@contextmanager
def _admit_bypassed_support(resource, size):
    with resource.reserve(8192+size, category='differential-geometry-retained'):
        _scratch = M._Allocation(resource, 4096+size)
        del _scratch
        yield


def exterior_wall(support, *args, **kwargs):
    D = P._native()
    if type(support) is CompactSupport:
        ok, memory_key = _verified_v2_ref(
            support._ref, support._resource, support.support_id, support.encoded_size)
        if ok:
            if memory_key is not None:
                hit = D._enclose_v2_kept_wall(
                    support, memory_key,
                    lambda: _admit_bypassed_support(support._resource, support.encoded_size),
                    *args, **kwargs)
                if hit is not None:
                    return hit
            return D.enclose_component_wall(
                _stream_native_support(
                    support._ref, support.support_id, support.encoded_size,
                    support.decoded_capacity, support._resource, _v2_memo_key=memory_key),
                *args, **kwargs)
        # An unmarked live entry (every handle of a freshly prepared partition): its decoded record is
        # kept under the entry's own key, so the next wall of this support decodes nothing. The record
        # kept is the one whose issue below hashed to this identity.
        ok, memory_key = _verified_v2_ref(
            support._ref, support._resource, support.support_id, support.encoded_size, marked=False)
        if ok and memory_key is not None:
            hit = D._enclose_v2_kept_wall(
                support, memory_key,
                lambda: _admit_bypassed_support(support._resource, support.encoded_size),
                *args, **kwargs)
            if hit is not None:
                return hit
            native = as_native_with_record(support)[0]
            object.__setattr__(native, '_v2_memo_key', memory_key)
            return D.enclose_component_wall(native, *args, **kwargs)
    return D.enclose_component_wall(as_native(support), *args, **kwargs)


class _KeptSupport:
    """A live in-memory PartitionV2 entry whose decoded record is held. The interface body reads a
    support's identity and its record only, so no bytes are rendered for it. It carries that record:
    should the store drop it during the call, the body is given the same decode, not a second one."""
    __slots__ = ('support_id', '_v2_memo_key', '_record')

    def __init__(self, support_id, memory_key, record):
        self.support_id, self._v2_memo_key, self._record = support_id, memory_key, record

    def record(self):
        return self._record


def _interface_operand(support, held):
    """The native support of an interface call, or its stand-in while the decode is held. The
    stand-in takes the reservation its rendering would have taken, for the length of the call."""
    if type(support) is not CompactSupport:
        return support
    entry = (support._ref, support._resource, support.support_id, support.encoded_size)
    # As exterior_wall: the proven mark first (an unmarked handle is refused there before any identity
    # check), then the unmarked live entry. Each entry is verified once.
    proven, memory_key = _verified_v2_ref(*entry)
    if not proven:
        memory_key = _verified_v2_ref(*entry, marked=False)[1]
    def issue():
        return (_stream_native_support(support._ref, support.support_id, support.encoded_size,
                                       support.decoded_capacity, support._resource, _v2_memo_key=memory_key)
                if proven else as_native_with_record(support)[0])
    if memory_key is None:
        return issue()
    kept = P._native()._kept_support_by_key(memory_key)
    if kept is not None:
        held.enter_context(_admit_bypassed_support(support._resource, support.encoded_size))
        return _KeptSupport(support.support_id, memory_key, kept[0])
    # Its decode is then held under the entry's own key, as exterior_wall holds it: the proven entry's
    # stream carries the key already, and the unmarked entry's issue hashed to this identity.
    native = issue()
    if not proven:
        object.__setattr__(native, '_v2_memo_key', memory_key)
    return native


def interface(support, logical_cell_id, constraint_name, **kwargs):
    """The interface measure of retained supports. For handles that are live entries of their own
    PartitionV2 a live dispatch is asked first, from the handles' own header, before either support is
    decoded: an answered contact decodes nothing here. Its worker ran the whole body on supports whose
    identities are the hashes of the bytes it was sent, and the dispatch compares those carried
    identities with this request before it answers. Unanswered, the serial body runs and does not ask
    again. Every other input converts first.

    ``_checkpoint`` is a store of completed interface measures, asked under the same one request and before
    the dispatch: a saved contact claims no worker and decodes nothing. The caller saves a completed miss."""
    saves = kwargs.pop('_checkpoint', None)
    saves = saves if hasattr(saves, 'interface_before') else None
    funded, other = kwargs.get('_funded'), kwargs.get('other_support')
    if (saves is not None or funded is not None) and not kwargs.get('_screen_only') and all(
            type(s) is CompactSupport and
            _verified_v2_ref(s._ref, s._resource, s.support_id, s.encoded_size, marked=False)[0]
            for s in ((support,) if other is None else (support, other))):
        D, header, budget = P._native(), support._header.value, kwargs['budget']
        other_cell = kwargs.get('other_logical_cell_id')
        request = D.interface_request(support.support_id, header['interval_id'], header['start_time_s'],
            header['end_time_s'], logical_cell_id, constraint_name, None if other is None else other.support_id,
            other_cell, D._qtext(D.W._q(kwargs['max_width_m3'])), kwargs['max_leaves'])
        answer = None
        if saves is not None:
            answer = saves.interface_before(support, other, request, budget)
            saves = None    # asked: the body below does not ask again
        if answer is None and funded is not None:
            answer = funded(request, budget)
            if answer is not None:
                from atlas_tectonics.integration.parallel.results import adopt
                answer = adopt(D.DifferentialMeasure, answer, budget)
            kwargs['_funded'] = None
        if answer is not None:
            if D._GEOMETRY_PROGRESS is not None:
                D._GEOMETRY_PROGRESS.start('interface', support.support_id, logical_cell_id, constraint_name,
                                           other=other_cell)
            return answer
    with ExitStack() as held:
        primary = _interface_operand(support, held)     # first, as the body reads them: the store's recency
        if other is support and type(support) is CompactSupport and getattr(primary, '_v2_memo_key', None) is not None:
            # A contact of one support with itself: the one operand serves both, under the second's reservation.
            held.enter_context(_admit_bypassed_support(other._resource, other.encoded_size))
            kwargs['other_support'] = primary
        elif type(other) is CompactSupport:
            kwargs['other_support'] = _interface_operand(other, held)
        if saves is not None:
            kwargs['_checkpoint'] = saves   # handles the lookup above could not serve: the body asks, once
        return P._native().enclose_component_interface(primary, logical_cell_id, constraint_name, **kwargs)


def project_compact(rows, support):
    """One native decoded input; retain only small rows and DAG references.

    The original two-graph/decoder admission already covers this input. The
    projected descendants have the same explicit operation-local lease as the
    original RoutingViews, but no complete constraint definition is retained.
    """
    R = _routing()
    D = P._native()
    views = rows._views
    handle = retain_support(support)
    record = support.record()
    source, parts = record['constraints'], record['components']
    with views._budget.reserve(65536+256*(len(source)+len(parts)+len(record)+1),
                               category='compact-routing-project'):
        used = set()
        item_memo = {}
        shape_keys = {}
        for part in parts:
            for name, _sign in part['constraints']:
                used.add(name)
            shape_keys[part['logical_cell_id']] = D._shape_key(source, part['constraints'], memo=item_memo)
        from atlas_tectonics._private.codecs.record_views import RecordRef
        definitions = {}
        constraints_ref = None
        is_record_ref = isinstance(handle._ref, RecordRef)
        if is_record_ref:
            constraints_ref = handle._ref.field('constraints')
        try:
            if is_record_ref:
                for name, value in source.items():
                    if name in used:
                        R._json_definition(value)
                        definitions[name] = _ConstraintRef(constraints_ref, name)
            else:
                root = handle._ref.field('constraints')
                for name, value in source.items():
                    if name in used:
                        R._json_definition(value)
                        definitions[name] = root.field(name)
            projected = [{k: v for k, v in part.items() if k in R._PART} for part in parts]
            view = {k: (definitions if k == 'constraints' else projected if k == 'components' else v)
                    for k, v in record.items() if k in R._ROW}
            view['_shape_keys'] = shape_keys
            shell = {k: v for k, v in view.items() if k != 'constraints'}
            capacity = 4096+R._width(shell)+256*(len(view)+len(projected)+len(definitions))
            capacity += sum(R._width(name) for name in definitions)
            # Atomic admission: nothing below is mutated if this refuses.
            views._lease.add(capacity, category='routing-view-retained')
        except BaseException:
            for item in definitions.values():
                if hasattr(item, 'close'):
                    item.close()
            if constraints_ref is not None:
                constraints_ref.__exit__(*sys.exc_info())
            raise
        if constraints_ref is not None:
            def _close_constraints_ref(*args):
                for item in definitions.values():
                    item.close()
                if args and args[0] is not None:
                    return constraints_ref.__exit__(*args)
                constraints_ref.close()
                return False
            views._stack.push(_close_constraints_ref)
        views._stats['view_bytes'] += capacity
        views._stats['projected_supports'] += 1
        rows._handles[handle.support_id] = handle
        return view


def _prepaid_decode(view, node):
    """Private decoder; caller MUST hold the actual live diagnostic owner.

    No NodeRef.row/field/scalar calls here: those correctly reserve for ordinary
    reads, which would be wrong after a failure. Expanded children are decoded
    independently, matching the graph capacity counted from native JSON bytes.
    """
    from atlas_tectonics._private.codecs.record_views import CompactRecord
    if type(view) is CompactRecord:
        view._live()
        return _prepaid_generic(view, node)
    view._check()
    kind = int(view._arrays['node.kind'][node])
    if kind not in (LIST, OBJECT):
        return view._scalar(node)
    lo, hi = view._bounds(node)
    children = view._arrays['edge.child']
    if kind == LIST:
        return [_prepaid_decode(view, int(children[i])) for i in range(lo, hi)]
    return {view._text(int(view._arrays['edge.key'][i])): _prepaid_decode(view, int(children[i]))
            for i in range(lo, hi)}


def _prepaid_generic(view, node):
    """In-memory scalar/graph decode under the arena's original prepaid owner.

    No owner, column page, stream buffer or admission is created here. The
    expanded graph is the same graph counted from the native issued bytes.
    Persisted columns deliberately cannot reach this function.
    """
    from atlas_tectonics._private.codecs import record_tables as T
    kind, payload = view._v('node.kind', node), view._v('node.payload', node)
    if kind == T.OBJECT:
        start, _ = view._range('shape', view._v('node.shape', node))
        return {view._token(view._v('shape.key', start+i)):
                _prepaid_generic(view, view._child(node, i)) for i in range(view._size(node))}
    if kind in (T.ARRAY, T.RATIONAL):
        return [_prepaid_generic(view, view._child(node, i)) for i in range(view._size(node))]
    if kind == T.TEXT:
        return view._token(payload)
    if kind == T.HEX:
        return b''.join(view._hex(payload))[1:-1].decode('ascii')
    if kind == T.IDENT:
        return b''.join(view._bytes('id.bytes', 32*payload, 32*(payload+1))).hex()
    return (None if kind == T.NULL else bool(payload) if kind == T.BOOL else
            view._int(payload) if kind == T.INTEGER else view._v('float.value', payload))


def diagnostic(rows, key):
    """A failed query's complete support record, from prepaid capacity only.

    Only while the rows' RoutingArena is still building its refusal (its
    failure owner live). The payload keeps that owner, as the arena's own
    failure payloads do, so its charges outlive neither the error nor it.
    """
    R = _routing()
    owner = getattr(getattr(rows, '_arena', None), '_failure_owner', None)
    if key not in rows._diagnostics:
        handle = rows._handles[key]
        rows._diagnostics[key] = R._OwnedPayload(_prepaid_decode(handle._ref._view, handle._ref.index), owner)
    return rows._diagnostics[key]


def _cache_key(support):
    ref = cast(NodeRef, support._ref if type(support) is CompactSupport else getattr(support, '_compact_ref', None))
    # The cached handle retains its view, so this id cannot be reused while cached.
    return id(ref._view), ref.index


def _iter_ref(ref):
    """Borrow one bounded canonical chunk while its explicit owner is live."""
    from atlas_tectonics._private.codecs.record_views import RecordRef
    if isinstance(ref, RecordRef):
        with ref.iter_json() as stream:
            for part in stream:
                with part:
                    yield part.value
    else:
        yield from ref._view.iter_legacy_json(ref)


def issue_compact_operand(view, index, node, size, capacity):
    """Issue the originally admitted support from its bounded canonical stream."""
    identity = view.support_id(index)
    ref = view.support(index)
    proven = None
    if P._is_v2(view):
        view.identity()
        proven = getattr(view, '_proven', None)    # None: test_inventory_compact's _View double
    try:
        return _stream_native_support(ref, identity, size, capacity, view.budget, proven=proven, index=index)
    except BaseException:
        from atlas_tectonics._private.codecs.record_views import RecordRef
        if isinstance(ref, RecordRef):
            ref.__exit__(*sys.exc_info())
        raise


def _trace_parts(view, index=None):
    if not P._is_v2(view):
        yield from view.iter_legacy_json(None if index is None else view.support(index))
        return
    ref = view.root() if index is None else view.support(index)
    try:
        yield from _iter_ref(ref)
    finally:
        ref.close()


def rolling_facts(rolling, support):
    """_Rolling._facts for a compact support: one entry per support node, holding its handle."""
    key = _cache_key(support)
    found = rolling.identities.get(key)
    if found is None:
        if len(rolling.identities) >= rolling.cached:
            rolling.identities.clear()
        held = retain_support(support)
        found = rolling.identities[key] = [held, held.support_id, False]
    return found


def batch_facts(session, support, transport):
    """BatchParallelSession._support_facts from the owned header; no support decode."""
    key = _cache_key(support)
    held = session._facts.get(key)
    if held is None:
        kept = retain_support(support)
        record = kept._header.value
        entry = (kept, (kept.support_id, record['interval_id'],
            record['start_time_s'], record['end_time_s'], transport(kept) is not None))
        return session._cache_facts(key, entry)[1]
    return held[1]


def compact_screen_bytes(support, max_bytes):
    """The issued bytes of a compact support for a screen: no handle is issued and no budget is charged.
    Its one copy, to be decoded and dropped by the caller."""
    if type(support) is not CompactSupport:
        raise TypeError('compact support handle required')
    from atlas_tectonics._private.codecs.record_views import RecordRef
    ref, size = support._ref, support.encoded_size
    if not 0 < size <= max_bytes:
        raise ValueError('complete issued support bytes differ')
    if isinstance(ref, RecordRef):
        ref._live()
        ref._view._live()
    else:
        ref._view._check()
    raw, at = bytearray(size), 0
    parts = _iter_ref(ref)
    try:
        for piece in parts:
            end = at+len(piece)
            if end > size:
                raise ValueError('materialised native support length differs')
            raw[at:end] = piece
            at = end
    finally:
        parts.close()
    if at != size:
        raise ValueError('materialised native support length differs')
    return raw


def compact_transport(support, maximum, storage):
    """The native transport() size filters, from sizes counted on the issued bytes."""
    if type(support) is not CompactSupport:
        raise TypeError('compact support handle required')
    if support.encoded_size <= maximum and support.decoded_capacity+65536+4*support.encoded_size <= storage//4:
        return support.support_id, support.encoded_size
    return None


class InputMap(dict):
    """Exact issued bytes per input name, plus the owners those bytes need.

    A handle is streamed once into an exact copy under its own retained charge
    (length and SHA-256 checked against its identity) only after the unchanged
    transport filter accepts it. A temporary native support of a compact
    partition is kept, so its issue lease outlives the borrowed bytes. A plain
    native support is stored exactly as before. Owners live as long as the map
    (the job or batch, until it finishes, retires or closes).
    """
    def __init__(self, maximum, storage):
        super().__init__()
        self._limits, self._owners, self._deferred = (maximum, storage), [], {}

    def defer(self, name, support):
        """Name a handle whose exact bytes its user already holds: copied only if take() is asked."""
        self[name], self._deferred[name] = None, support

    def take(self, name):
        if name in self._deferred:
            self.add(name, self._deferred.pop(name))
        return self[name]

    def add(self, name, support):
        if type(support) is not CompactSupport:
            if getattr(support, '_compact_ref', None) is not None:
                self._owners.append((None, support))
            self[name] = support._json
            return
        ref, size = support._ref, support.encoded_size
        retained = M._Allocation(support._resource, 4096+size)
        # Byte buffer, its immutable copy, the largest scalar and the walk stack.
        scratch = M._Allocation(support._resource, 65536+2*size+
                                2*getattr(ref._view, '_max_scalar', 0)+512*MAX_DEPTH)
        raw, position = bytearray(size), 0
        from atlas_tectonics._private.codecs.record_views import RecordRef
        parts = _iter_ref(ref) if isinstance(ref, RecordRef) else ref._view._iter(ref.index)
        for piece in parts:
            end = position+len(piece)
            raw[position:end] = piece
            position = end
        encoded = bytes(raw)
        del raw
        self._owners.append((retained, support))
        self[name] = encoded
        del scratch


def compact_continuation_state(partition, spatial_state):
    """Whether the continuation must read a compact partition or indexed material state."""
    indexed = sys.modules.get('atlas_tectonics._private.integration.geometry.spatial_indexed_patch')
    return (getattr(partition, '_compact', None) is not None or indexed is not None and
            type(getattr(spatial_state, '_snapshot', None)) is indexed.IndexedSpatialSnapshot)


def continuation_records(current, partition, prior, spatial_state):
    """(geo, part, accepted, material_state, owner), read in the original order.

    A compact partition yields only the four fields the continuation checks;
    the material record is the indexed logical record (or record() as before).
    Keep the returned owner while part is borrowed.
    """
    from atlas_tectonics._private.integration.geometry.spatial_indexed_patch import logical_record
    geo = current.record()
    if getattr(partition, '_compact', None) is None:
        part, owner = partition.record(), None
    else:
        owner = P.partition_fields(partition, CONTINUATION_FIELDS)
        part = owner.value
    accepted = prior.record()
    return geo, part, accepted, logical_record(spatial_state), owner


def retain_compact_trace(number, partition, volume_map, arguments, budget, *, name, scope):
    """Stream the original diagnostic shape, never reconstruct all supports.

    Diagnostic only: every Exception, including a refused view or budget, is
    printed and the workflow continues; a BaseException removes only the new
    incomplete file and propagates. Exclusive creation never replaces a file.
    Decompressed bytes equal the legacy _retain_failure capture.
    """
    import gzip
    import json
    import os
    from pathlib import Path
    from atlas_shared.execution.profiling import diagnostic_captures_enabled
    folder = os.environ.get('ATLAS_FOCUSED_ARTIFACT_DIR')
    if not folder or not diagnostic_captures_enabled():
        return
    try:
        view = P.compact_view(partition)
        if view is None or view.budget is not budget:
            raise ValueError('actual same-budget compact trace partition required')
        if number is None:
            number = 1+sum(1 for _ in Path(folder).glob(name+'-*.json.gz'))
        target = Path(folder)/('%s-%02d.json.gz' % (name, number))
        # Gzip buffers, largest scalar, retained map decode and its encoder.
        # No reservation proportional to the expanded partition/support graph.
        owner = M._Allocation(budget, 262144+4*getattr(view, '_max_scalar', 0)+
                              16*len(volume_map._record)+8*M._width(arguments))
        mapped = volume_map.record()
        encoder = json.JSONEncoder(sort_keys=True, separators=(',', ':'), allow_nan=False)
        def encode(value):
            for chunk in encoder.iterencode(value):
                yield chunk.encode('ascii')
        raw = target.open('xb')
        try:
            with raw, gzip.GzipFile(fileobj=raw, mode='wb', mtime=0) as stream:
                stream.write(b'{"arguments":')
                for piece in encode(arguments):
                    stream.write(piece)
                stream.write(b',"partition":')
                for piece in _trace_parts(view):
                    stream.write(piece)
                stream.write(b',"scope":')
                for piece in encode(scope):
                    stream.write(piece)
                stream.write(b',"supports":[')
                for i in range(view.support_count):
                    if i:
                        stream.write(b',')
                    for piece in _trace_parts(view, i):
                        stream.write(piece)
                stream.write(b'],"volume_map":')
                for piece in encode(mapped):
                    stream.write(piece)
                stream.write(b'}')
        except BaseException:
            raw.close()
            target.unlink()
            raise
        del owner
    except Exception as error:
        emit('WARNING', f'Trace inputs not retained ({name}): {type(error).__name__} {error}')
