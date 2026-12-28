"""What the ordinary heat step conducts into cells of a moving group that hold no plate contact's share."""
from fractions import Fraction as Q

from . import contact_score as score


def conducted_terms(layers, cells, before, after, faces, moves):
    """`contact_score.cells` takes this as ``terms``: heat the ordinary step conducted into each cell, J. All of it is wrong.

    Those cells are the collar's, whose own conduction is solved and booked, and plate cells the contacts don't reach.
    ``d_L`` and ``d_R`` in the group's record already have this for the cells that hold a share in ``layers``, also for
    heat the walls gave. ``before`` and ``after`` are every cell's heat around the step, ``moves`` what it booked out of
    each face's first cell without conducting it (`forward_kernel.Layers`). It is exact, with the step's own rest in it.
    `native_issuer` gives that step no heating, as transport has booked it. Only cells away from the globe's surfaces.
    """
    shared = {cell for row in layers.values() for own in row['shares'] for cell in own}
    found = {cell: Q(after[cell])-Q(before[cell]) for cell in cells if cell not in shared}
    for face, heat in moves.items():
        for (cell, _), sign in zip(faces[face][1], (1, -1), strict=False):
            if cell in found:
                found[cell] += sign*heat
    return {(None, 'cell', cell): {'mesh': score.Term(abs(heat))} for cell, heat in found.items()}
