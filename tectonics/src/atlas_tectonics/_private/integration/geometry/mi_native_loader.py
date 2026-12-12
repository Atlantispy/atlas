"""Process-local selection and ctypes declarations for the optional MI leaf kernel."""
from __future__ import annotations

import ctypes as C
import os
import sysconfig
from functools import lru_cache

from atlas_tectonics._validation import TectonicsError

MI_KERNEL_SHA256 = '4cf7f1a7068e6294ef2b656b720fbcef00d21fcd8197fa884439dd4e6176bcb0'
ABI_VERSION = 5
CONTRACT = bytes.fromhex('5fe72067e73f27e1ad51af2f3cc7310a85e7afa4f610bebc022022afa8b09611')
MAX_EDGES = 256
STACK_ALLOWANCE = 512 * 1024
NOT_READY = 5

EDGE_HAS_FIXED_PULL = 1 << 3
EDGE_IS_FIXED_PLANE_CUT = 1 << 4
EDGE_HAS_MOVING_CUT = 1 << 5
EDGE_TWO_RAY_CUT = 1 << 6
NEED_LINE_FALLBACK = 1 << 0
PASS_HAS_E1_E2 = 1 << 0
PASS_HAS_CONE1 = 1 << 1
PASS_IS_START = 1 << 2
REPLY_WORLD_NORMAL_ONLY = 1 << 6
REPLY_NEG_SIGN = 1 << 7
REPLY_HAS_OFFSET = 1 << 8
REPLY_POSED_NORMAL = 1 << 9
REPLY_POSED_RAYS = 1 << 10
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
        ('fixed_pull_cap', U), ('moving_cut_cap', U),
        ('fixed_pull_slot', U * MAX_EDGES), ('moving_cut_slot', U * MAX_EDGES),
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
        ('posed_a', AtlasDecIv80 * 3), ('posed_b', AtlasDecIv80 * 3),
    ]


class AtlasFixedPullSpec(C.Structure):
    _fields_ = [
        ('normal', AtlasJet80 * 3), ('neg_offset', AtlasDecIv80),
        ('sign', Int32), ('has_offset', U),
    ]


class AtlasMovingCutSpec(C.Structure):
    _fields_ = [
        ('rates_a', AtlasDecIv80 * 3), ('rates_b', AtlasDecIv80 * 3),
        ('neg_offset', AtlasDecIv80), ('sign', Int32),
        ('mode', U), ('has_offset', U), ('_pad', U),
    ]


class AtlasChartIn(C.Structure):
    _fields_ = [
        ('flags', U), ('outward_mode', U),
        ('posed_a', AtlasDecIv80 * 3), ('posed_b', AtlasDecIv80 * 3),
        ('rates_a', AtlasDecIv80 * 3), ('rates_b', AtlasDecIv80 * 3),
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
        ('ray_a', AtlasJet80 * 3), ('ray_b', AtlasJet80 * 3), ('vel_is_zero', U), ('_pad', U),
    ]


def _bind(dll):
    def bind(name, *args, result=Int32):
        fn = getattr(dll, 'atlas_mi_' + name)
        fn.argtypes = args
        fn.restype = result

    iv, jet = P(AtlasDecIv80), P(AtlasJet80)
    bind('abi_version', result=U)
    bind('contract_digest', P(C.c_uint8))
    bind('arena_required_bytes', U, U, U, U, U, U, result=C.c_size_t)
    bind('arena_init', Buf, C.c_size_t, P(AtlasLeafConfig))
    bind('arena_set_line', Buf, U, jet)
    bind('arena_set_sign', Buf, U, U, U, U)
    bind('arena_set_fixed_pull', Buf, U, P(AtlasFixedPullSpec))
    bind('arena_set_moving_cut', Buf, U, P(AtlasMovingCutSpec))
    bind('arena_get_line', Buf, U, jet)
    bind('arena_get_world_normal', Buf, U, jet)
    bind('iv_mul', iv, iv, iv)
    bind('jet_mul', jet, jet, jet)
    bind('jet_div', jet, jet, jet)
    bind('jet_sqrt', jet, jet)
    bind('rotated_jets', iv, iv, jet, jet, jet)
    bind('cross3', jet, jet, jet, jet, jet, jet, jet, jet, jet)
    bind('limb_chart_pre', P(AtlasChartIn), P(AtlasChartOut))
    bind('limb_chart_post', P(AtlasChartIn), P(AtlasChartOut))
    bind('leaf_begin', Buf, P(AtlasLeafPassInput))
    bind('leaf_begin_from_chart', Buf, P(AtlasLeafPassInput), P(AtlasChartOut))
    bind('leaf_step', Buf, P(AtlasYieldReply), P(AtlasYieldReq))
    bind('leaf_outputs', Buf, jet, jet, P(U))
    bind('enclose_leaf', jet, jet, iv, iv, iv)


