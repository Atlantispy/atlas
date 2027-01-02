"""Typed snapshot graph contract (R11) used by the W12 graph kernel."""
from copy import deepcopy
import hashlib
import json

CATEGORIES = ('plate_tectonics', 'geology', 'topography_topology', 'hydrology',
    'political_borders', 'settlements', 'populations', 'biomes', 'climate',
    'precipitation', 'plant_animal_ranges', 'soils_ground_conditions',
    'erosion_sediment_transport', 'seas_coastal_processes', 'resources_land_suitability',
    'land_use_agriculture', 'infrastructure_connectivity', 'natural_hazards')
FRAME_FIELDS = ('world_id', 'snapshot_id', 'calendar_id', 'spatial_frame_id',
    'vertical_reference', 'scenario_id')


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def sha(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def emission(ctx, ports, values, *, evidence, source_status='SYNTHETIC TEST', status='MODELLED', unresolved=()):
    return {'context': deepcopy(ctx), 'ports': deepcopy(ports), 'values': deepcopy(values),
        'status': status, 'source_status': source_status, 'evidence': evidence,
        'unresolved': list(unresolved)}


def parse_sha(recipe):
    nodes = {stage['stage_id']: stage for stage in recipe['stages']}
    order, remaining = [], set(nodes)
    while remaining:
        ready = sorted(k for k in remaining if all(d['stage_id'] in order for d in nodes[k]['dependencies'].values()))
        if not ready:
            raise ValueError('cyclic snapshot graph; fixed-point solver must be an explicit producer')
        order.extend(ready)
        remaining.difference_update(ready)
    return nodes, order, sha(recipe)
