"""Focused adversarial tests for selective saved-bounds scanning and decoding."""
import contextlib
import json
import subprocess
import sys
import tracemalloc
from types import SimpleNamespace
import unittest
from unittest import mock

from atlas_shared.execution import budgets as R
from atlas_tectonics._private.codecs import compact_restart_patch as CRP
from atlas_tectonics._private.integration.geometry import live_spatial_patch as LIVE_SPATIAL
from atlas_tectonics.integration.coupling import spatial_ale as A
from atlas_tectonics.integration.geometry import differential_geometry as D
from atlas_tectonics.integration.geometry import differential_mesh as H
if __package__ == 'integration':
    from fixtures.differential_fixtures import ident as _ident, octant
else:
    from ..fixtures.differential_fixtures import ident as _ident, octant


class _CancelStop(Exception):
    pass


def _build_synthetic_bounds_payload(*, include_escaped_key=False, receipts_items=400):
    receipts = [
        {
            'face_id': f'face-{i:04d}',
            'tag': 'a\"b\\c/d\b\f\n\r\t',
            'label': 'alpha-\u03b1-\U0001f600-omega',
            'metrics': [i, -i, 0, -0.5e+2, 1.25e-4, True, False, None, {}],
        }
        for i in range(receipts_items)
    ]
    payload = {
        'cells': [
            {'kind': 'collar', 'cell_id': 'c0', 'physical_cell_id': 'p0', 'index': [0, 0, 0]},
            {'kind': 'exterior', 'cell_id': 'e0', 'volume_bounds_m3': [['0x1', '0x2'], ['0x3', '0x4']]},
        ],
        'grid_id': _ident('grid'),
        'grid_lines': [[['0x0', '0x1'], ['0x1', '0x1']], [['0x0', '0x1'], ['0x1', '0x1']], [['0x0', '0x1'], ['0x1', '0x1']]],
        'interval_id': _ident('interval'),
        'parent_partition_id': _ident('parent-part'),
        'partition_id': _ident('part'),
        'physical_measure_receipts': receipts,
        'prior_trajectory_id': _ident('prior-traj'),
        'start_support_id': _ident('start-sup'),
        'start_time_s': ['0x0', '0x1'],
        'trajectory_id': _ident('traj'),
        'end_support_id': _ident('end-sup'),
        'end_time_s': ['0x1', '0x1'],
        'note_empty': {},
        'note_list': [],
    }
    raw = json.dumps(payload, ensure_ascii=True, separators=(',', ':'))
    if include_escaped_key:
        raw = '{"":null,"k\\"\\\\\\/\\u0078":"escaped-val",' + raw[1:]
    return raw.encode('utf-8')


