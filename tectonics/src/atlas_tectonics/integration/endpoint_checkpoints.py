"""Completed-query restart for a live context with declared build provenance.

An OS lock serialises durable writers. A context with no declared build
computes normally without opening, reading or publishing a durable query cache.
SPDX-License-Identifier: AGPL-3.0-only
"""
from contextlib import ExitStack, contextmanager
from concurrent.futures import CancelledError
import hashlib
import json
import os
import re
import secrets
import stat
import struct
from time import perf_counter
from typing import cast

from atlas_tectonics.integration.resources import canonical_json, json_sha256
from atlas_shared.errors import AtlasError
from atlas_shared.execution import save_points as SP
from atlas_tectonics.integration.geometry import differential_geometry as G
from atlas_tectonics.integration.parallel.binding import REQUEST_FIELDS, capture_runtime, request_fields
from atlas_tectonics.integration.parallel.results import (
    _interface_facts, raw_capacity, validation_capacity,
)
from atlas_tectonics.integration.geometry.component_volume_batch import _QueryArena, _QueryFailureOwner
from atlas_shared.execution.budgets import MemoryLimitError, WorkBudget, _GrowingLease, _ResizableLease
from atlas_shared.execution import process_meter as METER


HEADER = struct.Struct('<8sII32s32s')
MAGIC = b'ATECP01\n'
MAX_BINDING = 32768
MAX_PAYLOAD = 1 << 20
OWNER_BYTES = 262144
SCHEMA = 'private.completed-endpoint-query.v1'
ENCLOSURE_SCHEMA = 'private.completed-enclosure.v1'
MAX_ENCLOSURE_INDEX = 16 << 20
# What each family of saved results promises. A landing that changes the numbers a family produces raises
# that family's contract, which retires its saves; the package version is in no key.
ENDPOINT_QUERY_CONTRACT = 'atlas.endpoint-query-save.v1'
INTERFACE_QUERY_CONTRACT = 'atlas.moving-interface-save.v3'
ENCLOSURE_SAVE_CONTRACT = 'atlas.spatial-ale-enclosure-save.v1'
# #91 Slice 3: the certified interval solution (final trace audit and exact closure) after the enclosure. It sits
# with the enclosure in this store, so keeps_enclosure keeps or sets aside both; its key names no package version.
SOLUTION_SCHEMA = 'private.completed-interval-solution.v1'
SOLUTION_SAVE_CONTRACT = 'atlas.interval-solution-save.v1'
# The contracts whose results the builds before these keys also produced: only while a family is still at
# this contract may a named earlier build's saves of it be read.
LEGACY_CONTRACTS = {'query': 'atlas.endpoint-query-save.v1', 'enclosure': 'atlas.spatial-ale-enclosure-save.v1'}
INTERFACE_SCHEMA = 'private.completed-interface-query.v1'
INTERFACE_LOG = dict(magic=b'ATEIF01\n', commit_magic=b'ATEICMT\n', max_binding=MAX_BINDING, max_payload=MAX_PAYLOAD)
INTERFACE_SUFFIX = '.interfaces.cache'
# Earlier builds named these caches .log. They are still read, and an interface file a checkpoint names keeps its name.
OLD_INTERFACE_SUFFIX = '.interfaces.log'
QUERY_LOG = dict(magic=b'ATEQR01\n', commit_magic=b'ATEQCMT\n', max_binding=MAX_BINDING, max_payload=MAX_PAYLOAD)
QUERY_SUFFIX = '.queries.cache'
_QUERY_SEGMENT_RE = re.compile(r'^([0-9a-f]{64})(?:\.([0-9]+))?\.queries\.(?:cache|log)$')
_FAMILY_SEGMENT_RE = re.compile(r'^([0-9a-f]{64})\.([0-9]+)\.([a-z0-9_-]+)\.(?:cache|log)$')
_BLOB_FAMILIES = ('pressure', 'transport')
_STAGE_FILE_RE = re.compile(r'^\.(?:' + '|'.join(sorted(_BLOB_FAMILIES)) + r')-[0-9]+-[0-9a-f]{16}\.(?:data|index)\.stage$')
SCRATCH_BYTES = 8 << 20
LEGACY_ENTRY_BYTES = 192
LOG_INDEX_ENTRY_BYTES = 320
INDEX_BASE_BYTES = 4096
INDEX_RESERVE_STRIDE = 64
# Publish completed misses in bounded groups.
HOLD_ENTRIES = 64
# 64 x 22,096, the median work_units of the b0 interval's 7,181 completed
# records: a costly record publishes at once, alone if need be. No clock.
HOLD_WORK = 64*22096


class CheckpointRefused(ValueError, AtlasError):
    """An existing entry cannot establish safe completed-query reuse."""


def _room(held, budget, count, category):
    """Room for an optional save or its speculative restore: a ledger without it is a miss, counted as no
    refusal and revoking no other owner."""
    if not held.enter_context(budget.try_reserve(count, category=category)):
        raise CheckpointRefused('no room on the ledger for '+category)


def _work_units(budget, *, peak=False):
    """The work ledger's reserved units now, or its peak."""
    return budget.statistics()['predicate_work']['peak_reserved_units' if peak else 'reserved_units']


def _ledger_limits(budget):
    result = []
    while budget is not None:
        result.append([budget.max_bytes, budget.max_predicate_work_units])
        budget = budget._parent
    return result


def _decoded(payload, arena):
    # Reserved before json.loads, under the query arena's existing failure ownership. The entry was
    # written whole under its binding's key by this store's writer; its scalars are read by the issuer.
    arena.stack.enter_context(arena.resource.reserve(
        validation_capacity(payload), category='endpoint-checkpoint-validation'))
    return json.loads(payload)


def _family_marks(family):
    tag = hashlib.sha256(family.encode('ascii')).digest()
    return dict(magic=b'ATF0'+tag[:4], commit_magic=b'ATFC'+tag[:4])


def _allow_optional_budget_skip(budget, parent_budget):
    for item in (budget, parent_budget):
        if item is not None:
            meter = METER.active(item)
            if meter is not None and meter.failed:
                return False
    return True


def pack_blob_parts(parts, fields):
    """Pack named byte payloads and raw float64 arrays into one contiguous buffer."""
    part_specs, field_specs, chunks = [], [], []
    for name, raw in parts.items():
        if type(raw) is tuple:
            part_specs.append([name, sum(map(len, raw))])
            chunks.extend(raw)
        else:
            part_specs.append([name, len(raw)])
            chunks.append(raw)
    for name, shape, raw in fields:
        field_specs.append([name, list(shape), len(raw)])
        chunks.append(raw)
    return dict(parts=part_specs, fields=field_specs), b''.join(chunks)


def unpack_blob_parts(manifest, data):
    """Unpack named memoryview slices and (shape, memoryview) pairs from a verified blob buffer."""
    if (type(manifest) is not dict or type(data) is not bytes
            or type(manifest.get('parts')) is not list or type(manifest.get('fields')) is not list):
        raise CheckpointRefused('saved blob manifest is invalid')
    view = memoryview(data)
    offset, parts_out, fields_out = 0, {}, {}
    for row in manifest['parts']:
        if (type(row) is not list or len(row) != 2 or type(row[0]) is not str
                or type(row[1]) is not int or row[1] < 0):
            raise CheckpointRefused('saved blob part manifest entry is invalid')
        name, size = row
        end = offset + size
        if end > len(data) or name in parts_out:
            raise CheckpointRefused('saved blob part bounds or uniqueness invalid')
        parts_out[name] = view[offset:end]
        offset = end
    for row in manifest['fields']:
        if (type(row) is not list or len(row) != 3 or type(row[0]) is not str
                or type(row[1]) is not list or any(type(d) is not int or d < 0 for d in row[1])
                or type(row[2]) is not int or row[2] < 0):
            raise CheckpointRefused('saved blob field manifest entry is invalid')
        name, shape, size = row
        end = offset + size
        if end > len(data) or name in fields_out:
            raise CheckpointRefused('saved blob field bounds or uniqueness invalid')
        fields_out[name] = (tuple(shape), view[offset:end])
        offset = end
    if offset != len(data):
        raise CheckpointRefused('saved blob length disagrees with its manifest')
    return parts_out, fields_out


@contextmanager
def decoded_blob_json(raw_view, budget, *, category, invalid_message):
    """Copy a memoryview JSON slice under reservation, validate capacity, and yield the decoded object."""
    with budget.reserve(65536 + len(raw_view), category=f'{category}-bytes'):
        raw_bytes = bytes(raw_view)
        try:
            cap = validation_capacity(raw_bytes)
        except (ValueError, TypeError, OverflowError, RecursionError) as error:
            raise CheckpointRefused(invalid_message) from error
        with budget.reserve(cap, category=category):
            try:
                decoded = json.loads(raw_bytes)
            except (ValueError, TypeError) as error:
                raise CheckpointRefused(invalid_message) from error
            del raw_bytes
            yield decoded
            del decoded


def restore_mechanical_snapshot(metadata, raw_fields, budget, *, category, invalid_message):
    """Copy field memoryviews under reservation into a RegionalMechanicalSnapshot."""
    import numpy as np
    from atlas_tectonics.regional.execution import RegionalMechanicalSnapshot
    field_bytes = sum(len(raw) for _, raw in raw_fields.values())
    with budget.reserve(65536 + field_bytes, category=category):
        try:
            checked = {}
            for k, (shape, raw) in raw_fields.items():
                raw_bytes = bytes(raw)
                np.frombuffer(raw_bytes, dtype=np.float64).reshape(shape)
                checked[k] = (shape, raw_bytes, hashlib.sha256(raw_bytes).hexdigest())
            return RegionalMechanicalSnapshot._from_captured(metadata, checked)
        except (ValueError, TypeError) as error:
            raise CheckpointRefused(invalid_message) from error


END_CARRY_SCHEMA = 'private.completed-end-carry.v1'
END_CARRY_CONTRACT = ENDPOINT_QUERY_CONTRACT + '+end-carry.v1'


def _encode_exact(value):
    if isinstance(value, G.Q):
        return G._qtext(value)
    if isinstance(value, (tuple, list)):
        return [_encode_exact(v) for v in value]
    if type(value) in (int, str, bool, type(None)):
        return value
    raise TypeError('unexpected endpoint key operand')


def _canonical_key_text(value):
    return canonical_json(_encode_exact(value)).decode('ascii')


def _literal_digests(tokens):
    return [hashlib.sha256(token.encode('ascii')).hexdigest() for token in tokens]


def _saved_literals(data):
    """Neighbouring cells share their cuts, so a save names each by digest; earlier builds saved the whole text."""
    if 'cell_literal_digests' in data:
        return data['cell_literal_digests']
    return _literal_digests(data['cell_literal_tokens'])


