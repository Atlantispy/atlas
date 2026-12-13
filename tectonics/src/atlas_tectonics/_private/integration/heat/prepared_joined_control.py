"""Joined control for migrated restarts."""
from functools import partial

from atlas_tectonics._private.integration import runtime_joined_control as _control

_advance_current_interval = partial(_control._advance_current_interval, False)
ale_compute_context = partial(_control.ale_compute_context, False)
derivation = partial(_control.joined_derivation, False)
_check_reopened = _control._check_reopened
stream_allowance = _control.stream_allowance
created_tracer_bounds = _control.created_tracer_bounds
_retain_failure = _control._retain_failure
