from fractions import Fraction as Q
import math

from atlas_tectonics.integration.geometry import collar_geometry as G

def fund(source, owner, collar, budget):
    # Per-cell limits scale with the native cell volume; the fixture's 1/8 m3 cell gives 1e-8 m3 and 1e-7 J.
    native = collar._native
    cell = math.prod(Q(length)/n for length, n in zip(native.lengths_m, native.cells, strict=True))
    return G.fund_full_cells(*source[:2], collar, owner, max_cell_volume_width_m3=Q(8, 10**8)*cell,
        max_field_errors=dict(mass_kg=Q(0), enthalpy_j=Q(8, 10**7)*cell, source_kappa_mass_kg=Q(0)),
        max_leaves=512, budget=budget)
