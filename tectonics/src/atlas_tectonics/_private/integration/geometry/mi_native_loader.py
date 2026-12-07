"""Process-local selection and ctypes declarations for the optional MI leaf kernel."""
from __future__ import annotations

import ctypes as C
import os
import sys
from functools import lru_cache

from atlas_tectonics._validation import TectonicsError

MI_KERNEL_KEY = 'atlas_tectonics/_private/native/atlas_mi_kernel.dll'
MI_KERNEL_SHA256 = '0354afcdc37e5ebd4ca429abe50475de1c7864a21d990bbc772b38c4da265e63'
ABI_VERSION = 4
CONTRACT = bytes.fromhex('815b504e748c48337c2231365a6e8d310dcf53393780468ba20ccd2480d6b7dc')
MAX_EDGES = 256
STACK_ALLOWANCE = 512 * 1024
NOT_READY = 5

EDGE_HAS_FIXED_PULL = 1 << 3
EDGE_IS_FIXED_PLANE_CUT = 1 << 4
PASS_HAS_E1_E2 = 1 << 0
PASS_HAS_CONE1 = 1 << 1
PASS_IS_START = 1 << 2
REPLY_WORLD_NORMAL_ONLY = 1 << 6
REPLY_NEG_SIGN = 1 << 7
REPLY_HAS_OFFSET = 1 << 8
CHART_HAS_INV_DOT = 1 << 0
CHART_HAS_A_CONST = 1 << 1
CHART_HAS_JC_CONST = 1 << 2
CHART_HAS_B1_B2_CONST = 1 << 3
CHART_OUTWARD_ZERO = 0
CHART_OUTWARD_POS_ONE = 1
CHART_OUTWARD_NEG_ONE = 2
CHART_OUTWARD_IV = 3
U = C.c_uint32
Int32 = C.c_int32
P = C.POINTER
Buf = C.c_void_p


class MIKernelPinError(TectonicsError):
    """A requested or present native kernel cannot be admitted."""


class AtlasDec80Rec(C.Structure):
    _fields_ = [('v', C.c_int64 * 11)]


class AtlasDecIv80(C.Structure):
    _fields_ = [('lo', AtlasDec80Rec), ('hi', AtlasDec80Rec)]


class AtlasJet80(C.Structure):
    _fields_ = [('c', AtlasDecIv80 * 13)]


class AtlasEdgeBitset(C.Structure):
    _fields_ = [('w', C.c_uint64 * 4)]


class AtlasLeafConfig(C.Structure):
    _fields_ = [(name, U) for name in (
        'num_edges', 'max_poly_verts', 'ref_cap', 'jet_pool_cap', 'origin_bit',
        'num_clip_edges', 'flow_neg_edge', 'flow_pos_edge', 'flags', 'cone_one_edge',
    )] + [
        ('clip_edge_ids', U * MAX_EDGES), ('edge_flags', U * MAX_EDGES),
        ('equiv_class', U * MAX_EDGES), ('ray_compat', AtlasEdgeBitset * MAX_EDGES),
        ('init_poly_n', U), ('_pad1', U), ('init_poly_x', AtlasJet80 * 8),
        ('init_poly_y', AtlasJet80 * 8), ('init_poly_active', AtlasEdgeBitset * 8),
        ('rect_authority', (AtlasJet80 * 2) * 2),
        ('top_r2_iv', AtlasDecIv80), ('top_r2_third_iv', AtlasDecIv80),
        ('top_radius_jet', AtlasJet80), ('bot_r2_iv', AtlasDecIv80),
        ('bot_r2_third_iv', AtlasDecIv80), ('bot_radius_jet', AtlasJet80),
        ('one_sixth_iv', AtlasDecIv80),
        ('fixed_pull_cap', U), ('_pad2', U), ('fixed_pull_slot', U * MAX_EDGES),
    ]


