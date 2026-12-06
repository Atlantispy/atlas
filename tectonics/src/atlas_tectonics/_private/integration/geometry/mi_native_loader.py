"""Process-local selection and ctypes declarations for the optional MI leaf kernel."""
from __future__ import annotations

import ctypes as C
import os
import sys
from functools import lru_cache

from atlas_tectonics._validation import TectonicsError

MI_KERNEL_KEY = 'atlas_tectonics/_private/native/atlas_mi_kernel.dll'
MI_KERNEL_SHA256 = '2ba01a75b54b5b38e2edabc51861a5667a0968efae5e6c87ad0d3efcd4e70535'
ABI_VERSION = 2
CONTRACT = bytes.fromhex('6b914f2c83d71a559e0472c83b61af104d82e5197c33a06e28f4519b0dc677e2')
MAX_EDGES = 256
STACK_ALLOWANCE = 512 * 1024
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
        'num_clip_edges', 'flow_neg_edge', 'flow_pos_edge', 'flags', '_pad0',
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
    ]


class AtlasLeafPassInput(C.Structure):
    _fields_ = [
        ('pass_kind', U), ('bounds0_zero', U), ('bounds_point', U), ('has_known', U),
        ('disp_iv', AtlasDecIv80), ('velocity', AtlasJet80 * 2),
        ('preloaded_mask', AtlasEdgeBitset), ('known_pos_mask', C.c_uint64 * 4),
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
        ('crossing_x', AtlasJet80), ('crossing_y', AtlasJet80),
    ]


def _bind(dll):
    def bind(name, *args, result=Int32):
        fn = getattr(dll, 'atlas_mi_' + name)
        fn.argtypes = args
        fn.restype = result

    iv, jet = P(AtlasDecIv80), P(AtlasJet80)
    bind('abi_version', result=U)
    bind('contract_digest', P(C.c_uint8))
    bind('arena_required_bytes', U, U, U, U, result=C.c_size_t)
    bind('arena_init', Buf, C.c_size_t, P(AtlasLeafConfig))
    bind('arena_set_line', Buf, U, jet)
    bind('arena_set_sign', Buf, U, U, U, U)
    for op in ('add', 'sub', 'mul', 'div'):
        bind('iv_' + op, iv, iv, iv)
        bind('jet_' + op, jet, jet, jet)
    bind('jet_sqrt', jet, jet)
    bind('jet_scale_iv', jet, iv, jet)
    bind('rotated_jets', iv, iv, jet)
    bind('leaf_begin', Buf, P(AtlasLeafPassInput))
    bind('leaf_step', Buf, P(AtlasYieldReply), P(AtlasYieldReq))
    bind('leaf_outputs', Buf, jet, jet, P(U))
    bind('enclose_leaf', jet, jet, iv, iv, iv)


def _canary(dll):
    digest = (C.c_uint8 * 32)()
    if dll.atlas_mi_abi_version() != ABI_VERSION or dll.atlas_mi_contract_digest(digest) or bytes(digest) != CONTRACT:
        raise MIKernelPinError('MI kernel ABI mismatch')

    def point(n):
        a = AtlasJet80()
        for rec in (a.c[0].lo, a.c[0].hi):
            rec.v[0], rec.v[2] = int(n < 0), abs(n)
        return a

    two, three, six, out = point(2), point(3), point(6), AtlasJet80()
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
    coeff, deriv, weights, pairs = (AtlasJet80 * 2)(), (AtlasJet80 * 2)(), (AtlasDecIv80 * 6)(), (AtlasDecIv80 * 2)()
    coeff[0], weights[0] = two, three.c[0]
    if dll.atlas_mi_enclose_leaf(coeff, deriv, weights, AtlasDecIv80(), pairs) or bytes(pairs[0]) != bytes(six.c[0]):
        raise MIKernelPinError('MI kernel enclosure mismatch')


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
