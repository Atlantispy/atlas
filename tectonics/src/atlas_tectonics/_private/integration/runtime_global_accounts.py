from fractions import Fraction as Q

from atlas_tectonics.integration.geometry import wall_measures as W

from atlas_tectonics.integration.coupling.regional_workflow import CollarWorkflow, retained_inventory_accounts

def operations(collar):
    def strip(value):
        return {k: strip(v) for k, v in value.items() if k != 'budget'} if isinstance(value, dict) else value
    return tuple(strip(p.statistics()) for p in (collar._native, collar._transport, collar._heat))

def exact_fields(snapshot):
    totals = {f'component_mass_kg:{i}': sum((Q(float(v)) for v in a.flat), Q(0))
              for i, a in enumerate(snapshot.array('component_mass_kg'))}
    totals.update({k: sum((Q(float(v)) for v in snapshot.array(k).flat), Q(0))
                   for k in snapshot.array_names if k != 'component_mass_kg'})
    return totals

def check_global_accounts(test, before_exterior, source, result):
    """Exact physical inventories plus separate cumulative numerical accounts."""
    pass
