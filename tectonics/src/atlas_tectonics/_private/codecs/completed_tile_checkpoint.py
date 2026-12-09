"""Qualification-only, identity-bound completed-tile storage; not IV1 state."""
import hashlib
import json
import sqlite3
from fractions import Fraction


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def tile_digest(generation, key, raw):
    return hashlib.sha256(canonical([generation, *key]) + b'\0' + raw).hexdigest()


def encode(value):
    return [format(value.numerator, 'x'), format(value.denominator, 'x')]


def decode(value):
    n, d = (int(x, 16) for x in value)
    return Fraction(n, d)


class Tiles:
    def __init__(self, path, generation):
        self.generation = digest(generation)
        self.tile_work_limit = generation.get('tile_ceiling', 1000000)
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.execute('PRAGMA journal_mode=DELETE')
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('CREATE TABLE IF NOT EXISTS generation (id TEXT PRIMARY KEY, payload BLOB NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS tile (generation TEXT NOT NULL, band INTEGER NOT NULL, i INTEGER NOT NULL, j INTEGER NOT NULL, k INTEGER NOT NULL, payload BLOB NOT NULL, digest TEXT NOT NULL, PRIMARY KEY(generation,band,i,j,k))')
        raw = canonical(generation)
        self.db.execute('BEGIN IMMEDIATE')
        try:
            rows = self.db.execute('SELECT id,payload FROM generation').fetchall()
            if not rows:
                self.db.execute('INSERT INTO generation VALUES (?,?)', (self.generation, raw))
            self.db.execute('COMMIT')
        except BaseException:
            self.db.execute('ROLLBACK')
            self.db.close()
            raise

    def close(self):
        self.db.close()

    def read(self, key, expected_ids):
        band, i, j, k = key
        length = self.db.execute('SELECT length(payload) FROM tile WHERE generation=? AND band=? AND i=? AND j=? AND k=?',
                                 (self.generation, band, i, j, k)).fetchone()
        if length is None:
            return None
        row = self.db.execute('SELECT payload,digest FROM tile WHERE generation=? AND band=? AND i=? AND j=? AND k=?',
                              (self.generation, band, i, j, k)).fetchone()
        raw, pin = row
        payload = json.loads(raw)
        result = payload.get('tile_result')
        try:
            Fraction(result['shell_volume'])
        except (ValueError, KeyError, TypeError, ZeroDivisionError) as exc:
            raise ValueError('checkpoint tile measures malformed') from exc
        return payload

    def insert(self, key, expected_ids, payload):
        raw = canonical(payload)
        pin = tile_digest(self.generation, key, raw)
        self.db.execute('BEGIN IMMEDIATE')
        try:
            old = self.read(key, expected_ids)
            if old is not None:
                if canonical(old) != raw:
                    raise ValueError('conflicting tile replay')
            else:
                self.db.execute('INSERT INTO tile VALUES (?,?,?,?,?,?,?)',
                                (self.generation, *key, raw, pin))
                self.read(key, expected_ids)
            self.db.execute('COMMIT')
        except BaseException:
            self.db.execute('ROLLBACK')
            raise

    def keys(self):
        return {tuple(row) for row in self.db.execute('SELECT band,i,j,k FROM tile WHERE generation=?', (self.generation,))}
