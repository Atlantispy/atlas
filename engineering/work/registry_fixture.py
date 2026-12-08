"""Shared synthetic registry recipes for the retained registry tests."""
from work.test_r22_placement import fixture
from work.generator_upgrade_r21 import _native_human as human
from work.generator_upgrade_r22 import provenance as p, registry


def r22_recipe():
    population, sites, geography, policy = fixture()
    port = {'quantity': 'BOUND_COMPONENT_RECEIPT', 'unit': '1', 'support_id': 'test-supports', 'temporal_support': 'test-window'}
    template = human.reference_inputs()
    for event in template['events']:
        for name in ('water_demands','water_demand_order','food_demands','food_demand_order'): event[name] = []
    rates = {'source_status': 'SYNTHETIC TEST', 'evidence_id': 'explicit graph test',
        'unit_basis': 'PER_HUMAN_INDIVIDUAL_PER_SECOND', 'water_m3': '1/100',
        'food_kg': {'synthetic-food': '1/100'}, 'food_weight_per_kg': {'synthetic-food': '1'}}
    def stage(identity, operation, category, inputs, dependencies):
        return {'stage_id': identity, 'category': category, 'producer_id': operation,
            'producer_sha256': registry.registration(operation, port)['sha256'], 'inputs': inputs,
            'dependencies': dependencies, 'outputs': {'result': port}, 'missing_inputs': [],
            'mode': 'GENERATED', 'acceptance': {'status': 'PENDING', 'evidence': 'Numerical wiring only, no domain acceptance'}}
    context = dict(geography['context'], calendar_id='explicit-test-calendar')
    return {'schema': 'diadem.snapshot-graph-recipe.r11', 'context': context,
        'required_categories': ['populations', 'infrastructure_connectivity'], 'evidence': 'two-stage integration fixture',
        'stages': [stage('place', 'population_scenario', 'populations',
            dict(population=population,candidates=sites,geography=geography,policy=policy), {}),
            stage('serve', 'human_service', 'infrastructure_connectivity',
                dict(human_inputs=template, rates=rates, geography_sha256=p.sha(geography)),
                {'placement': {'stage_id': 'place', 'output': 'result', 'port': port}})]}
