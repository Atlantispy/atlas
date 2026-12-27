"""Lossless JSON payload for one moving wall field on the same mesh."""
from base64 import b64decode, b64encode

import numpy as np

from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q


def _pack(values):
    data = np.ascontiguousarray(values, dtype='<f8')
    return dict(shape=list(data.shape), f64le=b64encode(data).decode('ascii'))


def _unpack(record):
    return np.frombuffer(b64decode(record['f64le']), dtype='<f8').reshape(record['shape'])


def encode(profile):
    """Store Solved.profile only. Until the first speed change outer is an exact distance."""
    outer = profile['outer']
    return dict(degree=profile['degree'], change=_pack(profile['change']),
                need={wall: _pack(values) for wall, values in profile['need'].items()},
                outer=_pack(outer) if isinstance(outer, np.ndarray) else _enc(outer))


def decode(payload):
    """Return prior for contact_field.solve. Pass its degree too. Arrays borrow immutable decoded bytes."""
    outer = payload['outer']
    return dict(degree=payload['degree'], change=_unpack(payload['change']),
                need={wall: _unpack(values) for wall, values in payload['need'].items()},
                outer=_unpack(outer) if isinstance(outer, dict) else _q(outer))
