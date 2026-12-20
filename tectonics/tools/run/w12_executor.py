"""W12 graph executor: serial waves over the R11 snapshot contract with an
authenticated store. Every cached record is revalidated before reuse."""
from copy import deepcopy


def _frontiers(nodes, order, completed):
    """Release whole deterministic waves without rescanning unfinished nodes."""
    rank = {ident: index for index, ident in enumerate(order)}
    outstanding, children = {}, {}
    for ident in order:
        # Multiple input ports from one parent still form one readiness edge.
        parents = {dep['stage_id'] for dep in nodes[ident]['dependencies'].values()
                   if dep['stage_id'] not in completed}
        outstanding[ident] = len(parents)
        for parent in parents:
            children.setdefault(parent, []).append(ident)
    ready = [ident for ident in order if outstanding[ident] == 0]
    remaining = len(order)
    while remaining:
        if not ready:
            raise ValueError('no executable graph frontier')
        yield ready
        remaining -= len(ready)
        released = []
        for ident in ready:
            for child in children.get(ident, ()):
                outstanding[child] -= 1
                if outstanding[child] == 0:
                    released.append(child)
        ready = sorted(released, key=rank.__getitem__)


def run(snapshot_module, recipe, registry, *, store=None, on_restore=None, stats=None, shared_verify=None):
    """Execute/reuse a deterministic graph through an authenticated store."""
    s = snapshot_module
    metrics = {} if stats is None else stats
    if type(metrics) is not dict:
        raise ValueError('separate mutable statistics dictionary required')
    metrics.clear()
    metrics.update(executed_stage_ids=[], computed_stage_ids=[], reused_stage_ids=[],
                   restored_prefix_stage_ids=[], completed=False,
                   uncached_semantic_replay=False)
    recipe = deepcopy(recipe)
    nodes, order, recipe_sha = s.parse_sha(recipe, registry, shared_verify=shared_verify)
    until = len(order)
    rows = {}
    if store is not None and (not callable(getattr(store, 'get', None))
                              or not callable(getattr(store, 'put', None))):
        raise ValueError('authenticated get/put store required')
    if on_restore is not None and not callable(on_restore):
        raise ValueError('callable execution hook required')

    def prepare(ident):
        stage = nodes[ident]
        missing = list(stage['missing_inputs'])
        dependencies, bindings = [], {}
        for name, dep in sorted(stage['dependencies'].items()):
            source = rows[dep['stage_id']]
            bindings[name] = source['product_sha256']
            if source['product']['status'] == 'UNKNOWN':
                missing.append('dependency '+dep['stage_id']+': '+', '.join(source['product']['unresolved']))
            elif not missing:
                dependencies.append((name, dep['stage_id'], dep['output']))
        invocation = s.sha({'context': recipe['context'], 'stage': stage,
                            'dependency_products': bindings})
        unknown = None
        if missing:
            unknown = s.emission(recipe['context'], stage['outputs'],
                {k: None for k in stage['outputs']},
                evidence='Required input closure failed; no affected producer execution',
                source_status='UNKNOWN', status='UNKNOWN', unresolved=missing)
        return {'stage': stage, 'dependencies': () if missing else tuple(dependencies),
                'invocation': invocation,
                'unknown': unknown}

    def _registered(ident):
        registered = registry[nodes[ident]['producer_id']]
        if registered['sha256'] != nodes[ident]['producer_sha256']:
            raise ValueError('actual registered execution differs for stage '+ident
                +': expected '+nodes[ident]['producer_sha256']
                +'; actual '+str(registered['sha256']))
        return registered

    def verify(ident):
        _registered(ident)['verify']()

    def check_mode(stage, result):
        if ((stage['mode'] == 'SUPPLIED_CONSTRAINT'
             and result['status'] not in ('SUPPLIED_CONSTRAINT', 'UNKNOWN'))
            or (stage['mode'] == 'GENERATED'
                and result['status'] == 'SUPPLIED_CONSTRAINT')):
            raise ValueError('a supplied constraint cannot be counted as regeneration')

    def validate_row(row, prepared):
        s.exact(row, ('invocation_sha256', 'product_sha256',
                      'producer_executed', 'product'), 'cached stage row')
        if row['invocation_sha256'] != prepared['invocation']:
            raise ValueError('cached invocation differs')
        if type(row['producer_executed']) is not bool:
            raise ValueError('exact cached execution flag required')
        expected_execution = prepared['unknown'] is None
        if row['producer_executed'] != expected_execution:
            raise ValueError('cached producer execution semantics differ')
        result, stage = row['product'], prepared['stage']
        product_sha = s.product_sha(result, recipe['context'], stage['outputs'])
        if s.digest(row['product_sha256']) != product_sha:
            raise ValueError('cached product hash differs')
        if not expected_execution:
            if result != prepared['unknown']:
                raise ValueError('cached UNKNOWN input closure differs')
        else:
            check_mode(stage, result)
        return deepcopy(row)

    def validate_record(record, prepared):
        s.exact(record, ('row', 'artifacts', 'diagnostics'), 'cache record')
        artifacts, diagnostics = record['artifacts'], record['diagnostics']
        if type(artifacts) is not dict or type(diagnostics) is not dict:
            raise ValueError('artifact and diagnostic mappings required')
        if not artifacts and not diagnostics:
            return {'row': validate_row(record['row'], prepared), 'artifacts': {}, 'diagnostics': {}}
        # Units remain individually bounded/validated by the artifact adapter.
        # Do not impose the graph's aggregate 8 MiB limit on their collection.
        extra = {'artifacts': artifacts, 'diagnostics': diagnostics}
        s.plain(extra)
        extra = deepcopy(extra)
        return {'row': validate_row(record['row'], prepared), **extra}

    def restore(ident, record):
        if on_restore is not None:
            on_restore(ident, deepcopy(record))
        elif record['artifacts'] or record['diagnostics']:
            raise ValueError('artifact-bearing reuse requires an explicit restore hook')
        verify(ident)

    def accept_cached(ident, prepared):
        verify(ident)
        record = store.get(prepared['invocation']) if store is not None else None
        if record is None:
            return False
        record = validate_record(record, prepared)
        restore(ident, record)
        rows[ident] = record['row']
        metrics['reused_stage_ids'].append(ident)
        return True

    for ready in _frontiers(nodes, order, rows):
        # This is the original topological layer order. Never execute
        # descendants of unfinished producers.
        prepared_by_id = {ident: prepare(ident) for ident in ready}
        missing_cache = []
        for ident in ready:
            if not accept_cached(ident, prepared_by_id[ident]):
                missing_cache.append(ident)
        for ident in missing_cache:
            prepared = prepared_by_id[ident]
            verify(ident)
            stage = prepared['stage']
            stored = prepared['unknown']
            if stored is None:
                # Ports may name the same output but must be independently writable.
                stored = registry[stage['producer_id']]['run'](
                    deepcopy(recipe['context']), deepcopy(stage['inputs']),
                    {name: deepcopy(rows[parent]['product']['values'][output])
                     for name, parent, output in prepared['dependencies']})
                product_sha = s.product_sha(stored, recipe['context'], stage['outputs'])
                check_mode(stage, stored)
                stored = deepcopy(stored)
            else:
                product_sha = s.sha(stored)
            row = {'invocation_sha256': prepared['invocation'],
                   'product_sha256': product_sha,
                   'producer_executed': prepared['unknown'] is None,
                   'product': stored}
            record = {'row': row, 'artifacts': {}, 'diagnostics': {}}
            verify(ident)
            if store is not None:
                store.put(prepared['invocation'], deepcopy(record))
            verify(ident)
            rows[ident] = row
            metrics['computed_stage_ids'].append(ident)
            if row['producer_executed']:
                metrics['executed_stage_ids'].append(ident)
    # Cache hits and misses can be interleaved within a frontier. Preserve the
    # original row insertion order as well as its canonical JSON meaning.
    state = {'completed_stages': until, 'rows': {ident: rows[ident] for ident in order[:until]}}
    closure = {}
    for category in s.CATEGORIES:
        required_stages = [k for k in order if nodes[k]['category'] == category]
        complete = bool(required_stages) and all(
            k in state['rows'] and state['rows'][k]['product']['status'] != 'UNKNOWN'
            for k in required_stages)
        accepted = complete and all(nodes[k]['acceptance']['status'] == 'DOMAIN_ACCEPTED'
                                    for k in required_stages)
        closure[category] = {'stage_ids': required_stages,
            'required': category in recipe['required_categories'],
            'execution_complete': complete, 'domain_acceptance_declared': accepted,
            'generated_stage_ids': [k for k in required_stages if nodes[k]['mode'] == 'GENERATED'],
            'supplied_constraint_stage_ids': [k for k in required_stages if nodes[k]['mode'] == 'SUPPLIED_CONSTRAINT']}
    target_complete = all(closure[k]['execution_complete'] for k in recipe['required_categories'])
    result = {'schema': 'diadem.snapshot-graph-result.r11', 'recipe_sha256': recipe_sha,
        'state': state, 'category_closure': closure,
        'status': 'STOPPED' if until < len(order) else 'EXECUTED' if target_complete else 'INCOMPLETE',
        'whole_generator_implemented_claim': False, 'production_authorised': False,
        'canon_changed': False, 'acceptance_declarations_are_not_verified_authority': True}
    last_verify = None
    for ident in order:
        last_verify = s.verify_adjacent(_registered(ident)['verify'], last_verify, shared_verify)
    metrics['completed'] = True
    return result