def _evaluated_path(path, instant):
    if path is None:
        return None
    normal, initial, rate = path
    angle = tuple(a+instant*b for a, b in zip(initial, rate, strict=True))
    return normal, angle if any(G.O._cross(normal, angle)) else (G.Q(0),)*3


def _carry_constraint(literal, duration, start):
    """One constraint's part of the comparison, or the reason it refuses; the same for every cell of its support."""
    canon = G._collapse_snapshot_rotated(literal['constraint'] if start else literal)
    key = G._constraint_key(canon)
    path = G._rigid_plane_path(canon, decoded_key=key)
    pose = _evaluated_path(path, duration)
    shape = G._wp20_rotations(canon)
    shape = shape and (shape[0], *map(tuple, shape[1:]))
    if not start:
        return key, pose, shape, None, None, False
    if _evaluated_path(G._rigid_plane_path(literal), G.Q(0)) != pose:
        return 'rotation_or_proof_mismatch'
    rate = G._load_vec(literal['angular_velocity_rad_s'])
    unproved = any(rate) and (shape is None or not any(map(any, shape[2])) or any(
        any(G.O._cross(rate, w)) for w in shape[2]))
    return key, pose, shape, rate, None if path is None else (pose[1], path[2]), unproved


def _shared_constraint(literal, duration, start):
    """_carry_constraint, its width and its token text for sign 1, kept between supports in the geometry table."""
    if start and (literal['kind'] != 'snapshot-rotated' or
                  G.W._decode(literal['snapshot_offset_s']) != duration):
        return 'non_snapshot_or_offset_mismatch', None, None
    at = start, canonical_json(literal), duration
    held = G._ROTATION_TABLE.get('end_carry', at)
    if held is None:
        from atlas_tectonics.integration.coupling.regional_inventory import _width
        entry = _carry_constraint(literal, duration, start)
        held = entry, _width(entry), None if type(entry) is str else _canonical_key_text((entry[0], 1))
        G._ROTATION_TABLE.put('end_carry', at, held)
    return held


def _start_carry_eligibility(row, part, duration, *, start, memo=None):
    """Compare the ordered inner problem and the actual poses used at the shared instant.

    ``memo`` holds one support's constraints at one duration and ``start``, with the charge for each
    entry it gains; EndCarry.support_scope owns its lifetime.
    """
    seen, texts, fixed, charge = ({}, {}, {}, None) if memo is None else memo
    tokens, poses, axes = [], [], []
    rates, groups, unproved = [], {}, False
    for name, sign in part['constraints']:
        entry, plain = seen.get(name), None
        if entry is None:
            entry, width, plain = _shared_constraint(row['constraints'][name], duration, start)
            if charge is not None:
                charge(entry, width)
            seen[name] = entry
        if type(entry) is str:
            return None, entry
        key, pose, shape, rate, group, bad = entry
        token = texts.get((name, sign, type(sign)))
        if token is None:
            token = plain if plain and type(sign) is int and sign == 1 else _canonical_key_text((key, sign))
            if charge is not None:
                charge(token)
            texts[name, sign, type(sign)] = token
        tokens.append(token)
        axes.append(shape)
        poses.append(pose)
        if start:
            rates.append(rate)
            unproved = unproved or bad
            if group is not None and groups.setdefault(group, rate) != rate:
                return None, 'rotation_or_proof_mismatch'
    if any(map(any, rates)) and (None in poses or unproved):
        return None, 'rotation_or_proof_mismatch'
    if not fixed:
        box = row['voxel']
        both = (_canonical_key_text(G._layer_order_key(row['radial_layer'])),
                json_sha256([row['grid_id'], *(box[k] for k in ('lower_m', 'upper_m', 'origin_m', 'basis'))]))
        if charge is not None:
            charge(both)
        fixed[None] = both
    return (tokens, *fixed[None], json_sha256(_encode_exact((poses, axes)))), None


class EndCarry:
    """One optional family for a parent chart proof and its stricter START query."""

    def __init__(self, store, budget, parent, instant, width=None, leaves=None):
        self.log = store.family_log('end-carry', END_CARRY_SCHEMA, END_CARRY_CONTRACT,
                                    hold_entries=HOLD_ENTRIES)
        self.budget, self.parent, self.instant = budget, parent, instant
        self.limits = [None if width is None else G._qtext(width), leaves, True, None, _ledger_limits(budget)]
        self.pending = {}
        self.capacity = _ResizableLease(budget, category='end-carry-lookahead')
        self._scope = None
        self._seconds = dict(save_seconds=0., lookup_seconds=0.)

    @contextmanager
    def support_scope(self):
        """While one support's row is held, its saves and takes share what its constraints derive.

        Only derived values are kept, each charged as it is added; all of it and its charge go at exit,
        before the caller releases the row. Look-ahead asks about other supports and stays outside.
        """
        with _GrowingLease(self.budget) as lease:
            held = {}
            self._scope = held, lease
            try:
                yield
            finally:
                self._scope = None
                # A kept traceback can still reach these dicts; empty them before their charge is released.
                for side in held.values():
                    if type(side) is tuple:
                        for entries in side[1][:3]:
                            entries.clear()
                held.clear()

    def _support_memo(self, start, row, duration_s, scoped=True):
        """The decoded duration, then the scope's memo and constraint width for this side, or None for both."""
        if self._scope is None or not scoped:
            return G.W._decode(duration_s), None, None
        from atlas_tectonics.integration.coupling.regional_inventory import _width
        held, lease = self._scope
        if None not in held:
            held[None] = _width(row['constraints'])     # one scan for both sides of the support
        key = start, str(duration_s)
        if key not in held:
            lease.add(1024, category='end-carry-memo')
            held[key] = G.W._decode(duration_s), ({}, {}, {}, lambda entry, width=None: lease.add(
                128+(_width(entry) if width is None else width), category='end-carry-memo'))
        return *held[key], held[None]

    def _scratch(self, constraints, width, *records):
        return (G._restore_scratch(constraints, *records) if width is None
                else G._restore_scratch(*records, widest=width))

    def _timed(self, name, began):
        self._seconds[name] += perf_counter()-began
        self.log.reason_stats[name] = round(self._seconds[name], 6)

    def _note(self, phase, reason):
        stats = self.log.reason_stats.setdefault(phase, dict(hits=0, misses_by_reason={}))
        if reason is None:
            stats['hits'] += 1
        else:
            misses = stats['misses_by_reason']
            misses[reason] = misses.get(reason, 0)+1

    def save(self, partition_id, row, part, measure):
        began = perf_counter()
        try:
            duration, memo, width = self._support_memo(False, row, row['duration_s'])
            with G._workspace(self.budget, self._scratch(row['constraints'], width, measure, part), 'end-carry-encode'):
                # No reader accepts these frames: _read wants a met END measure of this cell, and both
                # readers refuse a zero lower bound with room above it.
                if (measure.get('met') is not True or measure.get('endpoint') != 'end'
                        or measure.get('logical_cell_id') != part['logical_cell_id']):
                    return
                lower = G.W._decode(measure['lower_m3'])
                if lower < 0 or not lower and G.W._decode(measure['upper_m3']):
                    return
                fields, _ = _start_carry_eligibility(row, part, duration, start=False, memo=memo)
                tokens, layer, box, proof = fields
                payload = canonical_json(dict(measure=measure, duration_s=row['duration_s'],
                    source_key=row['source_key'], radial_layer_token=layer,
                    cell_literal_digests=_literal_digests(tokens), box=box, limits=self.limits,
                    eligibility_digest=json_sha256([END_CARRY_SCHEMA, fields, self.limits])))
                self.log.put((partition_id, part['logical_cell_id'], row['end_time_s']), payload, budget=self.budget)
        except MemoryLimitError:
            if not _allow_optional_budget_skip(self.budget, self.log._parent.budget):
                raise
        finally:
            self._timed('save_seconds', began)

    def _read(self, cell, consume):
        def restore(raw):
            with G._workspace(self.budget, validation_capacity(raw), 'end-carry-decode'):
                data = json.loads(raw)
                measured = data['measure']
                if measured['met'] is not True or measured['endpoint'] != 'end' or measured['logical_cell_id'] != cell:
                    return None, 'stale_or_unmet'
                if measured['time_s'] != self.instant:
                    return None, 'instant_mismatch'
                return consume(data, measured)
        return self.log.get((self.parent, cell, self.instant), self.budget, restore=restore) or (None, 'missing_frame')

    def chart(self, region, old_time, zeros=None):
        """Whether a saved cell proves the chart positive.

        If none does, ``zeros`` gains each parent box saved as exactly [0, 0] by one proof of the whole box
        under the chart's own cuts. The empty-chart test would repeat that proof.
        """
        chart = region.get('source_constraint_chart')
        if region.get('kind') != 'inherited' or chart is None:
            return False
        with G._workspace(self.budget, G._restore_scratch(chart, region['parent_cells']), 'chart-carry'):
            tokens = []
            for name, sign in chart['literals']:
                wrapped = chart['constraints'][name]
                if (wrapped['kind'] != 'snapshot-rotated' or
                        G.W._decode(wrapped['snapshot_offset_s']) != old_time):
                    self._note('chart_carry', 'instant_mismatch')
                    return False
                tokens.append(_canonical_key_text((G._constraint_key(wrapped['constraint']), sign)))
            tokens = _literal_digests(tokens)
            signed = set(tokens)
            layer = _canonical_key_text(G._layer_order_key(region['radial_layer']))

            def contains(data, measure):
                positive = G.W._decode(measure['lower_m3']) > 0
                if not positive and (zeros is None or measure['leaves'] != 1 or G.W._decode(measure['upper_m3'])):
                    return False, 'stale_or_unmet'
                if G.W._decode(data['duration_s']) != old_time:
                    return False, 'instant_mismatch'
                if (data['source_key'] != region['source_key'] or layer != data['radial_layer_token']
                        or not (signed.issubset(_saved_literals(data)) if positive
                                else tokens == _saved_literals(data))):
                    return False, 'chart_containment_mismatch'
                return positive, None if positive else 'exact_zero'

            reason = 'missing_frame'
            for cell, at in sorted((cell, at) for at, cell in region['parent_cells'].items()):
                found, reason = self._read(cell, contains)
                if found:
                    break
                if reason == 'exact_zero':
                    zeros.add(at)
            self._note('chart_carry', reason)
            return reason is None

    @staticmethod
    def support_fields(support):
        from atlas_tectonics._private.integration.geometry.partition_routing_patch import support_fields
        return support_fields(support, ('grid_id', 'voxel', 'radial_layer', 'constraints'))

    def _lookup(self, support, part, row, scoped=False):
        def compare(data, measure):
            if data['limits'] != self.limits:
                return None, 'limits_or_ledger_mismatch'
            # An exact [0, 0] cell is still empty at the shared instant. A zero lower bound with room above proves nothing.
            lower = G.W._decode(measure['lower_m3'])
            if lower < 0 or not lower and G.W._decode(measure['upper_m3']):
                return None, 'zero_proof_required'
            if row is None:
                owner = self.support_fields(support)
                current = owner.value
            else:
                current = row() if callable(row) else row
            duration, memo, width = self._support_memo(True, current, data['duration_s'], scoped)
            with G._workspace(self.budget, self._scratch(current['constraints'], width, part), 'end-carry-key'):
                fields, reason = _start_carry_eligibility(current, part, duration, start=True, memo=memo)
                if reason:
                    return None, reason
                tokens, layer, box, _ = fields
                if box != data['box'] or layer != data['radial_layer_token']:
                    return None, 'grid_or_box_mismatch'
                if _literal_digests(tokens) != _saved_literals(data):
                    return None, 'literal_order_or_added_mismatch'
                if json_sha256([END_CARRY_SCHEMA, fields, self.limits]) != data['eligibility_digest']:
                    return None, 'rotation_or_proof_mismatch'
                rebound = dict(measure, support_id=support.support_id, logical_cell_id=part['logical_cell_id'],
                               endpoint='start', time_s=self.instant, work_units=0)
                return G._issue(G.DifferentialMeasure, rebound, self.budget), None
        began = perf_counter()
        try:
            return self._read(part['parent_cell_id'], compare)
        finally:
            self._timed('lookup_seconds', began)

    def skip_start(self, support, part, row=None):
        # Only ahead of the router. Keep the already funded result until serial adoption.
        key = support.support_id, part['logical_cell_id']
        need = 1024*(len(self.pending)+1)
        if need > self.capacity.count:
            self.capacity.resize(need)
        self.pending[key] = self._lookup(support, part, row)
        return self.pending[key][0] is not None

    def take(self, support, part, row=None):
        result = self.pending.pop((support.support_id, part['logical_cell_id']), None)
        measure, reason = self._lookup(support, part, row, True) if result is None else result
        self._note('start_carry', reason)
        return measure