class SelectiveBoundsParityTests(unittest.TestCase):
    def test_missing_and_tied_surfaces_share_one_sparse_scan(self):
        budget = R.WorkBudget(64 << 20)
        fields = dict(origin_m=[0, 0, 0], tangent_u=[1, 0, 0], tangent_v=[0, 1, 0],
                      coordinate_bounds_m=[0, 1, 0, 1])
        rows = [dict(face_id=str(j), physical_certificate_id=key)
                for j, key in enumerate(('missing', 'a"b', 'cached'))]
        record = dict(transfers=rows, physical_measure_receipts={
            'a"b': dict(face=fields), 'cached': dict(face=fields), 'unused': 'x' * 2048})
        graph = A._issue(A.SpatialALEGraph, record, budget)
        cache = {'2': (0, 'known')}
        with LIVE_SPATIAL.shared_read(graph), mock.patch.object(
                CRP, 'optional_member_spans', wraps=CRP.optional_member_spans) as scan:
            shared = LIVE_SPATIAL.open_record(graph)
            self.assertEqual(A._surface_key(shared, rows[2], cache), cache['2'])
            scan.assert_not_called()
            self.assertIsNone(A._surface_key(shared, rows[0], cache))
            expected = A._read_surface_key(record, rows[1])
            self.assertIsNotNone(expected)
            self.assertEqual(A._surface_key(shared, rows[1], cache), expected)
            self.assertEqual(A._surface_key(shared, rows[2], None), expected)
            self.assertEqual(scan.call_count, 1)
        self.assertEqual(graph.record(), record)
        del graph
        self.assertEqual(budget.reserved_bytes, 0)

    def test_selective_decode_matches_full_json_across_buffer_forms_and_nested_edges(self):
        blob = _build_synthetic_bounds_payload(include_escaped_key=True, receipts_items=350)
        full = json.loads(blob)
        names = (
            '',
            'k"\\/\u0078',
            'cells',
            'grid_id',
            'prior_trajectory_id',
            'start_support_id',
            'trajectory_id',
            'note_empty',
            'note_list',
        )
        expected = {k: full[k] for k in names}
        for variant in (blob, bytearray(blob), memoryview(blob)):
            self.assertEqual(CRP.read_object_members(variant, names), expected)
        # Non-contiguous or multi-byte views must refuse rather than copying uncharged.
        spaced = bytearray(len(blob) * 2)
        spaced[::2] = blob
        with memoryview(spaced)[::2] as strided:
            with self.assertRaises(TypeError):
                CRP.read_object_members(strided, names)
        with memoryview(blob).cast('H') as wide:
            with self.assertRaises(TypeError):
                CRP.member_spans(wide, ('cells',))
        with memoryview(blob).cast('B', shape=(1, len(blob))) as view_2d:
            with self.assertRaises(TypeError):
                CRP.member_spans(view_2d, ('cells',))

        # Escaped ASCII key, non-BMP surrogate-pair escaped key, empty selection, and duplicates.
        esc_blob = (
            b'{"\\u0063ells":[1,2,3],"\\ud83d\\ude00":"smile",'
            b'"physical_measure_receipts":[{"k":1}],"trajectory_id":"t0"}'
        )
        self.assertEqual(CRP.read_object_members(esc_blob, ('cells', '\U0001f600', 'trajectory_id')),
                         {'cells': [1, 2, 3], '\U0001f600': 'smile', 'trajectory_id': 't0'})
        self.assertEqual(CRP.read_object_members(esc_blob, ()), {})
        self.assertEqual(CRP.read_object_members(esc_blob, ('cells', 'cells')), {'cells': [1, 2, 3]})
        self.assertEqual(CRP.read_object_members(esc_blob, (k for k in ('cells', 'trajectory_id'))),
                         {'cells': [1, 2, 3], 'trajectory_id': 't0'})
        self.assertEqual(CRP.read_object_members(b'{}', ()), {})

        # Embedded object scan (`start > 0`) stops at inner closing brace.
        embedded = b'{"outer":  {"cells":[7,8],"z":null} , "ignored_after": [1,2]}'
        start = embedded.index(b'{"cells"')
        span = CRP.member_span(embedded, 'cells', start=start)
        self.assertEqual(json.loads(embedded[span[0]:span[1]]), [7, 8])

    def test_early_exit_skips_trailing_bytes_and_unrequested_keys(self):
        # Trusted early-exit contract: stop immediately once all requested keys finish,
        # without traversing trailing garbage, unrequested corrupt members, or EOF bytes.
        for jit in (False, True):
            with self.subTest(jit=jit):
                self.assertEqual(
                    CRP._member_spans_impl(b'{"a":1,"bad":GARBAGE}', ('a',), use_jit=jit),
                    {'a': (5, 6)},
                )
                self.assertEqual(
                    CRP._member_spans_impl(b'{"a":{"k":[1,2]},"bad":NaN} trailing', ('a',), use_jit=jit),
                    {'a': (5, 16)},
                )
                self.assertEqual(
                    CRP._member_spans_impl(b'{"a":true} trailing', ('a',), use_jit=jit),
                    {'a': (5, 9)},
                )
                self.assertEqual(
                    CRP._member_spans_impl(b'{"a":1} trailing', (), use_jit=jit),
                    {},
                )
                self.assertEqual(
                    CRP._member_spans_impl(b'{"a":1,"a":2}', ('a',), use_jit=jit),
                    {'a': (5, 6)},
                )
                self.assertEqual(
                    CRP._member_spans_impl(b'{"a":1,"a":2,"b":3,"bad":!}', ('a', 'b'), use_jit=jit),
                    {'a': (11, 12), 'b': (17, 18)},
                )

        # On >1 MiB payload where requested key precedes huge tail, only first chunk is scanned.
        big_tail = b'{"cells":[1,2],"physical_measure_receipts":' + b'[1,2,3],' * 200000 + b'0}'
        self.assertGreater(len(big_tail), CRP._JIT_MIN_BYTES)
        checks = [0]

        def count_checks():
            checks[0] += 1

        self.assertEqual(CRP.member_spans(big_tail, ('cells',), check=count_checks), {'cells': (9, 14)})
        self.assertEqual(checks[0], 1)

    def test_deep_nesting_many_keys_and_chunked_cancellation(self):
        # >64 nesting depth exercises stack growth; >256 keys skips unrequested keys without growing span table.
        deep = b'{"a":' + b'[' * 200 + b'1' + b']' * 200 + b',"b":true}'
        self.assertEqual(CRP.read_object_members(deep, ('b',)), {'b': True})

        many = {f'k{i:03d}': i for i in range(320)}
        many_bytes = json.dumps(many).encode('utf-8')
        budget = R.WorkBudget(4 << 20)
        self.assertEqual(CRP.read_object_members(many_bytes, ('k000', 'k319'), budget=budget), {'k000': 0, 'k319': 319})
        self.assertEqual(budget.reserved_bytes, 0)

        # Cancellation callback triggers across >1 MiB (_CHECK_CHUNK) payload with zero leaked budget.
        big = _build_synthetic_bounds_payload(receipts_items=9000)
        self.assertGreater(len(big), CRP._CHECK_CHUNK)
        calls = [0]

        def cancel_on_second():
            calls[0] += 1
            if calls[0] >= 2:
                raise _CancelStop('stopped mid-scan')

        with self.assertRaises(_CancelStop):
            CRP.read_object_members(big, ('cells', 'trajectory_id'), budget=budget, check=cancel_on_second)
        self.assertEqual(budget.reserved_bytes, 0)

        # Uncancelled multi-chunk scan matches full json.loads cleanly.
        self.assertEqual(
            CRP.read_object_members(big, ('cells', 'prior_trajectory_id', 'trajectory_id'), budget=budget)['trajectory_id'],
            json.loads(big)['trajectory_id'],
        )
        self.assertEqual(budget.reserved_bytes, 0)


