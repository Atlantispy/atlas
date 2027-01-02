"""Bounded JSON reads for restart records."""
from hashlib import sha256
import json
from pathlib import Path

from atlas_tectonics._private.integration.geometry import reader_overlap_gate as G


def read_json(path, *, limit=8 << 20, pin=None, canonical=None):
    """Bounded, complete, identity-stable JSON read with the repaired sharing retry."""
    path = Path(path)
    def complete():
        with path.open('rb') as stream:
            raw = stream.read(limit+1)
        require(len(raw) <= limit, 'JSON record exceeds byte limit')
        digest = sha256(raw).hexdigest()
        require(pin is None or digest == pin, 'JSON record SHA-256 differs from supplied pin')
        try:
            value = json.loads(raw, parse_constant=G._nonfinite)
        except (ValueError, UnicodeError, RecursionError) as error:
            raise G.GateRefused('malformed bounded JSON record') from error
        require(canonical is None or canonical(value) == raw, 'JSON record must be canonical')
        return value, digest
    return G._retry_sharing(complete, 'bounded JSON record')


def require(condition, message):
    if not condition:
        raise G.GateRefused(message)
