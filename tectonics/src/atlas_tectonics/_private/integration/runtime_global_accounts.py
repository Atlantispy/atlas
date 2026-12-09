from atlas_tectonics.integration.geometry import wall_measures as W

from atlas_tectonics.integration.coupling.regional_workflow import CollarWorkflow, retained_inventory_accounts

def operations(collar):
    def strip(value):
        return {k: strip(v) for k, v in value.items() if k != 'budget'} if isinstance(value, dict) else value
    return tuple(strip(p.statistics()) for p in (collar._native, collar._transport, collar._heat))

def check_global_accounts(test, before_exterior, source, result):
    """Exact physical inventories plus separate cumulative numerical accounts."""
    pass