class _FamilyLog:
    """Segmented append-only chunk log for one checkpoint family."""

    def __init__(self, parent, family, schema, contract, *,
                 max_binding=MAX_BINDING, max_payload=MAX_PAYLOAD, hold_entries=1):
        self._parent = parent
        self.family, self.schema, self.contract = family, schema, contract
        self.max_binding, self.max_payload, self.hold_entries = max_binding, max_payload, hold_entries
        self._log_marks = {**_family_marks(family), 'max_binding': max_binding, 'max_payload': max_payload}
        self._key = SP.prepare_producer_key(schema=schema, contract=contract, runtime_sha256=parent._runtime_digest)
        self.compat_key = hashlib.sha256(SP.canonical(
            {'family': family, 'schema': schema, 'contract': contract, 'runtime_sha256': parent._runtime_digest}
        )).hexdigest()
        self._sealed = {}
        self._paths = {}            # of each earlier segment
        self._log = None
        self._truncated_tail_bytes = 0
        self.entries_at_open = 0
        self.reason_stats = {}
        self.hits = self.misses = self.written = 0
        self.cost = SP.WriteCost()
        self._read_category = f'{family}-checkpoint-read'

        committed = max_seq = 0
        existing = parent._family_files.pop(family, [])
        parent._family_logs[family] = self
        try:
            for compat, seq, name, file_size in sorted(existing, key=lambda item: (item[1], item[2])):
                parent._entries -= 1
                parent._used -= file_size
                path = parent.directory / name
                if compat == self.compat_key:
                    if seq > max_seq:
                        max_seq = seq
                    self._paths[seq] = path

                    def on_sealed(key, offset, blen, plen, *, _seq=seq):
                        prev = self._sealed.get(key)
                        if prev is None:
                            self._sealed[key] = (_seq, offset, blen, plen)
                            parent._ensure_index_room(family_sealed=self.family)
                        elif _seq >= prev[0]:
                            self._sealed[key] = (_seq, offset, blen, plen)

                    try:
                        entry_count, file_bytes, tail_bytes = SP.FramedLog.scan_entries(
                            path, on_entry=on_sealed, **self._log_marks)
                    except (SP.SavePointCorrupt, SP.SavePointRefused) as error:
                        raise CheckpointRefused(str(error)) from None
                    self._truncated_tail_bytes += tail_bytes
                    committed += entry_count
                    parent._entries += entry_count
                    parent._used += file_bytes
                else:
                    try:
                        retained = SP.FramedLog.count_retained(path, **self._log_marks)
                    except (SP.SavePointCorrupt, SP.SavePointRefused) as error:
                        raise CheckpointRefused(str(error)) from None
                    committed += retained
                    parent._entries += retained
                    parent._used += file_size
                if parent._used > parent.max_store_bytes or parent._entries > parent.max_entries:
                    raise CheckpointRefused('checkpoint store exceeds configured disk bounds')
            self.entries_at_open = committed
            self._next_path = parent.directory / f'{self.compat_key}.{max_seq + 1:04d}.{family}.cache'
        except BaseException:
            parent._family_logs.pop(family, None)
            raise

    @property
    def unflushed(self):
        return 0 if self._log is None else self._log.pending_entries

    @property
    def truncated_tail_bytes(self):
        return self._truncated_tail_bytes + (0 if self._log is None else self._log.truncated_tail_bytes)

    def _binding(self, request, *, inputs=None, ledger_ancestry=None):
        binding, digest = self._key(ledger_ancestry=ledger_ancestry, request=request, inputs=inputs)
        if len(binding) > self.max_binding:
            raise CheckpointRefused(f'{self.family} request exceeds checkpoint binding bound')
        return binding, digest

    def has(self, request, *, inputs=None, ledger_ancestry=None, count_miss=False):
        self._parent._live()
        _, digest = self._binding(request, inputs=inputs, ledger_ancestry=ledger_ancestry)
        if self._log is not None and digest in self._log.pending_digests:
            self._parent.flush()
        found = (self._log is not None and self._log.size_of(digest) is not None) or (digest in self._sealed)
        if count_miss and not found:
            self.misses += 1
        return found

    def get(self, request, budget, *, inputs=None, ledger_ancestry=None, restore=None):
        self._parent._live()
        binding, digest = self._binding(request, inputs=inputs, ledger_ancestry=ledger_ancestry)
        log = self._log
        if log is not None and digest in log.pending_digests:
            self._parent.flush()
        with ExitStack() as held:
            if log is not None and (size := log.size_of(digest)) is not None:
                held.enter_context(budget.reserve(raw_capacity(size), category=self._read_category))
                try:
                    payload = log.read(binding, digest, verify=False)     # checked by this open's scan/write
                except (SP.SavePointCorrupt, SP.SavePointRefused) as error:
                    raise CheckpointRefused(str(error)) from None
            elif (sealed := self._sealed.get(digest)) is not None:
                seq, offset, blen, plen = sealed
                held.enter_context(budget.reserve(
                    raw_capacity(SP.FRAME.size + blen + plen), category=self._read_category))
                try:
                    payload = SP.FramedLog.read_entry(
                        self._paths[seq], offset, blen, plen, binding, digest,
                        verify=False, **self._log_marks)                  # checked by this open's scan, under its lock
                except (SP.SavePointCorrupt, SP.SavePointRefused) as error:
                    raise CheckpointRefused(str(error)) from None
            else:
                self.misses += 1
                return None
            self._parent._check()
            if restore is not None:
                result = restore(payload)
                del payload
            else:
                result = payload
        self.hits += 1
        return result

    def put(self, request, payload, *, inputs=None, ledger_ancestry=None, work_units=0, budget=None):
        self._parent._live()
        if type(payload) is not bytes or not payload:
            raise CheckpointRefused(f'a completed {self.family} chunk must be held as bytes')
        if type(work_units) is not int or work_units < 0:
            raise CheckpointRefused(f'a completed {self.family} chunk states its work')
        binding, digest = self._binding(request, inputs=inputs, ledger_ancestry=ledger_ancestry)
        if len(payload) > self.max_payload:
            return False
        log = self._log
        if digest in self._sealed or (log is not None and (digest in log.pending_digests or log.size_of(digest) is not None)):
            return True
        size = SP.FramedLog.frame_bytes(binding, payload)
        if self._parent._entries + 1 > self._parent.max_entries or self._parent._used + size > self._parent.max_store_bytes:
            return False
        committed_and_pending = 0 if log is None else log.indexed_count + log.pending_entries
        try:
            self._parent._ensure_index_room(family=(self.family, committed_and_pending + 1))
        except MemoryLimitError:
            if not _allow_optional_budget_skip(budget, self._parent.budget):
                raise
            return False
        if log is None:
            try:
                log = self._log = SP.FramedLog(
                    self._next_path, **self._log_marks,
                    admit=lambda n: self._parent._ensure_index_room(family=(self.family, n))).open()
            except (SP.SavePointCorrupt, SP.SavePointRefused) as error:
                raise CheckpointRefused(str(error)) from None
            self._parent._stack.callback(log.close)
        log.append(binding, payload, binding_digest=digest)
        self._parent._entries += 1
        self._parent._used += size
        self._parent._held_work += work_units
        if (log.pending_entries >= self.hold_entries or log.pending_bytes >= SP.HOLD_BYTES
                or self._parent._held_work >= HOLD_WORK):
            self._parent.flush()
        return True

    def stats(self):
        return dict(
            hits=self.hits, misses=self.misses, written=self.written,
            **(dict(reason_stats=self.reason_stats) if self.reason_stats else {}),
            **self.cost.record(), unflushed=self.unflushed,
            entries_at_open=self.entries_at_open, compat_key=self.compat_key,
            log_bytes=0 if self._log is None else self._log.file_bytes,
            truncated_tail_bytes=self.truncated_tail_bytes,
        )


