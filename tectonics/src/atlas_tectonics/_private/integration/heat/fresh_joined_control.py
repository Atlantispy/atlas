"""Joined control for first and subsequent fresh intervals."""
from functools import partial

from atlas_tectonics._private.integration import runtime_joined_control as _control

_advance_current_interval = partial(_control._advance_current_interval, True)
ale_compute_context = partial(_control.ale_compute_context, True)
derivation = partial(_control.joined_derivation, True)
_check_reopened = _control._check_reopened
stream_allowance = _control.stream_allowance
created_tracer_bounds = _control.created_tracer_bounds
_retain_failure = _control._retain_failure
