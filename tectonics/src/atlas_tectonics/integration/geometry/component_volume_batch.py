"""One support decode for sequential volume queries; no numerical result cache.

Private candidate. The immutable issued support and every numerical query keep
their original contracts. Only this owner's active support is materialised.
SPDX-License-Identifier: AGPL-3.0-only
"""
from contextlib import ExitStack
from typing import cast

from . import differential_geometry as D
from atlas_tectonics.integration.coupling.routing_views import (
    RoutingArena, _FailureOwner, _decode_workspace,
)


class _QueryFailureOwner:
    """Collectable even when retained query frames point back to this owner.

    A weakref.finalize callback would root stack -> cache.close -> cache.owner
    -> arena -> owner forever. This destructor has no global callback root;
    Python's cyclic finalisation closes the same stack after escaped frames
    and payloads die. Normal success releases explicitly and immediately.
    """

    def __init__(self, stack):
        self._stack = stack

    def release(self):
        stack, self._stack = self._stack, None
        if stack is not None:
            stack.close()

    def __del__(self):
        self.release()


class _QueryArena(RoutingArena):
    """An outer RoutingArena must not discard a failed query's ownership."""

    def __init__(self, budget):
        D.B._Arena.__init__(self, budget)
        self._failure_owner = _QueryFailureOwner(self.stack)

    def __exit__(self, kind, error, tb):
        if error is not None:
            owner = self._failure_owner
            # Keep ownership for an extracted traceback/frame independently of
            # the exception attribute overwritten by enclosing RoutingArenas.
            self._retained_query_owner = owner
            # Also cover an error whose traceback is explicitly cleared. A
            # complete diagnostic payload already keeps this same query owner.
            owners = getattr(error, '_component_volume_query_owners', ())
            error._component_volume_query_owners = (*owners, owner)
        return super().__exit__(kind, error, tb)


class ComponentVolumeQueries:
    """Context-bound, lazy input reuse for one immutable issued support.

    A new query arena gives each call its original scratch/cache/work lifetime.
    The input owner survives a normal context exit if a caught query failure
    still retains its record. No global pool, decoded routing row or output
    cache exists. This owner cannot be re-entered, used outside its context or
    reused after a query fails (its caller may still retain that failed query).
    """

    def __init__(self, support, *, budget, _record=None, _charge=None, _geometry=None, _reuse_poses=False):
        self._support, self._budget = support, budget
        self._geometry = _geometry  # with _record: the caller's (layer, box) of that record, used by every query
        self._given = _record       # the caller's decoded record of this support: charged as ours, not decoded again
        # With _record, a callable handing over the caller's live charge of it: adopted, not reserved twice.
        self._charge = _charge
        self._record = self._owner = self._shared_cache = None
        self._reuse_poses = _reuse_poses
        self._shared_geometry = [] if _geometry is None else None
        self._failed = False

    @property
    def cache_reserved_bytes(self):
        return 0 if self._shared_cache is None else self._shared_cache.reserved_bytes

    def __enter__(self):
        return self

    def __exit__(self, kind, error, tb):
        # Do not forcibly release the owner after a failure: a caught failed
        # query can still own its decoded input and owner cache until its last
        # reference dies. On normal exit, release the owner cache immediately.
        cache, self._shared_cache = self._shared_cache, None
        if cache is not None and not self._failed:
            cache.close()
        self._record = self._given = self._charge = self._geometry = self._shared_geometry = None
        self._owner = None
        self._support = None
        self._budget = None
        return False

    def measure(self, logical_cell_id, *, endpoint, max_width_m3, max_leaves,
                positive_witness=False, relative_error=None, _funded=None, _checkpoint=None, _component_index=None,
                _end_shell=False):
        try:
            return self._measure(logical_cell_id, endpoint=endpoint,
                max_width_m3=max_width_m3, max_leaves=max_leaves,
                positive_witness=positive_witness, relative_error=relative_error, _funded=_funded, _checkpoint=_checkpoint, _component_index=_component_index,
                _end_shell=_end_shell)
        except BaseException:
            self._failed = True
            self._geometry = self._shared_geometry = None
            raise

    def _measure(self, logical_cell_id, *, endpoint, max_width_m3, max_leaves,
                 positive_witness, relative_error, _funded, _checkpoint, _component_index, _end_shell):
        support, budget = cast(D.DifferentialSupport, self._support), self._budget
        with _QueryArena(budget) as arena:
            if self._owner is None:
                stack = ExitStack()
                if self._reuse_poses:
                    self._shared_cache = D._ComponentOwnerCache(budget)
                    stack.callback(self._shared_cache.close)
                self._owner = _FailureOwner(stack)
            # Install BEFORE any admission or decode can fail. The query's
            # error, complete payload or retained frame keeps this link alive.
            arena._failure_owner._component_volume_input_owner = self._owner
            if self._record is None:
                charge, self._charge = (None if self._charge is None else self._charge(budget)), None
                # The failure owner holds the adopted charge before the top-up can refuse, so a retained
                # failed query keeps its decoded row funded.
                held = stack.enter_context(ExitStack())
                if charge is not None:
                    held.push(charge)
                held.enter_context(budget.reserve(
                    4096 + (0 if charge is not None else support.decoded_capacity),
                    category='component-volume-decoded-input'))
                if self._given is not None:
                    self._record, self._given = self._given, None
                else:
                    decoder = ExitStack()
                    try:
                        decoder.enter_context(budget.reserve(_decode_workspace(support._json),
                            category='component-volume-decoder'))
                        self._record = support.record()
                    except BaseException:
                        stack.callback(decoder.close)
                        raise
                    else:
                        decoder.close()
            cache = self._shared_cache
            try:
                result = D._component_volume_bounds_decoded(support, logical_cell_id,
                    self._record, arena, endpoint=endpoint, max_width_m3=max_width_m3,
                    max_leaves=max_leaves, positive_witness=positive_witness,
                    budget=budget, relative_error=relative_error, _funded=_funded, _checkpoint=_checkpoint,
                    _component_index=_component_index, _geometry=self._geometry,
                    _shared_geometry=self._shared_geometry, _shared_cache=cache, _end_shell=_end_shell)
            except D.MemoryLimitError:
                if cache is None or cache.reserved_bytes == 0:
                    raise
            else:
                if _checkpoint is not None and positive_witness is True and relative_error is None:
                    _checkpoint.after(result, budget)
                return result
        cache.close()
        self._shared_cache = None
        with _QueryArena(budget) as arena:
            arena._failure_owner._component_volume_input_owner = self._owner
            return D._component_volume_bounds_decoded(support, logical_cell_id,
                self._record, arena, endpoint=endpoint, max_width_m3=max_width_m3,
                max_leaves=max_leaves, positive_witness=positive_witness,
                budget=budget, relative_error=relative_error, _funded=None, _checkpoint=None,
                _component_index=_component_index, _geometry=self._geometry,
                _shared_geometry=self._shared_geometry, _shared_cache=None, _end_shell=_end_shell)