class AtlasLeafPassInput(C.Structure):
    _fields_ = [
        ('pass_kind', U), ('bounds0_zero', U), ('bounds_point', U), ('has_known', U),
        ('disp_iv', AtlasDecIv80), ('velocity', AtlasJet80 * 2),
        ('preloaded_mask', AtlasEdgeBitset), ('known_pos_mask', C.c_uint64 * 4),
        ('pass_flags', U), ('_pad0', U), ('pass_skip_pull_mask', AtlasEdgeBitset),
        ('e1', AtlasJet80 * 3), ('e2', AtlasJet80 * 3), ('cone1', AtlasJet80 * 3),
    ]


class AtlasYieldReq(C.Structure):
    _fields_ = [
        ('yield_code', Int32), ('edge_id', U), ('poly_index', U), ('poly_count', U),
        ('aux_u32', U), ('aux_u32_b', U), ('active', AtlasEdgeBitset),
        ('jet_a', AtlasJet80), ('jet_b', AtlasJet80), ('jet_c', AtlasJet80),
        ('jet_d', AtlasJet80), ('iv_a', AtlasDecIv80), ('iv_b', AtlasDecIv80),
    ]


class AtlasYieldReply(C.Structure):
    _fields_ = [
        ('status', Int32), ('flags', U), ('jet_out', AtlasJet80), ('line_out', AtlasJet80 * 3),
        ('crossing_x', AtlasJet80), ('crossing_y', AtlasJet80), ('offset_iv', AtlasDecIv80),
    ]


class AtlasFixedPullSpec(C.Structure):
    _fields_ = [
        ('normal', AtlasJet80 * 3), ('neg_offset', AtlasDecIv80),
        ('sign', Int32), ('has_offset', U),
    ]


class AtlasChartIn(C.Structure):
    _fields_ = [
        ('flags', U), ('outward_mode', U),
        ('a', AtlasJet80 * 3), ('b', AtlasJet80 * 3),
        ('orig_dot_iv', AtlasDecIv80), ('jc_arg_iv', AtlasDecIv80), ('inv_dot_iv', AtlasDecIv80),
        ('a_const_in', AtlasJet80), ('jc_const_in', AtlasJet80),
        ('b1_const_in', AtlasJet80), ('b2_const_in', AtlasJet80),
        ('rel_a', AtlasDecIv80 * 3), ('rel_b', AtlasDecIv80 * 3),
        ('outward_sign_iv', AtlasDecIv80),
    ]


class AtlasChartOut(C.Structure):
    _fields_ = [
        ('normal', AtlasJet80 * 3), ('e1', AtlasJet80 * 3), ('e2', AtlasJet80 * 3),
        ('cone', AtlasJet80 * 3), ('vel', AtlasJet80 * 2), ('scaled_vel', AtlasJet80 * 2),
        ('scales', AtlasJet80 * 2), ('b1', AtlasJet80), ('_scratch', AtlasJet80 * 8),
    ]


def _bind(dll):
    def bind(name, *args, result=Int32):
        fn = getattr(dll, 'atlas_mi_' + name)
        fn.argtypes = args
        fn.restype = result

    iv, jet = P(AtlasDecIv80), P(AtlasJet80)
    bind('abi_version', result=U)
    bind('contract_digest', P(C.c_uint8))
    bind('arena_required_bytes', U, U, U, U, U, result=C.c_size_t)
    bind('arena_init', Buf, C.c_size_t, P(AtlasLeafConfig))
    bind('arena_set_line', Buf, U, jet)
    bind('arena_set_sign', Buf, U, U, U, U)
    bind('arena_set_fixed_pull', Buf, U, P(AtlasFixedPullSpec))
    bind('arena_get_line', Buf, U, jet)
    bind('iv_mul', iv, iv, iv)
    bind('jet_mul', jet, jet, jet)
    bind('jet_div', jet, jet, jet)
    bind('jet_sqrt', jet, jet)
    bind('rotated_jets', iv, iv, jet, jet, jet)
    bind('cross3', jet, jet, jet, jet, jet, jet, jet, jet, jet)
    bind('limb_chart_pre', P(AtlasChartIn), P(AtlasChartOut))
    bind('limb_chart_post', P(AtlasChartIn), P(AtlasChartOut))
    bind('leaf_begin', Buf, P(AtlasLeafPassInput))
    bind('leaf_step', Buf, P(AtlasYieldReply), P(AtlasYieldReq))
    bind('leaf_outputs', Buf, jet, jet, P(U))
    bind('enclose_leaf', jet, jet, iv, iv, iv)


