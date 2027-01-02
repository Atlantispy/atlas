"""Serial W12 graph executor over the R11 snapshot contract."""
from copy import deepcopy


def run(snapshot_module, recipe, registry, *, stats=None):
    """Execute the stages in deterministic dependency order."""
    s = snapshot_module
    metrics = {} if stats is None else stats
    metrics.clear()
    metrics.update(executed_stage_ids=[], computed_stage_ids=[], reused_stage_ids=[],
                   restored_prefix_stage_ids=[], completed=False,
                   uncached_semantic_replay=False)
    recipe = deepcopy(recipe)
    nodes, order, recipe_sha = s.parse_sha(recipe)
    rows = {}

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

    for ident in order:
        prepared = prepare(ident)
        stage = prepared['stage']
        stored = prepared['unknown']
        if stored is None:
            # Ports may name the same output but must be independently writable.
            stored = registry[stage['producer_id']]['run'](
                deepcopy(recipe['context']), deepcopy(stage['inputs']),
                {name: deepcopy(rows[parent]['product']['values'][output])
                 for name, parent, output in prepared['dependencies']})
        row = {'invocation_sha256': prepared['invocation'],
               'product_sha256': s.sha(stored),
               'producer_executed': prepared['unknown'] is None,
               'product': stored}
        rows[ident] = row
        metrics['computed_stage_ids'].append(ident)
        if row['producer_executed']:
            metrics['executed_stage_ids'].append(ident)
    state = {'completed_stages': len(order), 'rows': rows}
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
        'status': 'EXECUTED' if target_complete else 'INCOMPLETE',
        'whole_generator_implemented_claim': False, 'production_authorised': False,
        'canon_changed': False, 'acceptance_declarations_are_not_verified_authority': True}
    metrics['completed'] = True
    return result
