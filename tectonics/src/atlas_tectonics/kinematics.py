"""E01/E02: proper finite rotations and oriented, prescribed boundary motion.

No plate topology, force balance or interpretation as measured fault slip is inferred.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any

import numpy as np

from atlas_tectonics._validation import FloatArray, TectonicsError, read_array as array, frozen, scalar, input_shape
from atlas_tectonics.integration.resources import elements, select_budget
from atlas_tectonics.integration.resources import _immutable_deepcopy


def _vector(value: Any, dimensions: int, name: str) -> FloatArray:
    if input_shape(value, name) != (dimensions,):
        raise TectonicsError(f"{name}: expected {dimensions} components")
    out = array(value, name, ndim=1)
    if out.shape != (dimensions,):
        raise TectonicsError(f"{name}: expected {dimensions} components")
    return out


def _unit(vector: FloatArray) -> FloatArray:
    # Scale first: a subnormal norm can round to an incorrect divisor.
    scale = float(np.max(np.abs(vector)))
    if scale == 0 or not math.isfinite(scale):
        raise TectonicsError("finite nonzero vector required")
    scaled = vector / scale
    return scaled / math.hypot(*scaled)


def _rotation_matrix(values: tuple[float, float, float, float]) -> FloatArray:
    """The frozen 3x3 matrix of quaternion components (w,x,y,z), used as given."""
    w, x, y, z = values
    matrix = np.array(((1 - 2*(y*y + z*z), 2*(x*y - z*w), 2*(x*z + y*w)),
                       (2*(x*y + z*w), 1 - 2*(x*x + z*z), 2*(y*z - x*w)),
                       (2*(x*z - y*w), 2*(y*z + x*w), 1 - 2*(x*x + y*y))))
    return frozen(matrix)


@dataclass(frozen=True, slots=True)
class Rotation:
    """Unit quaternion (w,x,y,z); normalisation preserves a proper rotation.

    Construction normalises. A pickle, copy or inverse() of an existing rotation
    keeps its stored unit components exactly, so repeated transfers cannot drift.
    """
    quaternion: tuple[float, float, float, float]
    _matrix: FloatArray = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        q = _vector(self.quaternion, 4, "quaternion")
        values = tuple(float(x) for x in _unit(q))
        object.__setattr__(self, "quaternion", values)
        object.__setattr__(self, "_matrix", _rotation_matrix(values))

    @classmethod
    def from_axis_angle(cls, axis: Any, angle_rad: float) -> Rotation:
        vector = _vector(axis, 3, "axis")
        vector = _unit(vector)
        half_angle = math.remainder(scalar(angle_rad, "angle_rad"), 2 * math.pi) / 2
        return cls((math.cos(half_angle), *(vector * math.sin(half_angle))))

    def inverse(self) -> Rotation:
        w, x, y, z = self.quaternion
        # Negation keeps the norm exactly: the conjugate is stored as it is.
        return _restore_rotation((w, -x, -y, -z))

    def then(self, following: Rotation) -> Rotation:
        """Apply this rotation first, then following (ordered Hamilton product)."""
        if not isinstance(following, Rotation):
            raise TectonicsError("following must be a Rotation")
        a, b, c, d = following.quaternion
        w, x, y, z = self.quaternion
        return Rotation((a*w-b*x-c*y-d*z, a*x+b*w+c*z-d*y,
                         a*y-b*z+c*w+d*x, a*z+b*y-c*x+d*w))

    @property
    def matrix(self) -> FloatArray:
        """Immutable 3x3 operator with a private descriptor; 72 retained data bytes."""
        return self._matrix.view()

    @property
    def setup_bytes(self) -> int:
        return self._matrix.nbytes

    def apply(self, positions_m: Any, *, budget=None, backend: str = "matrix",
              batch_vectors: int = 65_536) -> FloatArray:
        """Rotate (...,3) positions. Reused matrix batches are the default.

        reference explicitly retains the prior quaternion cross-product formula.
        Matrix multiplication changes floating-point ordering: equivalence is
        bounded, not promised bitwise. Do not substitute old cached results.
        Caller arrays are never modified; all output is published immutably.
        """
        if backend not in ("matrix", "reference"):
            raise TectonicsError("rotation backend must be matrix or reference")
        if type(batch_vectors) is not int or batch_vectors <= 0:
            raise TectonicsError("batch_vectors must be a positive integer")
        shape = input_shape(positions_m, "positions_m")
        count = elements(shape)
        if not shape or shape[-1] != 3 or not count:
            raise TectonicsError("positions must be nonempty with final dimension 3")
        required = (128 * count if backend == "reference" else
                    32 * count + 24 * min(count // 3, batch_vectors) + 8192)
        with select_budget(budget).reserve(required):
            points = array(positions_m, "positions_m")
            if points.shape != shape:
                raise TectonicsError("input shape changed during capture")
            try:
                with np.errstate(over="raise", invalid="raise"):
                    if backend == "reference":
                        w, *xyz = self.quaternion
                        twice_cross = 2 * np.cross(xyz, points)
                        result = points + w * twice_cross + np.cross(xyz, twice_cross)
                    else:
                        flat = points.reshape(-1, 3)
                        result = np.empty(points.shape, dtype=np.float64)
                        output = result.reshape(-1, 3)
                        for start in range(0, flat.shape[0], batch_vectors):
                            np.matmul(flat[start:start+batch_vectors], self._matrix.T,
                                      out=output[start:start+batch_vectors])
                        del flat, output
                del points
                return frozen(result)
            except FloatingPointError as exc:
                raise TectonicsError("rotated coordinates exceed numerical range") from exc

    def apply_batches(self, position_batches, *, budget=None, backend="matrix",
                      batch_vectors=65_536):
        """Yield one complete immutable result per input batch, without prefetch.

        Consume/discard outputs to keep total RAM bounded. Each batch is a separate
        capture; mutating not-yet-submitted inputs changes that later request.
        Closing the iterator schedules nothing further and retains no reservation.
        """
        for positions in position_batches:
            yield self.apply(positions, budget=budget, backend=backend,
                             batch_vectors=batch_vectors)
            del positions

    def __reduce__(self):
        # Do not restore mutable derived matrix state from a generic object pickle.
        # The stored components are restored as they are; the constructor would
        # renormalise them. Pickles written before this still name the class.
        return (_restore_rotation, (self.quaternion,))

    __deepcopy__ = _immutable_deepcopy


def _restore_rotation(quaternion: Any) -> Rotation:
    """Rebuild a stored unit rotation from its components, without renormalising.

    Normalising an already-unit quaternion is not idempotent in binary64: each
    pickle, copy or inverse made through the constructor could move a component
    by one rounding unit. Four finite components whose norm is within 16 eps of
    one are taken exactly as stored; anything else is refused, not repaired.
    The constructor stores a norm within about one eps of one, so every
    constructed rotation passes. The check cannot tell that components came
    from the constructor: values up to 16 eps from unit norm, which the
    constructor would have normalised, are also kept as they are. This is a
    consistency check on restoration, not an accuracy tolerance. New rotations
    still go through the constructor.
    """
    values = tuple(float(x) for x in _vector(quaternion, 4, "stored quaternion"))
    if abs(math.hypot(*values) - 1) > 16 * np.finfo(float).eps:
        raise TectonicsError("stored quaternion is not a unit rotation")
    rotation = object.__new__(Rotation)
    object.__setattr__(rotation, "quaternion", values)
    object.__setattr__(rotation, "_matrix", _rotation_matrix(values))   # stored components, not renormalised
    return rotation


def rigid_velocity(positions_m: Any, angular_velocity_rad_s: Any, *, budget=None) -> FloatArray:
    """Instantaneous omega cross r, not a finite-interval chord velocity."""
    shape = input_shape(positions_m, "positions_m")
    count = elements(shape)
    if not shape or shape[-1] != 3 or not count:
        raise TectonicsError("positions must have final dimension 3")
    with select_budget(budget).reserve(64 * count):
        points = array(positions_m, "positions_m")
        omega = _vector(angular_velocity_rad_s, 3, "angular_velocity_rad_s")
        if points.shape != shape:
            raise TectonicsError("positions must have final dimension 3")
        try:
            with np.errstate(over="raise", invalid="raise"):
                velocity = np.cross(omega, points)
        except FloatingPointError as exc:
            raise TectonicsError("rigid velocity exceeds numerical range") from exc
        return frozen(velocity)


@dataclass(frozen=True, slots=True)
class BoundaryMotion:
    tangent: tuple[float, float]
    right_normal: tuple[float, float]
    relative_right_minus_left_m_s: tuple[float, float]
    opening_m_s: float
    tangential_m_s: float
    left_relative_to_boundary_m_s: tuple[float, float]
    right_relative_to_boundary_m_s: tuple[float, float]


def boundary_motion(left_m_s: Any, right_m_s: Any, tangent_xy: Any,
                    boundary_m_s: Any) -> BoundaryMotion:
    """Local EN frame: right normal=(t_y,-t_x); positive opening is separation.

    Side/trace orientation is the caller's geometry declaration. No sidedness audit
    or conversion from this velocity diagnostic to physical slip is performed.
    """
    left = _vector(left_m_s, 2, "left_m_s")
    right = _vector(right_m_s, 2, "right_m_s")
    boundary = _vector(boundary_m_s, 2, "boundary_m_s")
    tangent = _vector(tangent_xy, 2, "tangent_xy")
    tangent = _unit(tangent)
    normal = np.array((tangent[1], -tangent[0]))
    try:
        with np.errstate(over="raise", invalid="raise"):
            relative = right - left
            left_local = left - boundary
            right_local = right - boundary
            opening = scalar(float(relative @ normal), "opening_m_s")
            tangential = scalar(float(relative @ tangent), "tangential_m_s")
    except FloatingPointError as exc:
        raise TectonicsError("boundary motion exceeds numerical range") from exc
    return BoundaryMotion(tuple(tangent), tuple(normal), tuple(relative),
                          opening, tangential,
                          tuple(left_local), tuple(right_local))