def _canary(dll):
    if (C.sizeof(AtlasLeafConfig), C.sizeof(AtlasLeafPassInput), C.sizeof(AtlasYieldReply),
            C.sizeof(AtlasFixedPullSpec), C.sizeof(AtlasChartIn), C.sizeof(AtlasChartOut)) != (
            63816, 25464, 13912, 7048, 24648, 61776):
        raise MIKernelPinError('MI kernel struct layout mismatch')
    digest = (C.c_uint8 * 32)()
    if dll.atlas_mi_abi_version() != ABI_VERSION or dll.atlas_mi_contract_digest(digest) or bytes(digest) != CONTRACT:
        raise MIKernelPinError('MI kernel ABI mismatch')

    def point(n):
        a = AtlasJet80()
        for rec in (a.c[0].lo, a.c[0].hi):
            rec.v[0], rec.v[2] = int(n < 0), abs(n)
        return a

    zero, one, two, three, six, out = AtlasJet80(), point(1), point(2), point(3), point(6), AtlasJet80()
    if (dll.atlas_mi_iv_mul(two.c[0], three.c[0], out.c[0]) or bytes(out.c[0]) != bytes(six.c[0])
            or dll.atlas_mi_jet_mul(two, three, out) or bytes(out.c[0]) != bytes(six.c[0])
            or dll.atlas_mi_jet_div(six, three, out) or bytes(out.c[0]) != bytes(two.c[0])
            or dll.atlas_mi_jet_sqrt(point(-1), out) != 3):
        raise MIKernelPinError('MI kernel arithmetic mismatch')
    negative_zero = point(0)
    negative_zero.c[0].lo.v[0] = negative_zero.c[0].hi.v[0] = 1
    if dll.atlas_mi_iv_mul(negative_zero.c[0], two.c[0], out.c[0]) or bytes(out.c[0]) != bytes(negative_zero.c[0]):
        raise MIKernelPinError('MI kernel signed zero mismatch')
    big = point(9)
    big.c[0].lo.v[1] = big.c[0].hi.v[1] = 999999
    if dll.atlas_mi_iv_mul(big.c[0], two.c[0], out.c[0]) != 1:
        raise MIKernelPinError('MI kernel overflow mismatch')
    sub = point(1)
    sub.c[0].lo.v[1] = sub.c[0].hi.v[1] = -1_000_000
    coeff, deriv, weights, pairs = (AtlasJet80 * 2)(), (AtlasJet80 * 2)(), (AtlasDecIv80 * 6)(), (AtlasDecIv80 * 2)()
    coeff[0], weights[0] = two, three.c[0]
    if dll.atlas_mi_enclose_leaf(coeff, deriv, weights, AtlasDecIv80(), pairs) or bytes(pairs[0]) != bytes(six.c[0]):
        raise MIKernelPinError('MI kernel enclosure mismatch')

    posed, rates = (AtlasDecIv80 * 3)(), (AtlasDecIv80 * 3)()
    posed[0], rates[2] = one.c[0], one.c[0]
    c0, c1, c2 = AtlasJet80(), AtlasJet80(), AtlasJet80()
    if (dll.atlas_mi_rotated_jets(posed, rates, c0, c1, c2)
            or bytes(c0.c[0]) != bytes(one.c[0]) or bytes(c1.c[1]) != bytes(one.c[0])
            or any(c2.c[k].lo.v[2 + i] or c2.c[k].hi.v[2 + i] for k in range(13) for i in range(9))):
        raise MIKernelPinError('MI kernel rotated_jets mismatch')
    rates[2] = big.c[0]
    posed[0] = two.c[0]
    if dll.atlas_mi_rotated_jets(posed, rates, c0, c1, c2) != 1:
        raise MIKernelPinError('MI kernel rotated_jets overflow mismatch')
    rates[2] = sub.c[0]
    if dll.atlas_mi_rotated_jets(posed, rates, c0, c1, c2) != 2:
        raise MIKernelPinError('MI kernel rotated_jets fallback mismatch')

    if (dll.atlas_mi_cross3(one, zero, zero, zero, one, zero, c0, c1, c2)
            or bytes(c0.c[0]) != bytes(negative_zero.c[0])
            or bytes(c1.c[0]) != bytes(negative_zero.c[0])
            or bytes(c2) != bytes(one)):
        raise MIKernelPinError('MI kernel cross3 mismatch')
    if (dll.atlas_mi_cross3(one, zero, zero, zero, zero, negative_zero, c0, c1, c2)
            or bytes(c1.c[0]) != bytes(negative_zero.c[0])):
        raise MIKernelPinError('MI kernel cross3 signed zero mismatch')
    if (dll.atlas_mi_cross3(big, zero, zero, zero, two, zero, c0, c1, c2) != 1
            or dll.atlas_mi_cross3(sub, zero, zero, zero, two, zero, c0, c1, c2) != 2):
        raise MIKernelPinError('MI kernel cross3 status mismatch')

    cin, cout = AtlasChartIn(), AtlasChartOut()
    cin.flags = CHART_HAS_INV_DOT
    cin.outward_mode = CHART_OUTWARD_NEG_ONE
    cin.a[0], cin.b[1] = one, one
    cin.orig_dot_iv, cin.jc_arg_iv = one.c[0], one.c[0]
    cin.rel_a[1], cin.rel_a[2], cin.rel_b[2] = one.c[0], one.c[0], one.c[0]
    if (dll.atlas_mi_limb_chart_pre(cin, cout) or dll.atlas_mi_limb_chart_post(cin, cout)
            or bytes(cout.normal[2]) != bytes(one)
            or cout.b1.c[0].lo.v[0] != 1 or cout.cone[1].c[0].lo.v[0] != 0
            or cout.vel[0].c[0].lo.v[0] != 1 or cout.scaled_vel[0].c[0].lo.v[0] != 0
            or cout.scaled_vel[0].c[0].hi.v[0] != 0
            or list(cout.scaled_vel[0].c[0].lo.v[1:]) != list(cout.vel[0].c[0].hi.v[1:])
            or list(cout.scaled_vel[0].c[0].hi.v[1:]) != list(cout.vel[0].c[0].lo.v[1:])
            or cout.vel[1].c[0].lo.v[0] != 1 or cout.scaled_vel[1].c[0].lo.v[0] != 0):
        raise MIKernelPinError('MI kernel chart mismatch')
    cin.orig_dot_iv = point(-1).c[0]
    if dll.atlas_mi_limb_chart_pre(cin, cout) != 3:
        raise MIKernelPinError('MI kernel chart pre branch mismatch')
    cin.orig_dot_iv = one.c[0]
    cin.a[0], cin.b[1] = big, two
    if dll.atlas_mi_limb_chart_pre(cin, cout) != 1:
        raise MIKernelPinError('MI kernel chart pre overflow mismatch')
    cin.a[0], cin.b[1] = sub, two
    if dll.atlas_mi_limb_chart_pre(cin, cout) != 2:
        raise MIKernelPinError('MI kernel chart pre fallback mismatch')
    cin.a[0], cin.b[1] = one, one
    cin.jc_arg_iv = point(-1).c[0]
    if dll.atlas_mi_limb_chart_pre(cin, cout) or dll.atlas_mi_limb_chart_post(cin, cout) != 3:
        raise MIKernelPinError('MI kernel chart post branch mismatch')
    cin.jc_arg_iv = one.c[0]
    cin.rel_a[1], cin.rel_a[2] = two.c[0], AtlasDecIv80()
    cin.outward_mode = CHART_OUTWARD_IV
    cin.outward_sign_iv = big.c[0]
    if dll.atlas_mi_limb_chart_post(cin, cout) != 1:
        raise MIKernelPinError('MI kernel chart post overflow mismatch')
    cin.outward_sign_iv = sub.c[0]
    if dll.atlas_mi_limb_chart_post(cin, cout) != 2:
        raise MIKernelPinError('MI kernel chart post fallback mismatch')

    sz = dll.atlas_mi_arena_required_bytes(4, 4, 4, 16, 1)
    slab = C.create_string_buffer(sz)
    cfg = AtlasLeafConfig(num_edges=4, max_poly_verts=4, ref_cap=4, jet_pool_cap=16,
                          origin_bit=3, flow_neg_edge=0, flow_pos_edge=1,
                          cone_one_edge=0xFFFFFFFF, fixed_pull_cap=1)
    cfg.fixed_pull_slot[:] = [0xFFFFFFFF] * MAX_EDGES
    spec = AtlasFixedPullSpec(sign=1)
    line3 = (AtlasJet80 * 3)()
    if (not sz or dll.atlas_mi_arena_init(slab, sz, cfg)
            or dll.atlas_mi_arena_set_fixed_pull(slab, 0, spec)
            or dll.atlas_mi_arena_set_fixed_pull(slab, 1, spec) != -1
            or dll.atlas_mi_arena_get_line(slab, 0, line3) != NOT_READY):
        raise MIKernelPinError('MI kernel arena v4 mismatch')
    line3[0] = two
    if (dll.atlas_mi_arena_set_line(slab, 0, line3)
            or dll.atlas_mi_arena_get_line(slab, 0, line3)
            or bytes(line3[0]) != bytes(two)):
        raise MIKernelPinError('MI kernel arena_get_line mismatch')