class EndpointCheckpoints:
    """Context-bound single writer; stores ONE completed result per exact key.

    The dedicated directory must already exist. No graph, partition or decoded
    support survives a call. A single pending binding is bounded by MAX_BINDING.
    Unknown/partial files consume the quota but are never queried as results.
    Corrupt committed entries refuse explicitly. Stale identities are misses.
    Closing never deletes entries, including crash-left partials. The OS lock
    is released even on process death; there is no stale-lock guessing.
    full_checks/cached_checks count completed strict checks by route; they are
    observations only and never enter a key, binding or result.
    hits_restart/hits_after_write/hits_warm split ``hits`` by the key's history
    in this open (WP17 Tier 1; observations only, likewise): the first hit on
    a key written in this open is after-write, held or committed; a later hit
    on an already hit key is warm; any other first hit is restart. Keys are
    kept as 64-bit prefixes, at most min(max_entries, SPLIT_MAX_KEYS) of them
    (the keys one open can touch, E + w, never exceed the quota; 2**18 keys
    measured about 20 MiB); past that bound split_status is TRUNCATED and the
    split stops, hits does not. entries_at_open is the committed query count
    of the open's scan (legacy *.query + *.queries.cache entries; None for
    columnar: its rows are counted by its backend).
    """
    SPLIT_MAX_KEYS = 1 << 18  # the Tier 1 map bound, with max_entries (about 80 B per key, measured)
    def __init__(self, directory, *, context, budget, cancel=None, routine_poll=None,
                 max_store_bytes=1 << 30, max_entries=100000, storage='files',
                 prior_execution_identities=(), prior_legacy_families=frozenset()):
        if (type(max_store_bytes) is not int or max_store_bytes < HEADER.size
                or type(max_entries) is not int or max_entries < 1):
            raise ValueError('explicit positive checkpoint disk limits required')
        # An earlier build's saves are read only when its identity and the families to read are both named.
        self._prior, self._legacy_families = tuple(prior_execution_identities), frozenset(prior_legacy_families)
        if bool(self._prior) != bool(self._legacy_families) or not self._legacy_families <= LEGACY_CONTRACTS.keys():
            raise CheckpointRefused('an earlier build and the families of its saves to read are named together')
        self.storage, self._compact = storage, None
        self.directory = SP.absolute_path(directory)
        self.context, self.budget, self.cancel = context, budget, cancel
        self._routine_poll = routine_poll
        self.max_store_bytes, self.max_entries = max_store_bytes, max_entries
        self._stack, self._lock = ExitStack(), None
        self._memory = ExitStack()
        self._owner = _QueryFailureOwner(self._memory)
        self._active = self._closed = False
        self._pending = self._runtime_digest = None
        self._legacy_digests, self.provenance = (), None
        self._last_completed = None
        # Segmented append-only query logs: sealed segments are scanned once into
        # one newest-wins lookup map; new met misses write lazily to the next sequence.
        self._sealed_queries, self._query_paths = {}, {}
        self._query_log = self._next_query_path = self.query_compat_key = None
        self._legacy_queries = set()
        self._index_lease = None
        self._truncated_tail_bytes = 0
        # The moving-interface log of this runtime and contract: opened at entry if present, else at first save.
        self._interface_log = self._interface_path = self._interface_pending = None
        self.interface_compat_key = self.last_interface_completed = None
        self.interface_hits = self.interface_misses = self.interface_written = 0
        self.interface_entries_at_open = 0
        self._used = self._entries = 0
        self.hits = self.misses = self.written = self.incomplete = 0
        # #91 write cost of published saves; a batch's strict check is counted with the queries when any wait.
        self.query_cost, self.interface_cost = SP.WriteCost(), SP.WriteCost()
        self.full_checks = self.cached_checks = 0
        self.hits_restart = self.hits_after_write = self.hits_warm = 0
        # Key prefix -> False (written in this open, not hit yet) or True (hit in this open).
        self.split_status, self.entries_at_open, self._seen = 'COMPLETE', None, {}
        self._held_work = 0
        # The completed enclosure of this open, if one is saved or restored: a status for the run's record.
        self.enclosure, self._enclosure = None, None
        # The certified solution of this open, saved or restored (#91 Slice 3): a status for the run's record.
        self.solution, self._solution = None, None
        self._family_logs, self._family_files, self._family_stats = {}, {}, {}
        self._blobs, self._blob_pending, self._blob_costs = {}, {}, {}

    def _live(self, *, strict=False):
        poll = self.cancel if strict or self._routine_poll is None else self._routine_poll
        if poll is not None and poll():
            raise CancelledError('endpoint checkpoint operation cancelled')

    def _check(self):
        self._live(strict=True)
        self.cached_checks += 1

    def _family_counts(self, extra_family=None):
        counts = []
        for name, flog in self._family_logs.items():
            active_n = 0 if flog._log is None else flog._log.indexed_count + flog._log.pending_entries
            if extra_family is not None and extra_family[0] == name:
                active_n = max(active_n, extra_family[1])
            counts.append((len(flog._sealed), active_n))
        return tuple(counts)

    def _index_bytes(self, legacy, sealed, query, interface, family_counts=()):
        tables = ((1 if legacy else 0)+(1 if sealed else 0)+(1 if query else 0)+(1 if interface else 0)
                  +sum((1 if s else 0)+(1 if a else 0) for s, a in family_counts))
        return (tables*INDEX_BASE_BYTES
                +legacy*LEGACY_ENTRY_BYTES
                +(sealed+query+interface+sum(s+a for s, a in family_counts))*LOG_INDEX_ENTRY_BYTES)

    def _ensure_index_room(self, *, legacy=None, sealed=None, query=None, interface=None, family=None,
                           family_sealed=None):
        qlog, ilog = self._query_log, self._interface_log
        cur = (
            len(self._legacy_queries) if legacy is None else legacy,
            len(self._sealed_queries) if sealed is None else sealed,
            (0 if qlog is None else qlog.indexed_count+qlog.pending_entries) if query is None else query,
            (0 if ilog is None else ilog.indexed_count+ilog.pending_entries) if interface is None else interface,
        )
        fcounts = self._family_counts(family)
        exact = self._index_bytes(*cur, fcounts)
        lease = cast('_ResizableLease', self._index_lease)
        if lease.count >= exact:
            return
        stride = INDEX_RESERVE_STRIDE
        rounded = tuple(
            ((n+stride-1)//stride)*stride if arg is not None else n
            for n, arg in zip(cur, (legacy, sealed, query, interface), strict=True)
        )
        frounded = tuple(
            (
                ((s+stride-1)//stride)*stride if family_sealed is not None and s else s,
                ((a+stride-1)//stride)*stride if family is not None and a else a,
            )
            for s, a in fcounts
        )
        target = self._index_bytes(*rounded, frounded)
        if target-lease.count > cast('WorkBudget', self.budget).available_bytes:
            target = exact
        lease.resize(target)

    def _sync_index_lease(self):
        qlog, ilog = self._query_log, self._interface_log
        q_entries = 0 if qlog is None else qlog.indexed_count+qlog.pending_entries
        i_entries = 0 if ilog is None else ilog.indexed_count+ilog.pending_entries
        cast('_ResizableLease', self._index_lease).resize(self._index_bytes(
            len(self._legacy_queries), len(self._sealed_queries), q_entries, i_entries, self._family_counts(),
        ))

    def __enter__(self):
        # Hold _owner in frame locals so escaping tracebacks retain reservations; blank target satisfies lint.
        owner = self._owner
        _ = owner
        try:
            _ledger_limits(self.budget)
            self._memory.enter_context(self.budget.reserve(
                OWNER_BYTES, category='endpoint-checkpoint-owner'))
            self._memory.enter_context(self.budget.reserve(
                SCRATCH_BYTES, category='endpoint-checkpoint-scratch-retained'))
            self._index_lease = self._memory.enter_context(
                _ResizableLease(self.budget, category='endpoint-checkpoint-index-retained'))
            captured = capture_runtime(self.context)
            runtime, seed = captured['execution_runtime'], captured['interpreter_seed']
            # Taken once for the open. The build is kept as provenance and is in no key.
            self._runtime_digest = SP.runtime_compat_digest({'backend': self.context.backend, **runtime}, seed)
            self._query_key = SP.prepare_producer_key(
                schema=SCHEMA, contract=ENDPOINT_QUERY_CONTRACT, runtime_sha256=self._runtime_digest)
            self._interface_key = SP.prepare_producer_key(
                schema=INTERFACE_SCHEMA, contract=INTERFACE_QUERY_CONTRACT, runtime_sha256=self._runtime_digest)
            self.query_compat_key = hashlib.sha256(SP.canonical(
                {'schema': ENDPOINT_QUERY_CONTRACT, 'runtime_sha256': self._runtime_digest})).hexdigest()
            self.provenance = {'execution_identity': captured['execution_identity']}
            self._legacy_families = frozenset(
                family for family in self._legacy_families
                if LEGACY_CONTRACTS[family] == {'query': ENDPOINT_QUERY_CONTRACT, 'enclosure': ENCLOSURE_SAVE_CONTRACT}[family])
            if self._legacy_families:
                self._legacy_digests = tuple(SP.legacy_runtime_digest(prior, runtime, seed) for prior in self._prior)
            self.full_checks = 1
            self.directory = SP.plain_path(self.directory, directory=True)
            self._lock = self._stack.enter_context(SP.DirectoryLock(self.directory))
            self.interface_compat_key = hashlib.sha256(SP.canonical(
                {'schema': INTERFACE_QUERY_CONTRACT, 'runtime_sha256': self._runtime_digest})).hexdigest()
            self._interface_path = self.directory/(self.interface_compat_key+OLD_INTERFACE_SUFFIX)
            if not self._interface_path.exists():
                self._interface_path = self.directory/(self.interface_compat_key+INTERFACE_SUFFIX)
            committed = max_seq = 0
            sealed = self._sealed_queries
            with os.scandir(self.directory) as entries:
                for entry in entries:
                    if entry.name == 'owner.lock':
                        continue
                    plain = SP.plain_path(entry.path)
                    info = plain.stat()
                    if _STAGE_FILE_RE.fullmatch(entry.name) is not None and stat.S_ISREG(info.st_mode):
                        plain.unlink(missing_ok=True)
                        continue
                    if entry.name.endswith((INTERFACE_SUFFIX, OLD_INTERFACE_SUFFIX)):
                        # A log counts by the results it holds. Only this open's own log is opened for writing;
                        # one of another runtime or contract is counted and left exactly as it is.
                        try:
                            if entry.name == self._interface_path.name:
                                log = self._interface_log = SP.FramedLog(
                                    self._interface_path, **INTERFACE_LOG,
                                    admit=lambda n: self._ensure_index_room(interface=n)).open()
                                self._stack.callback(log.close)
                                self.interface_entries_at_open = log.entry_count
                                self._entries += log.entry_count
                                self._used += log.file_bytes
                            else:
                                self._entries += SP.FramedLog.count_retained(entry.path, **INTERFACE_LOG)
                                self._used += info.st_size
                        except (SP.SavePointCorrupt, SP.SavePointRefused) as error:
                            raise CheckpointRefused(str(error)) from None
                        if self._used > self.max_store_bytes or self._entries > self.max_entries:
                            raise CheckpointRefused('checkpoint store exceeds configured disk bounds')
                        continue
                    if entry.name.endswith((QUERY_SUFFIX, '.queries.log')):
                        match = _QUERY_SEGMENT_RE.fullmatch(entry.name)
                        digits = None if match is None else match.group(2)
                        seq = 0 if digits is None else int(digits)
                        if match is not None and match.group(1) == self.query_compat_key and (
                                digits is None or (seq >= 1 and digits == f'{seq:04d}')):
                            if seq > max_seq:
                                max_seq = seq
                            self._query_paths[seq] = plain

                            def on_sealed(key, offset, blen, plen, *, _seq=seq):
                                prev = sealed.get(key)
                                if prev is None:
                                    self._ensure_index_room(sealed=len(sealed)+1)
                                    sealed[key] = (_seq, offset, blen, plen)
                                elif _seq >= prev[0]:
                                    sealed[key] = (_seq, offset, blen, plen)

                            try:
                                entry_count, file_bytes, tail_bytes = SP.FramedLog.scan_entries(
                                    entry.path, on_entry=on_sealed, **QUERY_LOG)
                            except (SP.SavePointCorrupt, SP.SavePointRefused) as error:
                                raise CheckpointRefused(str(error)) from None
                            self._truncated_tail_bytes += tail_bytes
                            committed += entry_count
                            self._entries += entry_count
                            self._used += file_bytes
                            if self._used > self.max_store_bytes or self._entries > self.max_entries:
                                raise CheckpointRefused('checkpoint store exceeds configured disk bounds')
                            continue
                        try:
                            retained = SP.FramedLog.count_retained(entry.path, **QUERY_LOG)
                        except (SP.SavePointCorrupt, SP.SavePointRefused) as error:
                            raise CheckpointRefused(str(error)) from None
                        committed += retained
                        self._entries += retained
                        self._used += info.st_size
                        if self._used > self.max_store_bytes or self._entries > self.max_entries:
                            raise CheckpointRefused('checkpoint store exceeds configured disk bounds')
                        continue
                    match = _FAMILY_SEGMENT_RE.fullmatch(entry.name)
                    if match is not None and match.group(3) not in ('queries', 'interfaces'):
                        digits = match.group(2)
                        seq = int(digits)
                        if seq >= 1 and digits == f'{seq:04d}':
                            self._family_files.setdefault(match.group(3), []).append(
                                (match.group(1), seq, entry.name, info.st_size))
                            self._used += info.st_size
                            self._entries += 1
                            if self._used > self.max_store_bytes or self._entries > self.max_entries:
                                raise CheckpointRefused('checkpoint store exceeds configured disk bounds')
                            continue
                    self._used += info.st_size
                    # Column-store rows (and its recovery journal) are counted
                    # by that backend; a hot journal is not an extra query.
                    is_query_entry = not (self.storage == 'columnar' and entry.name in
                                          ('completed.sqlite', 'completed.sqlite-journal'))
                    if is_query_entry:
                        self._entries += 1
                        if entry.name.endswith('.query'):
                            committed += 1
                    if self._used > self.max_store_bytes or self._entries > self.max_entries:
                        raise CheckpointRefused('checkpoint store exceeds configured disk bounds')
                    digest = SP.parse_digest(entry.name[:-6]) if is_query_entry and entry.name.endswith('.query') else None
                    if digest is not None:
                        self._ensure_index_room(legacy=len(self._legacy_queries)+1)
                        self._legacy_queries.add(digest)
            self._next_query_path = self.directory / f'{self.query_compat_key}.{max_seq + 1:04d}{QUERY_SUFFIX}'
            self.entries_at_open = None if self.storage == 'columnar' else committed
            self._active = True
            return self
        except BaseException:
            self.close()
            raise

    def close(self):
        self._active, self._closed = False, True
        compact, self._compact = self._compact, None
        if compact is not None:
            compact.close()
        self._legacy_queries.clear()
        self._sealed_queries.clear()
        for name, flog in self._family_logs.items():
            self._family_stats[name] = flog.stats()
            flog._sealed.clear()                # a kept family object reads nothing once the lock is released
        self._family_logs.clear()
        self._family_files.clear()
        self._blob_pending.clear()
        self._seen = {}
        self._query_log = self._interface_log = self._pending = self._interface_pending = None
        self.context = self.budget = self.cancel = self._routine_poll = None
        self._stack.close()
        self._lock = self._index_lease = None
        # A failed before/after frame can still retain binding metadata. Its
        # local owner keeps the reservation until that frame dies, independently
        # of the OS lock, which must close immediately for an explicit reopen.
        self._owner = None

    def __exit__(self, kind, *_):
        try:
            if kind is None:
                self.flush()
        finally:
            self.close()
        return False

    @property
    def unflushed(self):
        qlog, ilog = self._query_log, self._interface_log
        return ((0 if qlog is None else qlog.pending_entries)
                +(0 if ilog is None else ilog.pending_entries)
                +sum(flog.unflushed for flog in self._family_logs.values()))

    @property
    def truncated_tail_bytes(self):
        qlog = self._query_log
        return (self._truncated_tail_bytes
                +(0 if qlog is None else qlog.truncated_tail_bytes)
                +sum(flog.truncated_tail_bytes for flog in self._family_logs.values()))

    @property
    def pressure(self):
        return self._blobs.get('pressure')

    @property
    def transport(self):
        return self._blobs.get('transport')

    def blob_cost(self, family):
        return self._blob_costs.setdefault(family, SP.WriteCost())

    def family_stats(self, family):
        flog = self._family_logs.get(family)
        if flog is not None:
            return flog.stats()
        cached = self._family_stats.get(family)
        return None if cached is None else dict(cached)

    def family_log(self, family, schema, contract, *, max_binding=MAX_BINDING, max_payload=MAX_PAYLOAD, hold_entries=1):
        """Open or return a segmented chunk log for ``family`` under this open store."""
        if not self._active:
            raise CheckpointRefused('endpoint checkpoints must be active before opening a family log')
        existing = self._family_logs.get(family)
        if existing is not None:
            if (existing.schema, existing.contract, existing.max_binding, existing.max_payload, existing.hold_entries) != (
                    schema, contract, max_binding, max_payload, hold_entries):
                raise CheckpointRefused('checkpoint family log reopened with conflicting parameters: '+family)
            return existing
        return _FamilyLog(self, family, schema, contract, max_binding=max_binding,
                          max_payload=max_payload, hold_entries=hold_entries)

    @property
    def interfaces(self):
        """The moving-interface saves of this open, for the run's record."""
        log = self._interface_log
        return dict(hits=self.interface_hits, misses=self.interface_misses, written=self.interface_written,
                    **self.interface_cost.record(),
                    incomplete=0,      # an unmet measure is refused by its caller and never reaches a save
                    unflushed=0 if log is None else log.pending_entries,
                    entries_at_open=self.interface_entries_at_open, compat_key=self.interface_compat_key,
                    log_bytes=0 if log is None else log.file_bytes,
                    truncated_tail_bytes=0 if log is None else log.truncated_tail_bytes)

    def flush(self):
        """Publish every held completed miss after ONE fresh strict check."""
        owner = self._owner
        _ = owner
        qlog, ilog = self._query_log, self._interface_log
        pending = []
        if qlog is not None and qlog.pending_entries:
            pending.append(('query', qlog, self.query_cost))
        if ilog is not None and ilog.pending_entries:
            pending.append(('interface', ilog, self.interface_cost))
        for flog in self._family_logs.values():
            if flog._log is not None and flog._log.pending_entries:
                pending.append((flog, flog._log, flog.cost))
        if not pending:
            return
        began = perf_counter()
        try:
            self._check()
        except BaseException:
            # A refused check drops its group, never retried: base never publishes a refused record.
            self._held_work = 0
            for _, log, _ in pending:
                self._entries -= log.pending_entries
                self._used -= log.pending_bytes
                log.drop()
            self._sync_index_lease()
            raise
        self._held_work = 0
        for target, log, cost in pending:
            held, before = log.pending_bytes, log.file_bytes
            count = log.flush()
            stored = log.file_bytes-before  # compressed: until now the quota held the most it could take
            self._used += stored-held
            if target == 'query':
                self.written += count
            elif target == 'interface':
                self.interface_written += count
            else:
                target.written += count
            cost.add(stored, began)
            began = perf_counter()

    @property
    def last_completed(self):
        """(full binding key, from_checkpoint) for the last completed call.

        This out-of-band immutable tuple never changes measure bytes. A caller
        with speculative scheduling MUST consume a hit in serial request order
        without treating disk-read time as numerical learning. No scheduler
        advancement or speculative-job exclusion is implemented in this module.
        """
        return self._last_completed

    def _split_full(self):
        # The Tier 1 memory bound (class docstring): past it the split stops.
        if len(self._seen) < min(self.max_entries, self.SPLIT_MAX_KEYS):
            return False
        self.split_status, self._seen = 'TRUNCATED', {}
        return True

    def _split_hit(self, key):
        """Observation only: classify one counted hit by its key's history in this open."""
        if self.split_status == 'COMPLETE':
            prefix = int(key[:16], 16)
            state = self._seen.get(prefix)
            if state is None and self._split_full():
                return
            if state is None:
                self.hits_restart += 1
            elif state:
                self.hits_warm += 1
            else:
                self.hits_after_write += 1
            self._seen[prefix] = True

    def _split_written(self, key):
        """Observation only: a key written in this open, held or committed."""
        if self.split_status == 'COMPLETE':
            prefix = int(key[:16], 16)
            if prefix not in self._seen and not self._split_full():
                self._seen[prefix] = False

    def before(self, support, request, budget):
        """Native seam only, AFTER original component/layer/cell/query checks."""
        owner = self._owner
        _ = owner
        self._last_completed = None
        # Liveness/cancel only. The binding uses the runtime fixed at entry; a
        # hit is verified once before issue below, a miss once before publish.
        self._live()
        request_fields(request)
        actual_input = support.support_id
        limits = _ledger_limits(budget)
        binding, digest = self._query_key(
            ledger_ancestry=limits, request=request,
            inputs={'input_sha256': actual_input, 'positive_witness': True, 'relative_error': None})
        key = digest.hex()
        if len(binding) > MAX_BINDING:
            raise CheckpointRefused('endpoint request exceeds checkpoint binding bound')
        qlog = self._query_log
        if qlog is not None and digest in qlog.pending_digests:
            self.flush()
        self._pending = (binding, key, False, digest)
        with _QueryArena(budget) as arena:
            payload = (None if self._compact is None else
                       self._compact.read(binding, key, arena))
            if payload is None:
                if qlog is not None and (size := qlog.size_of(digest)) is not None:
                    arena.stack.enter_context(budget.reserve(
                        raw_capacity(size), category='endpoint-checkpoint-read'))
                    try:
                        payload = qlog.read(binding, digest, verify=False)   # checked by this open's scan
                    except SP.SavePointCorrupt as error:
                        raise CheckpointRefused(str(error)) from None
                elif (sealed := self._sealed_queries.get(digest)) is not None:
                    seq, offset, blen, plen = sealed
                    arena.stack.enter_context(budget.reserve(
                        raw_capacity(SP.FRAME.size+blen+plen), category='endpoint-checkpoint-read'))
                    try:
                        payload = SP.FramedLog.read_entry(
                            self._query_paths[seq], offset, blen, plen, binding, digest,
                            verify=False, **QUERY_LOG)                    # checked by this open's scan, under its lock
                    except (SP.SavePointCorrupt, SP.SavePointRefused) as error:
                        raise CheckpointRefused(str(error)) from None
            current_payload = payload
            if payload is None and digest in self._legacy_queries:
                payload = self._read_file(binding, key, arena, binding_digest=digest)
                current_payload = payload
            if payload is None and 'query' in self._legacy_families and self._legacy_queries:
                # The named earlier build's save of this request, under the key that build wrote. Read only.
                for runtime_digest in self._legacy_digests:
                    earlier = SP.canonical(dict(schema=SCHEMA, request=request,
                        input_sha256=actual_input, runtime_sha256=runtime_digest,
                        positive_witness=True, relative_error=None, ledger_ancestry=limits))
                    earlier_digest = hashlib.sha256(earlier).digest()
                    if earlier_digest not in self._legacy_queries:
                        continue
                    payload = self._read_file(earlier, earlier_digest.hex(), arena, binding_digest=earlier_digest)
                    if payload is not None:
                        break
            if payload is None:
                self.misses += 1
                return None
            record = _decoded(payload, arena)
            # Reserve the original reported work envelope during adoption, as
            # well as current validation scratch. This is reuse admission, not
            # an assertion that historical predicate work executed again.
            work = record['work_units']
            if budget.max_predicate_work_units is None:
                arena.stack.enter_context(budget.reserve(32*work, category='endpoint-checkpoint-work-envelope'))
            else:
                arena.stack.enter_context(budget.reserve_predicate_work(
                    work, category='endpoint-checkpoint-work-envelope'))
            self._check()
            result = G._issue(G.DifferentialMeasure, record, budget, _encoded=current_payload)
        self._pending = (binding, key, True, digest)
        self.hits += 1
        self._split_hit(key)
        return result

    def _enclosure_paths(self, key):
        from atlas_shared.execution import byte_frames
        return (self.directory/(key+'.enclosure-index'+byte_frames.SUFFIX),
                self.directory/(key+'.enclosure-bounds'+byte_frames.SUFFIX))

    def enclosure_before(self, request, budget, restore):
        """The saved enclosure of exactly this request under this runtime and ledger, else None.

        ``request`` is the enclosure's input identities and settings. ``restore(encoded, surfaces, content_id)``
        issues the holder; content_id is the identifier the saving process had already taken, or None. A save that is missing, incomplete, unreadable or of another request is a miss, and the caller
        encloses as usual; only cancellation leaves here as an exception.
        """
        self._enclosure = self.enclosure = None
        self._live()
        if budget.max_predicate_work_units is None:
            # A hit is admitted against the work ledger, as a completed query's is. A budget that keeps none has
            # no envelope to admit, so nothing is restored or saved under it and the enclosure runs as before.
            self.enclosure = dict(status='miss', reason='this budget keeps no work ledger; nothing is restored or saved')
            return None
        from time import perf_counter, process_time
        from atlas_shared.execution import byte_frames
        begun, cpu = perf_counter(), process_time()
        limits = _ledger_limits(budget)
        binding, key = SP.producer_save_key(
            schema=ENCLOSURE_SCHEMA, contract=ENCLOSURE_SAVE_CONTRACT, runtime_sha256=self._runtime_digest,
            ledger_ancestry=limits, request=request)
        # The work ledger's level as the enclosure starts: its rise by the end is the envelope a later hit admits.
        index_path, bounds_path = self._enclosure_paths(key)
        self._enclosure = (binding, key, _work_units(budget), index_path, bounds_path)
        earlier = False
        try:
            if not index_path.exists() or not bounds_path.exists():
                for digest in self._legacy_digests if 'enclosure' in self._legacy_families else ():
                    # The named earlier build's save of this request, under the key that build wrote. Read only:
                    # a save made by this open still goes under the key above.
                    binding = SP.canonical(dict(schema=ENCLOSURE_SCHEMA, request=request, runtime_sha256=digest,
                                             ledger_ancestry=limits))
                    index_path, bounds_path = self._enclosure_paths(hashlib.sha256(binding).hexdigest())
                    if index_path.exists() and bounds_path.exists():
                        earlier = True
                        break
                else:
                    self.enclosure = dict(status='miss', key=key, reason='no completed save for this request')
                    return None
            SP.plain_path(index_path), bounds_path.lstat()      # one directory: its parents are checked once
            with ExitStack() as held:
                # Sizes are taken from the frames' headers and admitted before anything is expanded or parsed. For
                # the index, opened once: its bytes, their parsed rows and the surface table built from them
                # (restore() then takes the table's own lease, as the issuer does).
                index = json.loads(byte_frames.read(index_path, limit=MAX_ENCLOSURE_INDEX, admit=lambda stated:
                    _room(held, budget, 65536+24*stated, 'enclosure-checkpoint-index')))
                if type(index) is not dict:
                    raise CheckpointRefused('saved enclosure index is not of this request')
                size, surfaces, work = index.get('bounds_bytes'), index.get('surfaces'), index.get('work_units')
                known = index.get('bounds_id')
                if (index.get('schema') != ENCLOSURE_SCHEMA or index.get('binding') != binding.decode('ascii') or
                        type(size) is not int or size <= 0 or type(surfaces) is not list or
                        type(work) is not int or work < 0 or (known is not None and type(known) is not str) or
                        any(type(row) is not list or len(row) != 3 or type(row[0]) is not str or type(row[1]) is not int
                            or type(row[2]) is not str for row in surfaces)):
                    raise CheckpointRefused('saved enclosure index is not of this request')
                # Reuse admission, as for a completed query: the work the enclosure originally held at once must fit
                # this ledger now, though none of it runs again. A ledger without room is a miss, and the enclosure
                # then meets that limit itself.
                _room(held, budget._predicate_work, work, 'enclosure-checkpoint-work-envelope')
                # The frame's chunks and their join; the holder's own lease is taken by restore().
                _room(held, budget, 65536+2*size, 'enclosure-checkpoint-read')
                # The frame was published whole under this request's key by this store's writer: its bytes are
                # taken as the enclosure's, with no second pass over them.
                encoded = byte_frames.read(bounds_path, expect=size)
                self._check()
                result = restore(encoded, {face: (tag, text) for face, tag, text in surfaces}, known)
                from atlas_tectonics._private.integration.geometry.live_spatial_patch import bind_bounds_frame
                bind_bounds_frame(result, self, bounds_path, size)
                del encoded
        except CancelledError:
            raise
        except Exception as error:
            self.enclosure = dict(status='miss', key=key, reason='%s: %s' % (type(error).__name__, str(error)[:256]))
            return None
        self.enclosure = dict(status='restored', key=key, bounds_bytes=size, surfaces=len(surfaces),
                              admitted_work_units=work, seconds=round(perf_counter()-begun, 3),
                              cpu_seconds=round(process_time()-cpu, 3), from_earlier_build=earlier,
                              work='admitted_work_units is the saved enclosure\'s envelope, reserved during adoption and '
                                   'not executed; seconds and cpu_seconds are what this restore actually cost')
        self._enclosure = None
        return result

    def enclosure_after(self, bounds, budget):
        """Save the enclosure just completed for the request of enclosure_before. Never fails the enclosure:
        a save that cannot be made is a status, and the next restart encloses again."""
        pending, self._enclosure = self._enclosure, None
        if pending is None:
            return
        self._live()
        from time import perf_counter, process_time
        from atlas_shared.execution import byte_frames
        from atlas_tectonics.integration.coupling.regional_inventory import _width
        begun, cpu, (binding, key, level, index_path, bounds_path) = perf_counter(), process_time(), pending
        try:
            # The most the enclosure held of the work ledger at once, as a bound: the ledger's peak above the level
            # at entry.
            work = max(0, _work_units(budget, peak=True)-level)
            encoded, surfaces = bounds._json, getattr(bounds, '_physical_surfaces', None) or {}
            if type(encoded) is not bytes:
                raise CheckpointRefused('this enclosure is not held in a form the save keeps exactly')
            count, bound = len(surfaces), 65536+16*_width(surfaces)
            if self._entries+2 > self.max_entries or self._used+len(encoded)+bound > self.max_store_bytes:
                raise CheckpointRefused('checkpoint disk quota exhausted')
            if index_path.exists():
                raise FileExistsError(index_path.name)
            self._check()
            with ExitStack() as held:
                _room(held, budget, byte_frames.scratch_bytes()+bound, 'enclosure-checkpoint-write')
                # The index rows, made and checked in one pass and before anything is written.
                rows = []
                for face, value in surfaces.items():
                    if (type(face) is not str or type(value) is not tuple or len(value) != 2
                            or type(value[0]) is not int or type(value[1]) is not str):
                        raise CheckpointRefused('this enclosure is not held in a form the save keeps exactly')
                    rows.append([face, *value])
                if bounds_path.exists():
                    # A process stopped between the two files. A frame appears only when complete and under this
                    # request's key, so it is this enclosure's; only its index is owed.
                    stored = bounds_path.stat().st_size
                else:
                    stored = byte_frames.write(bounds_path, encoded, digest=False)['stored_bytes']
                    self._entries += 1
                    self._used += stored
                index = SP.canonical(dict(schema=ENCLOSURE_SCHEMA, binding=binding.decode('ascii'),
                    bounds_bytes=len(encoded), work_units=work,
                    # The identifier, only where this process has already taken it: no pass is made for it.
                    bounds_id=getattr(bounds, '_content_id', None),
                    surfaces=rows))
                del rows
                if len(index) > MAX_ENCLOSURE_INDEX:
                    raise CheckpointRefused('enclosure index exceeds its bound')
                # The index is written last: a bounds frame without it is never read as a save.
                self._used += byte_frames.write(index_path, index, digest=False)['stored_bytes']
                self._entries += 1
                from atlas_tectonics._private.integration.geometry.live_spatial_patch import bind_bounds_frame
                bind_bounds_frame(bounds, self, bounds_path, len(encoded))
        except CancelledError:
            raise
        except Exception as error:
            self.enclosure = dict(status='not saved', key=key, reason='%s: %s' % (type(error).__name__, str(error)[:256]))
            return
        self.enclosure = dict(status='saved', key=key, bounds_bytes=len(encoded), stored_bytes=stored,
                              surfaces=count, work_units=work, seconds=round(perf_counter()-begun, 3),
                              cpu_seconds=round(process_time()-cpu, 3))

    def _solution_paths(self, key):
        from atlas_shared.execution import byte_frames
        return (self.directory/(key+'.solution-index'+byte_frames.SUFFIX),
                self.directory/(key+'.solution-graph'+byte_frames.SUFFIX))

    def solution_before(self, request, budget, restore):
        """The saved certified solution of exactly this request, else None (#91 Slice 3, a save game).

        ``restore(solution_json, audit_json, graph_json, graph_id)`` issues it. The key names no package version,
        so a save survives a package change (``keeps_enclosure`` keeps or sets it aside with the enclosure). A
        request with no save is unfinished work and the caller certifies; a save that is there is taken as written
        by solution_after, and one that cannot be read stops the interval rather than being redone.
        """
        from atlas_shared.execution import byte_frames
        self._solution = self.solution = None
        self._live()
        binding, key = SP.producer_save_key(schema=SOLUTION_SCHEMA, contract=SOLUTION_SAVE_CONTRACT,
                                            runtime_sha256=self._runtime_digest, ledger_ancestry=None, request=request)
        index_path, graph_path = self._solution_paths(key)
        self._solution = (binding, key, index_path, graph_path)
        if not SP._plain_or_absent(index_path):
            self.solution = dict(status='miss', key=key, reason='no completed save for this request')
            return None
        SP.plain_path(graph_path, directory=False)
        with ExitStack() as held:
            index = json.loads(byte_frames.read(index_path, limit=MAX_ENCLOSURE_INDEX, admit=lambda stated:
                held.enter_context(budget.reserve(65536+4*stated, category='solution-checkpoint-index'))))
            size = index.get('graph_bytes') if type(index) is dict else None
            if (type(size) is not int or size <= 0 or index.get('schema') != SOLUTION_SCHEMA
                    or index.get('binding') != binding.decode('ascii')
                    or not all(type(index.get(name)) is str for name in ('solution', 'audit', 'graph_id'))):
                raise CheckpointRefused('saved solution index is not of this request')
            held.enter_context(budget.reserve(65536+2*size, category='solution-checkpoint-read'))
            graph = byte_frames.read(graph_path, expect=size)
            self._check()
            result = restore(index['solution'].encode('ascii'), index['audit'].encode('ascii'), graph,
                             index['graph_id'])
            from atlas_tectonics._private.integration.geometry.live_spatial_patch import bind_graph_frame
            bind_graph_frame(result.graph, self, graph_path, size)
            del graph
        self.solution = dict(status='restored', key=key, graph_bytes=size)
        self._solution = None
        return result

    def solution_after(self, solution, budget):
        """Save the solution just certified for the request of solution_before. Never fails the interval: a save
        that cannot be made is a status, and the next restart certifies again."""
        pending, self._solution = self._solution, None
        if pending is None:
            return
        from atlas_shared.execution import byte_frames
        binding, key, index_path, graph_path = pending
        try:
            graph = solution.graph._json
            if type(graph) is not bytes or not graph:
                raise CheckpointRefused('this closed graph is not held in a form the save keeps exactly')
            if SP._plain_or_absent(index_path):
                raise FileExistsError(index_path.name)
            # A graph frame already there is a process stopped between the two files: only the index is owed.
            owed = 0 if SP._plain_or_absent(graph_path) else len(graph)
            records = len(solution._json)+len(solution.trace_audit._json)
            if self._entries+(2 if owed else 1) > self.max_entries:
                raise CheckpointRefused('checkpoint disk quota exhausted')
            self._check()
            with ExitStack() as held:
                # The index's JSON (escaped records: at most twice their bytes) and its frame's scratch, before
                # the index is made.
                held.enter_context(budget.reserve(byte_frames.scratch_bytes()+65536+6*records,
                                                  category='solution-checkpoint-write'))
                index = SP.canonical(dict(schema=SOLUTION_SCHEMA, binding=binding.decode('ascii'),
                    solution=solution._json.decode('ascii'), audit=solution.trace_audit._json.decode('ascii'),
                    graph_bytes=len(graph), graph_id=solution.graph.geometry_id))
                if len(index) > MAX_ENCLOSURE_INDEX:
                    raise CheckpointRefused('solution index exceeds its bound')
                if self._used+owed+len(index) > self.max_store_bytes:
                    raise CheckpointRefused('checkpoint disk quota exhausted')
                if owed:
                    self._used += byte_frames.write(graph_path, graph, digest=False)['stored_bytes']
                    self._entries += 1
                # The index is written last: a graph frame without it is never read as a save.
                self._used += byte_frames.write(index_path, index, digest=False)['stored_bytes']
                self._entries += 1
                from atlas_tectonics._private.integration.geometry.live_spatial_patch import bind_graph_frame
                bind_graph_frame(solution.graph, self, graph_path, len(graph))
        except CancelledError:
            raise
        except Exception as error:
            self.solution = dict(status='not saved', key=key, reason='%s: %s' % (type(error).__name__, str(error)[:256]))
            return
        self.solution = dict(status='saved', key=key, graph_bytes=len(graph))

    def _blob_paths(self, family, key):
        from atlas_shared.execution import byte_frames
        return (self.directory/(f'{key}.{family}-index'+byte_frames.SUFFIX),
                self.directory/(f'{key}.{family}-data'+byte_frames.SUFFIX))

    def blob_before(self, family, schema, contract, request, budget, restore, *,
                    inputs=None, ledger_ancestry=None, max_index=MAX_ENCLOSURE_INDEX):
        """Restore a completed whole-stage blob for ``request``, or return None if missing.

        Missing index is unfinished work (None). A symlink, truncated/corrupt frame, missing data frame,
        bad index, budget failure or check() refusal propagates cleanly and releases all reservations.
        """
        if not self._active:
            raise CheckpointRefused('endpoint checkpoints must be active before reading a blob save')
        from atlas_shared.execution import byte_frames
        self._blob_pending.pop(family, None)
        self._blobs[family] = None
        self._live()
        binding, key = SP.producer_save_key(
            schema=schema, contract=contract, runtime_sha256=self._runtime_digest,
            ledger_ancestry=ledger_ancestry, request=request, inputs=inputs)
        index_path, data_path = self._blob_paths(family, key)
        self._blob_pending[family] = (binding, key, index_path, data_path, schema)
        try:
            exists = SP._plain_or_absent(index_path)
        except SP.SavePointRefused as error:
            raise CheckpointRefused(str(error)) from None
        if not exists:
            self._blobs[family] = dict(status='miss', key=key, reason='no completed save for this request')
            return None
        try:
            SP.plain_path(data_path, directory=False)
        except SP.SavePointRefused as error:
            raise CheckpointRefused(str(error)) from None
        with ExitStack() as held:
            index = json.loads(byte_frames.read(index_path, limit=max_index, admit=lambda stated:
                held.enter_context(budget.reserve(65536+4*stated, category=f'{family}-checkpoint-index'))))
            size = index.get('data_bytes') if type(index) is dict else None
            if (type(index) is not dict or type(size) is not int or size <= 0
                    or index.get('schema') != schema
                    or index.get('binding') != binding.decode('ascii')
                    or 'meta' not in index):
                raise CheckpointRefused(f'saved {family} index is not of this request')
            held.enter_context(budget.reserve(65536+2*size, category=f'{family}-checkpoint-read'))
            meta_payload = index['meta']
            del index
            data = byte_frames.read(data_path, expect=size)
            self._check()
            result = restore(meta_payload, data)
            del data, meta_payload
        self._blobs[family] = dict(status='restored', key=key, data_bytes=size)
        self._blob_pending.pop(family, None)
        return result

    def _blob_orphan_bytes(self, index_path, data_path):
        try:
            index_exists = SP._plain_or_absent(index_path)
            data_exists = SP._plain_or_absent(data_path)
        except SP.SavePointRefused as error:
            raise CheckpointRefused(str(error)) from None
        if index_exists:
            raise FileExistsError(index_path.name)
        return data_path.lstat().st_size if data_exists else None

    def _blob_quota_ok(self, family, data_bytes):
        pending = self._blob_pending.get(family)
        if pending is None:
            return None
        self._live()
        if type(data_bytes) is not int or data_bytes <= 0:
            raise CheckpointRefused(f'completed {family} blob requires non-empty bytes')
        binding, key, index_path, data_path, _ = pending
        orphan = self._blob_orphan_bytes(index_path, data_path)
        needed_entries = 1 if orphan is not None else 2
        base_used = self._used - (orphan or 0)
        if self._entries + needed_entries > self.max_entries or base_used + data_bytes >= self.max_store_bytes:
            return False, binding, key
        return True, binding, key

    def _has_blob_budget(self, family, binding, data_bytes, pack_bytes, budget):
        if budget is None or not _allow_optional_budget_skip(budget, self.budget):
            return True
        from atlas_shared.execution import byte_frames
        write_floor = byte_frames.scratch_bytes() + 65536 + 2 * len(binding)
        with budget.try_reserve(max(pack_bytes, data_bytes + write_floor),
                                category=f'{family}-checkpoint-write') as admitted:
            return admitted

    @contextmanager
    def blob_pack_room(self, family, data_bytes, pack_bytes, budget):
        """Reserve packing workspace for an optional blob when store quota and write budget admit it."""
        checked = self._blob_quota_ok(family, data_bytes)
        if checked is None:
            yield None
            return
        ok, binding, key = checked
        if not ok:
            self._blob_pending.pop(family, None)
            self._blobs[family] = dict(status='not saved', key=key, reason='checkpoint disk quota exhausted')
            yield None
            return
        if not self._has_blob_budget(family, binding, data_bytes, pack_bytes, budget):
            self._blob_pending.pop(family, None)
            self._blobs[family] = dict(status='not saved', key=key,
                                       reason='MemoryLimitError: insufficient budget for blob write')
            yield None
            return
        lease = _ResizableLease(budget, category=f'{family}-checkpoint-pack')
        lease.__enter__()
        try:
            lease.resize(pack_bytes)
        except MemoryLimitError as error:
            lease.__exit__(type(error), error, error.__traceback__)
            if not _allow_optional_budget_skip(budget, self.budget):
                raise
            self._blob_pending.pop(family, None)
            self._blobs[family] = dict(status='not saved', key=key,
                                       reason='%s: %s' % (type(error).__name__, str(error)[:256]))
            yield None
            return
        except BaseException as error:
            lease.__exit__(type(error), error, error.__traceback__)
            raise
        with lease:
            yield lease

    def blob_after(self, family, meta, data, budget, *, max_index=MAX_ENCLOSURE_INDEX):
        """Commit the completed blob for the prior ``blob_before`` call (data frame first, index last)."""
        pending = self._blob_pending.pop(family, None)
        if pending is None:
            return False
        self._live()
        from atlas_shared.execution import byte_frames
        from atlas_tectonics.integration.coupling.regional_inventory import _width
        binding, key, index_path, data_path, schema = pending
        orphan = self._blob_orphan_bytes(index_path, data_path)
        needed_entries = 1 if orphan is not None else 2
        base_used = self._used - (orphan or 0)
        if self._entries + needed_entries > self.max_entries or base_used + len(data) >= self.max_store_bytes:
            self._blobs[family] = dict(status='not saved', key=key, reason='checkpoint disk quota exhausted')
            return False
        # Strict check and metered failures must always propagate.
        self._check()
        began = perf_counter()
        try:
            with ExitStack() as held:
                held.enter_context(budget.reserve(
                    byte_frames.scratch_bytes() + 65536 + 2 * len(binding) + 6 * _width(meta),
                    category=f'{family}-checkpoint-write'))
                token = f'.{family}-{os.getpid()}-{secrets.token_hex(8)}'
                staged_data = self.directory / f'{token}.data.stage'
                staged_index = self.directory / f'{token}.index.stage'
                try:
                    data_stored = byte_frames.write(staged_data, data, digest=False)['stored_bytes']
                    if base_used + data_stored >= self.max_store_bytes:
                        self._blobs[family] = dict(status='not saved', key=key,
                                                   reason='checkpoint disk quota exhausted')
                        return False
                    index = SP.canonical(dict(
                        schema=schema, binding=binding.decode('ascii'),
                        data_bytes=len(data), meta=meta))
                    if len(index) > max_index:
                        self._blobs[family] = dict(status='not saved', key=key, reason=f'{family} index exceeds bound')
                        return False
                    if base_used + data_stored + len(index) > self.max_store_bytes:
                        self._blobs[family] = dict(status='not saved', key=key,
                                                   reason='checkpoint disk quota exhausted')
                        return False
                    index_stored = byte_frames.write(staged_index, index, digest=False)['stored_bytes']
                    if base_used + data_stored + index_stored > self.max_store_bytes:
                        self._blobs[family] = dict(status='not saved', key=key,
                                                   reason='checkpoint disk quota exhausted')
                        return False
                    if orphan is not None:
                        SP.replace_with_retry(staged_data, data_path)
                        self._used += data_stored - orphan
                    else:
                        byte_frames.publish(staged_data, data_path)
                        self._used += data_stored
                        self._entries += 1
                    byte_frames.publish(staged_index, index_path)
                    self._used += index_stored
                    self._entries += 1
                    written_bytes = data_stored + index_stored
                finally:
                    staged_data.unlink(missing_ok=True)
                    staged_index.unlink(missing_ok=True)
        except MemoryLimitError as error:
            if not _allow_optional_budget_skip(budget, self.budget):
                raise
            self._blobs[family] = dict(status='not saved', key=key, reason='%s: %s' % (type(error).__name__, str(error)[:256]))
            return False
        cost = self.blob_cost(family)
        cost.add(written_bytes, began)
        self._blobs[family] = dict(status='saved', key=key, data_bytes=len(data), **cost.record())
        return True

    def _read_file(self, binding, key, arena, *, binding_digest):
        # Legacy entries remain readable, even when the successor writes columns.
        path = self.directory / (key+'.query')
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        SP.plain_path(path)
        arena.stack.enter_context(self.budget.reserve(
            raw_capacity(info.st_size), category='endpoint-checkpoint-read'))
        with open(path, 'rb') as source:
            header = source.read(HEADER.size)
            if len(header) != HEADER.size:
                raise CheckpointRefused('a saved query is cut short: '+path.name)
            magic, bound_size, size, bound_hash, result_hash = HEADER.unpack(header)
            # The stated lengths are checked against the file's size, which is what was reserved, before any read.
            if (magic != MAGIC or not 0 < bound_size <= MAX_BINDING or not 0 < size <= MAX_PAYLOAD
                    or info.st_size != HEADER.size+bound_size+size):
                raise CheckpointRefused('a saved query has a damaged header: '+path.name)
            bound = source.read(bound_size)
            payload = source.read(size)
        # A name is its binding's key, so these hold for every file this store wrote: anything else is damage.
        if (len(bound) != bound_size or len(payload) != size or bound != binding
                or binding_digest != bound_hash or hashlib.sha256(payload).digest() != result_hash):
            raise CheckpointRefused('a saved query does not match its request or its own digests: '+path.name)
        return payload

    def interface_before(self, support, other_support, request, budget):
        """The saved measure of exactly this moving-interface request and its supports, else None.

        Called before any worker claim or support decode. A hit is admitted against the ledger as a completed
        query's is, and issued from its saved bytes.
        """
        owner = self._owner
        _ = owner
        self.last_interface_completed = self._interface_pending = None
        self._live()
        if request_fields(request) is not REQUEST_FIELDS:
            raise CheckpointRefused('a moving-interface request is required')
        binding, digest = self._interface_key(
            ledger_ancestry=_ledger_limits(budget), request=request,
            inputs={'input_sha256': support.support_id,
                    'other_input_sha256': None if other_support is None else other_support.support_id})
        if len(binding) > MAX_BINDING:
            raise CheckpointRefused('interface request exceeds checkpoint binding bound')
        key, log = digest.hex(), self._interface_log
        if log is not None and digest in log.pending_digests:
            self.flush()
        self._interface_pending = (binding, key, False, digest)
        with _QueryArena(budget) as arena:
            size = None if log is None else log.size_of(digest)
            if size is None:
                self.interface_misses += 1
                return None
            arena.stack.enter_context(budget.reserve(raw_capacity(size), category='interface-checkpoint-read'))
            try:
                payload = log.read(binding, digest, verify=False)     # checked by this open's scan
            except SP.SavePointCorrupt as error:
                raise CheckpointRefused(str(error)) from None
            record = _decoded(payload, arena)
            if (type(record) is not dict or record.get('met') is not True or _interface_facts(record) is None
                    or any(record[name] != request[name] for name in REQUEST_FIELDS)):
                raise CheckpointRefused('a saved interface measure is not of this request')
            work = record['work_units']
            if budget.max_predicate_work_units is None:
                arena.stack.enter_context(budget.reserve(32*work, category='interface-checkpoint-work-envelope'))
            else:
                arena.stack.enter_context(budget.reserve_predicate_work(
                    work, category='interface-checkpoint-work-envelope'))
            self._check()
            result = G._issue(G.DifferentialMeasure, record, budget, _encoded=payload)
        self._interface_pending = (binding, key, True, digest)
        self.last_interface_completed = (key, True)
        self.interface_hits += 1
        return result

    def interface_after(self, measure, work_units, budget):
        """Hold the met measure just completed for the request of interface_before. No decode is made here."""
        owner = self._owner
        _ = owner
        self._live()
        pending, self._interface_pending = self._interface_pending, None
        if pending is None:
            return      # no lookup was made for this contact: nothing is owed
        binding, key, hit, digest = pending
        if hit:
            return
        payload = measure._json
        if type(payload) is not bytes or not payload:
            raise CheckpointRefused('a completed interface measure is not held as bytes')
        if type(work_units) is not int or work_units < 0:
            raise CheckpointRefused('a completed interface measure states its work')
        # The save is optional: a measure it cannot hold, or no room for it, is a skipped save (a miss on
        # restart), refused before anything is written. Write and flush failures stay failures.
        if len(payload) > MAX_PAYLOAD:
            return
        log = self._interface_log
        size = SP.FramedLog.frame_bytes(binding, payload)       # the most it can take; a flush counts what it stored
        if self._entries+1 > self.max_entries or self._used+size > self.max_store_bytes:
            return
        committed_and_pending = 0 if log is None else log.indexed_count+log.pending_entries
        try:
            self._ensure_index_room(interface=committed_and_pending+1)
        except MemoryLimitError:
            return
        if log is None:     # after the quota: a refused first save creates no file
            log = self._interface_log = SP.FramedLog(
                self._interface_path, **INTERFACE_LOG,
                admit=lambda n: self._ensure_index_room(interface=n)).open()
            self._stack.callback(log.close)
        log.append(binding, payload, binding_digest=digest)
        self._entries += 1
        self._used += size
        self._held_work += work_units
        self.last_interface_completed = (key, False)
        if log.pending_entries >= SP.HOLD_ENTRIES or log.pending_bytes >= SP.HOLD_BYTES or self._held_work >= HOLD_WORK:
            self.flush()

    def after(self, result, budget):
        """Called only on the exact result returned by the native query body."""
        # A hit was verified before issue; a completed miss is verified at the
        # publication boundary below; an unmet result is never stored.
        owner = self._owner
        _ = owner
        self._live()
        binding, key, hit, digest = cast('tuple[bytes, str, bool, bytes]', self._pending)
        self._pending = None
        if hit:
            self._last_completed = (key, True)
            return
        self._last_completed = (key, False)
        payload = result._json
        if type(payload) is not bytes or not payload:
            raise CheckpointRefused('a completed result is not held as bytes')
        work = getattr(result, '_work_units', None)
        met = getattr(result, '_met', None)
        if work is not None and (type(work) is not int or work < 0):
            raise CheckpointRefused('a completed result states its work')
        # The save is optional: a result it cannot hold, or no room for it, is a skipped save (a miss on
        # restart), refused before anything is written. Only a result known to be unmet counts as incomplete.
        if len(payload) > MAX_PAYLOAD:
            self.incomplete += met is False
            return
        with _QueryArena(budget) as arena:
            try:
                arena.stack.enter_context(budget.reserve(
                    raw_capacity(len(payload)), category='endpoint-checkpoint-write'))
                if work is None or met is None:
                    record = _decoded(payload, arena)
                    met, work = record.get('met'), record.get('work_units')
            except MemoryLimitError:
                self.incomplete += met is False
                return
            if met is not True:
                self.incomplete += 1
                return
            if type(work) is not int or work < 0:
                raise CheckpointRefused('a completed result states its work')
            if self._compact is not None:
                began = perf_counter()
                self._compact.write(binding, key, payload, arena, self._check)
                self.query_cost.add(len(binding)+len(payload), began)   # the record; the backend's own layout is not seen here
                self.written += 1
                self._split_written(key)
                return
            qlog = self._query_log
            size = SP.FramedLog.frame_bytes(binding, payload)
            if self._entries+1 > self.max_entries or self._used+size > self.max_store_bytes:
                return
            committed_and_pending = 0 if qlog is None else qlog.indexed_count+qlog.pending_entries
            try:
                self._ensure_index_room(query=committed_and_pending+1)
            except MemoryLimitError:
                return
            if qlog is None:
                qlog = self._query_log = SP.FramedLog(
                    self._next_query_path, **QUERY_LOG,
                    admit=lambda n: self._ensure_index_room(query=n)).open()
                self._stack.callback(qlog.close)
            qlog.append(binding, payload, binding_digest=digest)
            self._entries += 1
            self._used += size
            self._held_work += work
            self._split_written(key)
            if qlog.pending_entries >= HOLD_ENTRIES or qlog.pending_bytes >= SP.HOLD_BYTES or self._held_work >= HOLD_WORK:
                self.flush()


# Files-only selected generation: no static or dynamic import of the
# unselected columnar companion. Enabling another backend requires a
# separately supported source selection; __enter__ preserves refusal.