class JitThresholdAndFallbackParityTests(unittest.TestCase):
    def test_njit_and_python_scanner_produce_identical_spans(self):
        cases = (
            (_build_synthetic_bounds_payload(include_escaped_key=True, receipts_items=120),
             ('', 'k"\\/\u0078', 'cells', 'physical_measure_receipts', 'trajectory_id')),
            (b' \t\r\n{\n"n":-12.34e+5,\t"b":false,"z":null,"u":"\\ud83d\\ude00\xc3\xa9"}\r\n ',
             ('n', 'b', 'z', 'u')),
            (json.dumps({f'm{i}': [i, i + 1] for i in range(280)}).encode('utf-8'), ('m0', 'm279')),
            (b'{"deep":' + b'{"k":' * 90 + b'1' + b'}' * 90 + b',"after":"ok"}', ('deep', 'after')),
        )
        for blob, names in cases:
            jit_spans = CRP._member_spans_impl(blob, names, use_jit=True)
            py_spans = CRP._member_spans_impl(blob, names, use_jit=False)
            self.assertEqual(jit_spans, py_spans)
            for k, (s, e) in jit_spans.items():
                self.assertEqual(json.loads(blob[s:e]), json.loads(blob)[k])

    def test_below_jit_threshold_skips_numba_and_above_uses_jit(self):
        self.assertEqual(CRP._JIT_MIN_BYTES, 1_048_576)
        small = _build_synthetic_bounds_payload(receipts_items=40)
        self.assertLess(len(small), CRP._JIT_MIN_BYTES)
        with mock.patch.object(CRP, '_compiled_scanner', side_effect=AssertionError('must not compile below 1 MiB')):
            got = CRP.read_object_members(small, ('cells', 'trajectory_id'))
            self.assertEqual(got['trajectory_id'], json.loads(small)['trajectory_id'])

        # Clean interpreter subprocess: < 1 MiB scan/decode must NOT import numba at all.
        src = CRP.Path(CRP.__file__).resolve()
        tectonics_src = str(src.parents[3])
        shared_src = str(src.parents[5] / 'shared' / 'src')
        code = (
            f"import sys; sys.path[:0] = [{tectonics_src!r}, {shared_src!r}];"
            "from atlas_tectonics._private.codecs import compact_restart_patch as CRP;"
            "blob = b'{\"cells\":[1,2],\"trajectory_id\":\"t0\"}';"
            "out = CRP.read_object_members(blob, ('cells', 'trajectory_id'));"
            "assert out == {'cells': [1, 2], 'trajectory_id': 't0'};"
            "assert 'numba' not in sys.modules, 'numba imported below threshold';"
            "assert CRP._COMPILED_SCANNER[0] is None;"
            "print('OK')"
        )
        child = subprocess.run([sys.executable, '-I', '-B', '-c', code], capture_output=True, text=True, timeout=60)
        self.assertEqual(child.returncode, 0, child.stderr)
        self.assertEqual(child.stdout.strip(), 'OK')

        # At/above 1 MiB, default path (use_jit=None) invokes _compiled_scanner().
        large = b'{"cells":[1],"pad":"' + b'x' * CRP._JIT_MIN_BYTES + b'","trajectory_id":"t1"}'
        self.assertGreaterEqual(len(large), CRP._JIT_MIN_BYTES)
        with mock.patch.object(CRP, '_compiled_scanner', wraps=CRP._compiled_scanner) as spy:
            got_large = CRP.read_object_members(large, ('cells', 'trajectory_id'))
            self.assertEqual(spy.call_count, 1)
            self.assertEqual(got_large, {'cells': [1], 'trajectory_id': 't1'})

    def test_missing_numba_and_disable_jit_fall_back_to_pure_python(self):
        blob = _build_synthetic_bounds_payload(receipts_items=80)
        names = ('cells', 'prior_trajectory_id', 'trajectory_id')
        expected = {k: json.loads(blob)[k] for k in names}
        saved = CRP._COMPILED_SCANNER[0]
        try:
            CRP._COMPILED_SCANNER[0] = None
            with mock.patch.dict(sys.modules, {'numba': None}):
                self.assertIs(CRP._compiled_scanner(), False)
                self.assertEqual(CRP._member_spans_impl(blob, names, use_jit=True),
                                 CRP._member_spans_impl(blob, names, use_jit=False))
                self.assertEqual(CRP.read_object_members(blob, names), expected)

            import numba
            CRP._COMPILED_SCANNER[0] = None
            with mock.patch.object(numba.config, 'DISABLE_JIT', True):
                self.assertIs(CRP._compiled_scanner(), False)
                self.assertEqual(CRP.read_object_members(blob, names), expected)
        finally:
            CRP._COMPILED_SCANNER[0] = saved