def _load(path):
    from atlas_shared.exact.exact_arithmetic import _mapped_file

    from atlas_tectonics.integration.reuse import _file_hash

    if _file_hash(path) != MI_KERNEL_SHA256:
        raise MIKernelPinError('MI kernel SHA-256 mismatch')
    mapped = _mapped_file(path.name, MIKernelPinError)
    if mapped and not os.path.samefile(mapped, path):
        raise MIKernelPinError('different MI kernel already mapped')
    dll = C.CDLL(str(path), winmode=0x00000800)
    mapped = _mapped_file(path.name, MIKernelPinError)
    if not mapped or not os.path.samefile(mapped, path):
        raise MIKernelPinError('MI kernel mapping mismatch')
    _bind(dll)
    _canary(dll)
    return dll


def mode():
    value = os.environ.get('ATLAS_MI_NATIVE', 'auto').strip().lower()
    if value not in ('off', 'auto', 'required'):
        raise MIKernelPinError('invalid ATLAS_MI_NATIVE')
    return value


@lru_cache(maxsize=1)
def selected():
    """Select once per process before sealing. A present but invalid DLL always refuses."""
    choice = mode()
    if choice == 'off':
        return None
    if sys.platform == 'win32':
        from atlas_tectonics._private.codecs.compact_restart_patch import task_file
        path = task_file(MI_KERNEL_KEY)
        if path is not None:
            try:
                return _load(path)
            except (AttributeError, OSError) as exc:
                raise MIKernelPinError('cannot load MI kernel') from exc
    if choice == 'required':
        raise MIKernelPinError('required MI kernel unavailable')
    return None


def runtime():
    if selected() is None:
        return {'route': 'disabled' if mode() == 'off' else 'unavailable'}
    return {'route': 'compiled:rust-mi', 'sha256': MI_KERNEL_SHA256}


def require_factory(installed):
    if not installed and mode() == 'required':
        raise MIKernelPinError('required MI kernel needs the compiled leaf factory')
