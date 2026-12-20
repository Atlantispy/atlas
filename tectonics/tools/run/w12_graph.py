"""Public W12 producer wiring through the retained typed Atlas graph.

Only the W12 graph kernel (snapshot contract, executor, authenticated store)
is loaded. The physical preparation and its native data remain owned by the
supplied plan; the second operation inspects fields without changing physics.
"""
from copy import deepcopy
import hashlib
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[3]
_ADAPTER_PATH = Path(__file__).resolve()

PRODUCER = 'atlas_tectonics_column_assembly_v1'
INSPECTOR = 'atlas_tectonics_field_inspection_v1'


_KERNEL = tuple(Path(__file__).resolve().with_name(name)
                for name in ('w12_snapshot.py', 'w12_executor.py', 'w12_store.py'))


def _components():
    """Load the W12 graph kernel, never the scientific registry stack."""
    from tectonics.tools.run import w12_executor, w12_snapshot, w12_store
    return w12_snapshot, w12_executor, w12_store.Store


def _source_records():
    """Bind the current kernel and adapter bytes into the binding identity."""
    records = {path.relative_to(ROOT).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
               for path in _KERNEL}
    records[_ADAPTER_PATH.relative_to(ROOT).as_posix()] = hashlib.sha256(_ADAPTER_PATH.read_bytes()).hexdigest()
    return records


class _Binding:
    def __init__(self, plan, snapshot):
        for name in ('run', 'verify', 'verify_product', 'read_fields', 'statistics'):
            if not callable(getattr(plan, name, None)):
                raise ValueError('supported assembly plan method required: '+name)
        plan.verify()
        self.plan, self.snapshot = plan, snapshot
        self.plan_id = snapshot.digest(plan.plan_id)
        self.context = deepcopy(snapshot.context(plan.context))
        self.sources = _source_records()
        self.record = dict(schema='atlas.w12-public-graph-binding.v1',
            plan_id=self.plan_id, context=self.context, sources=self.sources,
            runtime=dict(python=sys.version, implementation=sys.implementation.name,
                         cache_tag=sys.implementation.cache_tag, platform=sys.platform,
                         byteorder=sys.byteorder))
        self.identity = snapshot.sha(self.record)

    def verify(self):
        self.plan.verify()
        if self.plan.plan_id != self.plan_id or self.plan.context != self.context:
            raise ValueError('assembly plan identity/context changed during graph invocation')


def _field_inventory(plan, product, snapshot):
    """Consume the actual immutable arrays, without constructing terrain."""
    fields = plan.read_fields(product)
    inventory = {}
    for name, array in sorted(fields.items()):
        snapshot.text(name)
        view = memoryview(array)
        dtype = getattr(array, 'dtype', None)
        if (not view.readonly or not view.c_contiguous or dtype is None
                or getattr(dtype, 'hasobject', True)):
            raise ValueError('immutable contiguous non-object tectonics array required')
        inventory[name] = dict(dtype=dtype.str, shape=list(view.shape),
            nbytes=view.nbytes, sha256=hashlib.sha256(view.cast('B')).hexdigest())
    return inventory


def run_graph(plan, *, graph_cache_root=None):
    """Run the identified current producer and an explicit read-only consumer.

    A cache root opts into the retained local JSON cache. Native arrays
    remain in the plan's own store: every restored producer or consumer product
    revalidates those bytes before the graph releases its dependency. No retained
    R31 registry, old scientific binding or native R5 restart is loaded.
    """
    snapshot, executor, Store = _components()
    binding = _Binding(plan, snapshot)
    support = 'assembly-plan:'+binding.plan_id
    temporal = 'declared-final-output:'+binding.plan_id
    product_port = dict(quantity='ATLAS_TECTONIC_PRODUCT_V1', unit='1',
                        support_id=support, temporal_support=temporal)
    inspection_port = dict(quantity='ATLAS_TECTONIC_FIELD_INSPECTION_V1', unit='1',
                           support_id=support, temporal_support=temporal)
    producer_inputs = dict(plan_id=binding.plan_id, output='final')

    def produce(context, inputs, incoming):
        if context != binding.context or inputs != producer_inputs or incoming:
            raise ValueError('exact assembly plan inputs and context required')
        value = plan.run(output_index=None)
        return snapshot.emission(context, {'tectonics': product_port}, {'tectonics': value},
            evidence='Current supported assembly; physical owners and limitations remain in its product',
            source_status='WORKING NON-CANON', status='MODELLED')

    def inspect(context, inputs, incoming):
        if context != binding.context or inputs or set(incoming) != {'tectonics'}:
            raise ValueError('exact typed tectonics dependency required')
        value = incoming['tectonics']
        inventory = _field_inventory(plan, value, snapshot)
        inspection = dict(schema='atlas.w12-field-inspection.v1', source_product=value,
            source_product_sha256=snapshot.sha(value), fields=inventory,
            scope='Read-only field inspection; no downstream physics')
        return snapshot.emission(context, {'inspection': inspection_port}, {'inspection': inspection},
            evidence='Reads immutable identified tectonics fields through the declared graph dependency',
            source_status='WORKING NON-CANON', status='MODELLED')

    registry = {}
    verify = binding.verify
    for name, operation, port in ((PRODUCER, produce, product_port),
                                  (INSPECTOR, inspect, inspection_port)):
        registry[name] = dict(sha256=snapshot.sha(dict(binding=binding.identity,
            operation=name, port=port)), run=operation, verify=verify)

    def stage(ident, operation, inputs, dependencies, outputs):
        return dict(stage_id=ident, category='plate_tectonics', producer_id=operation,
            producer_sha256=registry[operation]['sha256'], inputs=inputs,
            dependencies=dependencies, outputs=outputs, missing_inputs=[], mode='GENERATED',
            acceptance=dict(status='PENDING',
                evidence='Technical assembly and field consumption; no domain acceptance declared'))

    recipe = dict(schema='diadem.snapshot-graph-recipe.r11', context=binding.context,
        stages=[stage('tectonics', PRODUCER, producer_inputs, {}, {'tectonics': product_port}),
                stage('inspect', INSPECTOR, {},
                    {'tectonics': dict(stage_id='tectonics', output='tectonics', port=product_port)},
                    {'inspection': inspection_port})], required_categories=['plate_tectonics'],
        evidence='Public W12 current producer and explicit read-only downstream dependency')

    def restore(ident, record):
        values = record['row']['product']['values']
        if ident == 'tectonics':
            plan.verify_product(values['tectonics'])
        elif ident == 'inspect':
            plan.verify_product(values['inspection']['source_product'])
        else:
            raise ValueError('unregistered W12 graph stage')

    cache = None if graph_cache_root is None else Store(
        Path(graph_cache_root), binding.identity, max_bytes=32 << 20)
    statistics = {}
    graph = executor.run(snapshot, recipe, registry, store=cache,
                         on_restore=restore, stats=statistics, shared_verify=verify)
    rows = graph['state']['rows']
    return dict(schema='atlas.w12-public-graph-result.v1', source_status='WORKING NON-CANON',
        graph=graph, product=deepcopy(rows['tectonics']['product']['values']['tectonics']),
        inspection=deepcopy(rows['inspect']['product']['values']['inspection']),
        execution=statistics, binding=dict(identity=binding.identity, **deepcopy(binding.record)),
        plan_statistics=deepcopy(plan.statistics()), physical_acceptance=False,
        production_authorised=False, historical_checkpoint_compatibility=False)