class SpatialALEBoundsDifferentialMeshTests(unittest.TestCase):
    def _ale_fixture(self, budget, *, endpoint, receipts_items=600):
        funding, initial, support = octant(budget)
        interval_id = _ident('interval')
        row = dict(support.record(), interval_id=interval_id, current_geometry_id=None)
        support = D._issue(D.DifferentialSupport, row, budget)
        start = initial.record()
        record = {
            'cells': [c for c in start['cells'] if c['kind'] == 'collar'] + [dict(kind='exterior', cell_id=_ident('ext0'))],
            'end_support_id': support.support_id,
            'end_time_s': row['end_time_s'],
            'grid_id': start['grid_id'],
            'grid_lines': start['grid_lines'],
            'interval_id': interval_id,
            'parent_partition_id': _ident('parent-part'),
            'partition_id': start['partition_id'],
            'physical_measure_receipts': [
                {'face_id': f'receipt:{i:04d}', 'exact': [hex(i + 1), '0x1'], 'text': 'receipt\\payload\u03b2'}
                for i in range(receipts_items)
            ],
            'prior_trajectory_id': _ident('prior-traj'),
            'start_support_id': support.support_id,
            'start_time_s': row['start_time_s'],
            'trajectory_id': start['trajectory_id'],
        }
        encoded = json.dumps(record, sort_keys=True, separators=(',', ':')).encode('utf-8')
        return funding, support, encoded

    def test_build_differential_mesh_with_spatial_ale_bounds_matches_full_and_skips_receipts(self):
        for endpoint in ('end', 'start'):
            budget = R.WorkBudget(128 << 20, max_predicate_work_units=1 << 30)
            funding, support, encoded = self._ale_fixture(budget, endpoint=endpoint, receipts_items=600)
            ale_bounds = A._restore(A.SpatialALEBounds, encoded, budget)
            ref_bounds = SimpleNamespace(_json=encoded, bounds_id=ale_bounds.bounds_id,
                                         record=lambda enc=encoded: json.loads(enc))

            ref_mesh = H.build_differential_mesh(
                funding, ref_bounds, (support,), endpoint=endpoint, max_geometry_volume_error_m3=1,
                max_leaves=128, budget=budget, thermal_subdivisions=1, max_witness_refinements=0,
            )

            seen_loads_sizes = []
            orig_loads = json.loads

            def spy_loads(s, *args, **kwargs):
                seen_loads_sizes.append(len(s))
                return orig_loads(s, *args, **kwargs)

            with mock.patch.object(A.SpatialALEBounds, 'record', side_effect=AssertionError('full record() must not run')), \
                    mock.patch.object(CRP.json, 'loads', side_effect=spy_loads):
                ale_mesh = H.build_differential_mesh(
                    funding, ale_bounds, (support,), endpoint=endpoint, max_geometry_volume_error_m3=1,
                    max_leaves=128, budget=budget, thermal_subdivisions=1, max_witness_refinements=0,
                )

            self.assertEqual(ale_mesh._json, ref_mesh._json)
            self.assertTrue(all(sz < len(encoded) // 5 for sz in seen_loads_sizes), seen_loads_sizes)
            del ref_mesh, ale_mesh, ale_bounds, ref_bounds, funding, support

    def test_holder_members_refuses_compact_holder(self):
        class _Packed:
            pass
        holder = SimpleNamespace(_json=_Packed(), _resource=R.WorkBudget(1 << 20))
        with mock.patch.object(LIVE_SPATIAL.LIVE_COMPOSITE, 'is_compact', return_value=True):
            with self.assertRaisesRegex(LIVE_SPATIAL.ContractError, 'holder_members'):
                LIVE_SPATIAL.holder_members(holder, ('cells',))


class MalformedJsonRejectionTests(unittest.TestCase):
    def test_malformed_truncated_and_non_finite_rejected_before_exit(self):
        # Malformed tokens encountered before the requested key ('missing') is found must fail.
        bad_payloads = (
            b'',
            b'   \t\r\n  ',
            b'{',
            b'{"a"',
            b'{"a":',
            b'{"a":"unclosed',
            b'{"a":"\\',
            b'{"a":"\\u12',
            b'{"a":"\\u123g"}',
            b'{"a":"\\x41"}',
            b'{"a":"line\nbreak"}',
            b'{"a":"\x00"}',
            b'{"a":"\xff"}',
            b'{"a":"\xc0\xaf"}',
            b'{"a":"\x80"}',
            b'{"a":"\xed\xa0\x80"}',
            b'{"a":1,}',
            b'{a:1}',
            b'{"a" 1}',
            b'{"a":1 "b":2}',
            b'{"a":-}',
            b'{"a":+1}',
            b'{"a":01}',
            b'{"a":.5}',
            b'{"a":1.}',
            b'{"a":1e}',
            b'{"a":1e+}',
            b'{"a":tru}',
            b'{"a":truee}',
            b'{"a":fals}',
            b'{"a":nul}',
            b'{"a":123',
            b'{"a":true',
            b'{"a":-',
            b'{"a":{',
            b'{"a":[',
            b'\xef\xbb\xbf{"a":1}',
            b'{"a":NaN}',
            b'{"a":1,"physical_measure_receipts":[Infinity]}',
            b'{"a":1,"physical_measure_receipts":[-Infinity]}',
            b'{"a":1,"nested":[01]}',
        )
        for bad in bad_payloads:
            for jit in (True, False):
                with self.subTest(bad=bad[:32], jit=jit), self.assertRaises(json.JSONDecodeError):
                    CRP._member_spans_impl(bad, ('missing',), use_jit=jit)
        # Trailing garbage immediately after a matched literal ('truee' / missing comma) fails.
        for bad_after in (b'{"a":truee}', b'{"a":1 "b":2}', b'{"a":true'):
            for jit in (True, False):
                with self.subTest(bad_after=bad_after, jit=jit), self.assertRaises(json.JSONDecodeError):
                    CRP._member_spans_impl(bad_after, ('a',), use_jit=jit)
        # Non-finite constant inside a selected member is also rejected at decode.
        with self.assertRaises(json.JSONDecodeError):
            CRP.read_object_members(b'{"a":NaN}', ('a',))

    def test_non_object_depth_and_missing_key_rejected(self):
        for non_obj in (b'[1, 2]', b' "hello" ', b'123', b'true', b'false', b'null'):
            for jit in (True, False):
                with self.assertRaises(ValueError):
                    CRP._member_spans_impl(non_obj, (), use_jit=jit)

        too_deep = b'{"x":' + b'[' * 1025 + b'1' + b']' * 1025 + b'}'
        with self.assertRaisesRegex(ValueError, 'nesting depth exceeds'):
            CRP.member_spans(too_deep, ('x',))

        with self.assertRaises(KeyError):
            CRP.read_object_members(b'{"nested":{"cells":[]}}', ('cells',))
        with self.assertRaises(ValueError):
            CRP.member_spans(b'{"a":1}', ('a',), start=-1)
        with self.assertRaises(ValueError):
            CRP.member_spans(b'{"a":1}', ('a',), start=True)
        with self.assertRaises(json.JSONDecodeError):
            CRP.member_spans(b'{}', (), start=2)
        with self.assertRaises(TypeError):
            CRP.member_spans(b'{"a":1}', (123,))


class WorkBudgetAccountingTests(unittest.TestCase):
    def test_tight_budgets_refuse_and_leave_zero_reserved_bytes(self):
        # Scan reservation refuses before allocating working arrays.
        scan_tight = R.WorkBudget(32768)
        with self.assertRaises(R.MemoryLimitError):
            CRP.member_spans(b'{"a":1}', ('a',), budget=scan_tight)
        self.assertEqual(scan_tight.reserved_bytes, 0)

        # Escaped-key decode reservation refuses on large escaped key without leaking scan reservation.
        esc_big = b'{"\\u0061' + b'x' * 4096 + b'":1,"b":2}'
        key_tight = R.WorkBudget(80000)
        with self.assertRaises(R.MemoryLimitError):
            CRP.member_spans(esc_big, ('b',), budget=key_tight)
        self.assertEqual(key_tight.reserved_bytes, 0)

        # Tight decode budget refuses on second key cleanly with zero reserved bytes leaked.
        tiny = b'{"first":"' + b'x' * 64 + b'","second":"' + b'y' * 2048 + b'"}'
        # first span copy=65536+66, decode ~65536+4*66+128; second decode needs >65536+4*2050 so pick 140_000 limit.
        tight = R.WorkBudget(140000)
        with self.assertRaises(R.MemoryLimitError):
            CRP.read_object_members(tiny, ('first', 'second'), budget=tight)
        self.assertEqual(tight.reserved_bytes, 0)

        # Span-copy refusal leaves zero leaked reserved bytes.
        copy_tight = R.WorkBudget(65536 + 10)
        with self.assertRaises(R.MemoryLimitError):
            CRP.read_object_members(b'{"a":"' + b'z' * 64 + b'"}', ('a',), budget=copy_tight)
        self.assertEqual(copy_tight.reserved_bytes, 0)

    def test_successive_long_escaped_unrequested_keys_fit_single_key_budget(self):
        k1 = b'"\\u0061' + b'x' * 65536 + b'"'
        k2 = b'"\\u0062' + b'y' * 65536 + b'"'
        blob = b'{' + k1 + b':1,' + k2 + b':2,"target":3}'
        self.assertLess(len(blob), CRP._JIT_MIN_BYTES)
        # Scan reservation for ('target',) + one escaped-key decode at a time (strictly below two keys).
        scan_bytes = 65536 + 128 + 4 * (4 * len('target'))
        one_key_bytes = 4096 + 6 * len(k1)
        budget = R.WorkBudget(scan_bytes + one_key_bytes)
        self.assertLess(budget.max_bytes, scan_bytes + 2 * one_key_bytes)

        orig_reserve = budget.reserve
        retained_after_lease = []

        @contextlib.contextmanager
        def spy_reserve(count, *, category='work'):
            with orig_reserve(count, category=category):
                before = tracemalloc.get_traced_memory()[0]
                yield
                if category == 'selective-bounds-key-decode':
                    after = tracemalloc.get_traced_memory()[0]
                    retained_after_lease.append(after - before)

        was_tracing = tracemalloc.is_tracing()
        if not was_tracing:
            tracemalloc.start()
        try:
            with mock.patch.object(budget, 'reserve', side_effect=spy_reserve):
                spans = CRP.member_spans(blob, ('target',), budget=budget)
        finally:
            if not was_tracing:
                tracemalloc.stop()

        self.assertEqual(spans, {'target': (len(blob) - 2, len(blob) - 1)})
        self.assertEqual(budget.reserved_bytes, 0)
        self.assertEqual(budget.peak_reserved_bytes, scan_bytes + one_key_bytes)
        self.assertEqual(len(retained_after_lease), 2)
        self.assertLess(max(retained_after_lease), 4096)

    def test_object_failure_retires_child_and_keeps_live_borrow(self):
        import gc
        from atlas_tectonics._private.codecs.content_cache import create_retained_scope
        from atlas_tectonics._private.codecs.record_tables import RecordCodec
        from atlas_tectonics._private.integration.geometry import spatial_validation_patch as SV

        budget = R.WorkBudget(16 << 20)
        scope = create_retained_scope(budget, process_epoch='obj-retire-test')
        packed = RecordCodec().pack_record(
            {'cells': [{'cell_id': 'c0'}], 'spatial_graph': {'k': 1}},
            record_schema='atlas.spatial-working-record.v1', scope=scope, check=lambda: None,
        )
        root = packed.root()
        packed._owner._retire()
        live_borrow = None
        try:
            with contextlib.ExitStack() as stack:
                live_obj = LIVE_SPATIAL._Object(root, stack)
                val_obj = SV._Object(root, stack)
                cells_rows = live_obj['cells']
                sub_obj = val_obj['spatial_graph']
                live_borrow = sub_obj.ref.borrow()
                raise RuntimeError('boom')
        except RuntimeError:
            # _retire() cleared unborrowed cells ref while keeping borrowed spatial_graph alive.
            self.assertIsNone(cells_rows.ref._view)
            self.assertIsNotNone(live_borrow._view)
            self.assertGreater(budget.reserved_bytes, 0)
        del cells_rows, sub_obj, live_obj, val_obj
        live_borrow.close()
        root.close()
        del live_borrow, root
        gc.collect()
        scope.close()
        gc.collect()
        self.assertEqual(budget.reserved_bytes, 0)

    def test_shared_read_receipt_span_and_cells_only_retain_leases_on_failure(self):
        import gc
        budget = R.WorkBudget(64 << 20)
        fields = dict(origin_m=[0, 0, 0], tangent_u=[1, 0, 0], tangent_v=[0, 1, 0],
                      coordinate_bounds_m=[0, 1, 0, 1])
        row = dict(face_id='0', physical_certificate_id='cert-0')
        record = dict(
            cells=[dict(cell_id='c0', kind='exterior')],
            transfers=[row],
            physical_measure_receipts={'cert-0': dict(face=fields), 'unused': 'x' * 2048},
        )
        graph = A._issue(A.SpatialALEGraph, record, budget)
        base = budget.reserved_bytes

        # 1. shared_read + ReceiptSpan (_ensure_spans, surface_fields, materialize) keep leases on escaping error.
        try:
            with LIVE_SPATIAL.shared_read(graph):
                shared = LIVE_SPATIAL.open_record(graph)
                span = shared['physical_measure_receipts']
                span.surface_fields(shared, 'cert-0', ('origin_m',))
                span.materialize()
                peak_open = budget.reserved_bytes
                self.assertGreater(peak_open, base)
                raise RuntimeError('stop-in-shared-read')
        except RuntimeError as exc:
            self.assertGreater(budget.reserved_bytes, base)
            self.assertTrue(getattr(exc, '_integration_workspace_owners', ()))
            R._drop_preserved_workspaces(exc)
        else:
            self.fail('expected RuntimeError from shared_read block')
        del shared, span
        gc.collect()
        self.assertEqual(budget.reserved_bytes, base)

        # 2. cells_only keeps decoded cells lease charged while escaping error holds record.
        try:
            with LIVE_SPATIAL.cells_only(graph) as only:
                self.assertEqual(only['cells'], record['cells'])
                self.assertGreater(budget.reserved_bytes, base)
                raise RuntimeError('stop-in-cells-only')
        except RuntimeError as exc:
            self.assertGreater(budget.reserved_bytes, base)
            self.assertTrue(getattr(exc, '_integration_workspace_owners', ()))
            R._drop_preserved_workspaces(exc)
        else:
            self.fail('expected RuntimeError from cells_only block')
        del only
        gc.collect()
        self.assertEqual(budget.reserved_bytes, base)

        # 3. GeneratorExit via .close() frees cleanly with no RuntimeError.
        cm = LIVE_SPATIAL.cells_only(graph)
        cm.__enter__()
        self.assertGreater(budget.reserved_bytes, base)
        cm.gen.close()
        del cm
        gc.collect()
        self.assertEqual(budget.reserved_bytes, base)
        del graph
        self.assertEqual(budget.reserved_bytes, 0)


if __name__ == '__main__':
    unittest.main()
