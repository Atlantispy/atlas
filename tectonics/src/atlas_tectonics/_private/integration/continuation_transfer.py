"""Narrow caller plumbing for the first interval after an admitted restart.

No source file is written here, no physical stage runs and no funding identity
is changed. The current workflow supplies the exact retained parent bridge.
After a new current-plan partition exists, subsequent calls pass None and use
the original strict geometry binding. Pressure/funding plumbing is separately
owned by funding_transfer; this module does not substitute for that capability.
"""
from atlas_shared.errors import AtlasError


class ContinuationTransferRefused(ValueError, AtlasError):
    pass


def select_parent_transfer(parent_partition, funding, collar, budget, transfer):
    """Validate an explicit typed bridge; it cannot alias another old parent."""
    if transfer is None:
        return None                  # ordinary default performs no added work
    from atlas_tectonics._private.integration import workflow_transfer as W
    if getattr(parent_partition, '_compact', None) is not None:
        return _select_compact_parent(parent_partition, funding, collar, budget, transfer)
    _scratch = W._decode_allocation(budget, parent_partition._json)
    body = parent_partition.record()
    if body.get('collar_plan_id') == collar.plan_id:
        return None                  # later current-plan partitions stay strict
    if not transfer.matches(body, funding=funding, collar=collar, budget=budget):
        raise ContinuationTransferRefused('geometry transfer does not name this exact historical parent')
    return transfer


def _select_compact_parent(parent_partition, funding, collar, budget, transfer):
    # A compact parent refuses record(); its short marker _json is not a body.
    # Read the one header scalar as an owned row; identity stays with the view.
    from atlas_tectonics._private.integration.geometry.partition_native_patch import compact_view, partition_fields
    view = compact_view(parent_partition)
    header = partition_fields(parent_partition, ('collar_plan_id',))
    if header.value.get('collar_plan_id') == collar.plan_id:
        return None                  # later current-plan partitions stay strict
    if not transfer.matches_compact(view, funding=funding, collar=collar, budget=budget):
        raise ContinuationTransferRefused('geometry transfer does not name this exact historical parent')
    return transfer


def parent_geometry_transfer(workflow, parent_partition):
    """Obtain the capability from the actual current migrated workflow only."""
    base = getattr(workflow, '_migration', None)
    if base is None:
        return None
    workflow._refresh()
    return select_parent_transfer(parent_partition, workflow._funding, workflow._collar,
                                  workflow._budget, base._bridge)