def _canary(dll):
    if (C.sizeof(AtlasLeafConfig), C.sizeof(AtlasLeafPassInput), C.sizeof(AtlasYieldReply),
            C.sizeof(AtlasFixedPullSpec), C.sizeof(AtlasMovingCutSpec),
            C.sizeof(AtlasChartIn), C.sizeof(AtlasChartOut)) != (
            64840, 25464, 14968, 7048, 1248, 13032, 75512):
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
    cin.posed_a[0], cin.posed_b[1] = one.c[0], one.c[0]
    cin.orig_dot_iv, cin.jc_arg_iv = one.c[0], one.c[0]
    cin.rel_a[1], cin.rel_a[2], cin.rel_b[2] = one.c[0], one.c[0], one.c[0]
    def _eq_const_one(j):
        return (bytes(j.c[0]) == bytes(one.c[0])
                and not any(j.c[k].lo.v[2 + i] or j.c[k].hi.v[2 + i]
                            for k in range(1, 13) for i in range(9)))

    if (dll.atlas_mi_limb_chart_pre(cin, cout) or dll.atlas_mi_limb_chart_post(cin, cout)
            or not _eq_const_one(cout.ray_a[0]) or not _eq_const_one(cout.ray_b[1])
            or bytes(cout.normal[2]) != bytes(one) or cout.vel_is_zero != 0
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
    cin.posed_a[0], cin.posed_b[1] = big.c[0], two.c[0]
    if dll.atlas_mi_limb_chart_pre(cin, cout) != 1:
        raise MIKernelPinError('MI kernel chart pre overflow mismatch')
    cin.posed_a[0], cin.posed_b[1] = sub.c[0], two.c[0]
    if dll.atlas_mi_limb_chart_pre(cin, cout) != 2:
        raise MIKernelPinError('MI kernel chart pre fallback mismatch')
    cin.posed_a[0], cin.posed_b[1] = one.c[0], one.c[0]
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
    cin.outward_mode = CHART_OUTWARD_ZERO
    cin.rel_a[1], cin.rel_a[2], cin.rel_b[2] = one.c[0], one.c[0], one.c[0]
    if dll.atlas_mi_limb_chart_post(cin, cout) or cout.vel_is_zero != 1:
        raise MIKernelPinError('MI kernel chart vel_is_zero mismatch')

    sz = dll.atlas_mi_arena_required_bytes(6, 8, 16, 32, 1, 2)
    slab = C.create_string_buffer(sz)
    cfg = AtlasLeafConfig(num_edges=6, max_poly_verts=8, ref_cap=16, jet_pool_cap=32,
                          origin_bit=5, num_clip_edges=2, flow_neg_edge=0, flow_pos_edge=1,
                          cone_one_edge=0xFFFFFFFF, fixed_pull_cap=1, moving_cut_cap=2,
                          init_poly_n=3)
    cfg.clip_edge_ids[0], cfg.clip_edge_ids[1] = 2, 3
    cfg.fixed_pull_slot[:] = [0xFFFFFFFF] * MAX_EDGES
    cfg.moving_cut_slot[:] = [0xFFFFFFFF] * MAX_EDGES
    cfg.edge_flags[2] = EDGE_HAS_MOVING_CUT
    cfg.moving_cut_slot[2] = 0
    cfg.edge_flags[3] = EDGE_HAS_MOVING_CUT | EDGE_TWO_RAY_CUT
    cfg.moving_cut_slot[3] = 1
    cfg.init_poly_x[0], cfg.init_poly_y[0] = zero, zero
    cfg.init_poly_x[1], cfg.init_poly_y[1] = one, zero
    cfg.init_poly_x[2], cfg.init_poly_y[2] = zero, one
    spec = AtlasFixedPullSpec(sign=1)
    mc0 = AtlasMovingCutSpec(sign=1, mode=0, has_offset=0)
    mc1 = AtlasMovingCutSpec(sign=1, mode=1, has_offset=0)
    line3 = (AtlasJet80 * 3)()
    if (not sz or dll.atlas_mi_arena_init(slab, sz, cfg)
            or dll.atlas_mi_arena_set_fixed_pull(slab, 0, spec)
            or dll.atlas_mi_arena_set_fixed_pull(slab, 1, spec) != -1
            or dll.atlas_mi_arena_set_moving_cut(slab, 0, mc0)
            or dll.atlas_mi_arena_set_moving_cut(slab, 1, mc1)
            or dll.atlas_mi_arena_set_moving_cut(slab, 2, mc0) != -1
            or dll.atlas_mi_arena_get_line(slab, 0, line3) != NOT_READY
            or dll.atlas_mi_arena_get_world_normal(slab, 2, line3) != NOT_READY):
        raise MIKernelPinError('MI kernel arena v5 mismatch')
    line3[0] = two
    if (dll.atlas_mi_arena_set_line(slab, 0, line3)
            or dll.atlas_mi_arena_get_line(slab, 0, line3)
            or bytes(line3[0]) != bytes(two)):
        raise MIKernelPinError('MI kernel arena_get_line mismatch')

    cin_pass = AtlasChartIn(outward_mode=CHART_OUTWARD_POS_ONE, jc_arg_iv=one.c[0], orig_dot_iv=one.c[0],
                            flags=CHART_HAS_INV_DOT)
    cin_pass.posed_a[0], cin_pass.posed_b[1] = one.c[0], one.c[0]
    cin_pass.rel_a[1], cin_pass.rel_a[2], cin_pass.rel_b[2] = one.c[0], one.c[0], one.c[0]
    if dll.atlas_mi_limb_chart_pre(cin_pass, cout) or dll.atlas_mi_limb_chart_post(cin_pass, cout):
        raise MIKernelPinError('MI kernel chart for pass canary failed')
    pass_in = AtlasLeafPassInput(bounds0_zero=0, bounds_point=1)
    req, rep = AtlasYieldReq(), AtlasYieldReply()
    if (dll.atlas_mi_leaf_begin_from_chart(slab, pass_in, cout)
            or dll.atlas_mi_arena_get_world_normal(slab, 2, line3) != NOT_READY
            or dll.atlas_mi_leaf_step(slab, None, req) != 10
            or req.edge_id != 2 or req.aux_u32 != 0):
        raise MIKernelPinError('MI kernel moving cut yield10 canary failed')
    rep.status = 0
    rep.flags = REPLY_POSED_NORMAL
    rep.posed_a[0] = one.c[0]
    if (dll.atlas_mi_leaf_step(slab, rep, req) != 10
            or req.edge_id != 3 or req.aux_u32 != 0
            or dll.atlas_mi_arena_get_world_normal(slab, 2, line3)
            or not _eq_const_one(line3[0])):
        raise MIKernelPinError('MI kernel posed normal canary failed')
    mc1_sub = AtlasMovingCutSpec(sign=1, mode=1, has_offset=0)
    mc1_sub.rates_a[2] = sub.c[0]
    slab_sub = C.create_string_buffer(sz)
    if (dll.atlas_mi_arena_init(slab_sub, sz, cfg)
            or dll.atlas_mi_arena_set_moving_cut(slab_sub, 0, mc0)
            or dll.atlas_mi_arena_set_moving_cut(slab_sub, 1, mc1_sub)
            or dll.atlas_mi_leaf_begin_from_chart(slab_sub, pass_in, cout)
            or dll.atlas_mi_leaf_step(slab_sub, None, req) != 10):
        raise MIKernelPinError('MI kernel subnormal canary setup failed')
    rep.flags = REPLY_POSED_NORMAL
    rep.posed_a[0] = one.c[0]
    if dll.atlas_mi_leaf_step(slab_sub, rep, req) != 10 or req.edge_id != 3:
        raise MIKernelPinError('MI kernel subnormal canary step2 failed')
    rep.flags = REPLY_POSED_RAYS
    rep.posed_a[0], rep.posed_b[1] = two.c[0], one.c[0]
    if (dll.atlas_mi_leaf_step(slab_sub, rep, req) != 10
            or req.edge_id != 3 or req.aux_u32 != NEED_LINE_FALLBACK
            or dll.atlas_mi_arena_get_world_normal(slab_sub, 3, line3) != NOT_READY):
        raise MIKernelPinError('MI kernel NEED_LINE_FALLBACK canary failed')
    rep.flags = REPLY_WORLD_NORMAL_ONLY
    rep.line_out[2] = one
    if (dll.atlas_mi_leaf_step(slab_sub, rep, req) != 0
            or dll.atlas_mi_arena_get_world_normal(slab_sub, 3, line3) != NOT_READY):
        raise MIKernelPinError('MI kernel post-fallback completion canary failed')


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
    if sysconfig.get_platform() == 'win-amd64':
        from atlas_tectonics._private.codecs.compact_restart_patch import native_library
        path = native_library('atlas_mi_kernel.dll')
        try:
            available = path.is_file()
        except OSError:
            available = False
        if available:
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
