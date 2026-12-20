"""Synthetic three-output tectonic histories and their raw temporary stores."""
from contextlib import contextmanager
from dataclasses import replace

import numpy as np

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics.codecs.storage import ArrayStore, Compression, StoreLimits
from atlas_tectonics.history.tectonic_history import PreparedTectonicHistory, W04HistoryInput
from atlas_tectonics.integration.workflows.drained_column_workflow import advance_w03_columns
from atlas_tectonics.mechanics.evolving_flexure import PreparedEvolvingW04Support
from tests.fixtures.evolving_mechanics_fixtures import context, prepare as prepare_regional, request
from tests.fixtures.underthrust_fixtures import fixture as prepare_underthrust
from tests.fixtures.w03_workflow_fixtures import initialise, workflow_fixture
from tests.fixtures.w04_regional_fixtures import (ACCURACY, PERIODIC, datum, profile,
    supplied, surface)


CAP = 128 * 1024**2
SOURCE = 'supplied synthetic tectonic history; not geological calibration'
ROUTES = ('underthrust', 'w04', 'regional')
LIMITS = StoreLimits(65536, 8 * 1024**2, 64 * 1024**2)


def open_store(path, budget, cls=ArrayStore):
    """Use an explicit raw temporary store under the producer's shared cap."""
    return cls(path, limits=LIMITS,
               compression=Compression(codec='raw', shuffle='none'), budget=budget)


def make_history_case(route, *, budget=None, regional_n=4, cells=8):
    """Return an open borrowed producer and its immutable three-output schedule.

    The caller owns the returned producer. The helper also serves the bounded
    benchmark so its preparation cost is explicit rather than hidden in a cache.
    """
    owner = WorkBudget(CAP) if budget is None else budget
    if route == 'underthrust':
        return prepare_underthrust(budget=owner), (0., .5, 1.)
    if route == 'regional':
        c = context(nx=regional_n, nz=regional_n)
        inputs = tuple(request(replace(c, time_s=float(i)), eta=1.+i,
                               shear=1.+.25*i, gravity=float(i), state='time-'+str(i))
                       for i in range(3))
        return prepare_regional(c, budget=owner), inputs
    if route != 'w04':
        raise ValueError('unknown history fixture route')
    reference = initialise(workflow_fixture(cells=cells, length_m=float(cells)))
    states = [reference]
    for time_s in (1e6, 2e6):
        states.append(advance_w03_columns(states[-1], time_s=time_s,
                                          top_effective_stress_pa=0.))
    inputs = tuple(W04HistoryInput(state,
        surface(state, pressure=np.linspace(0., 10.*i, cells)),
        supplied(state, profile(state, te=np.full(cells, thickness), far=False)))
        for i, (state, thickness) in enumerate(zip(states, (1., 2., 1.5), strict=True)))
    pressure = 100.*np.sin(2*np.pi*(np.arange(cells)+.5)/cells)
    prepared = PreparedEvolvingW04Support(reference, inputs[0].surface, PERIODIC,
        reference_rigidity=inputs[0].rigidity,
        reference_absolute_load=datum(reference, inputs[0].surface, pressure),
        accuracy=ACCURACY, budget=owner)
    return prepared, inputs


@contextmanager
def make_history_fixture(route, *, budget=None, store=None, source_id=SOURCE, **kwargs):
    prepared, inputs = make_history_case(route, budget=budget, **kwargs)
    with prepared:
        with PreparedTectonicHistory(prepared, inputs, source_id=source_id, store=store) as history:
            yield history


def result_arrays(result):
    """All published arrays, including geometry and absolute W04 equilibria."""
    if hasattr(result, 'array_names'):
        return {name: result.array(name) for name in result.array_names}
    if hasattr(result, 'absolute_values'):
        return {'values': result.values, 'absolute_values': result.absolute_values}
    return {name: getattr(result, name) for name in (
        'volume_m3', 'mass_kg', 'enthalpy_j', 'boundary_work_j',
        'gravitational_change_j', 'displacement_m')}
