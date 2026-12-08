"""One-time, bounded conversion of authenticated original heat checkpoints."""
import json

import numpy as np


def migrate_heat_history(original_store, store, admission, *, source_producer, budget, check):
    from atlas_tectonics._private.integration import historical_admission as H
    from atlas_tectonics._private.integration import workflow_transfer as W
    from atlas_tectonics._private.integration import native_transfer as N
    from atlas_tectonics._private.codecs.heat_ledger_tables import CompactHeatSnapshot
    from atlas_tectonics._private.integration.heat import snapshot_store as S

    capsule_owner = W._decode_allocation(budget, admission._record)
    capsule = admission.record()
    binding = dict(schema='atlas.restart-compact-heat-history.v1',
        head_key=capsule['source']['head_key'], source_producer=source_producer)
    key = W.digest(binding)
    expected = {invocation: manifest['metadata'] for invocation, manifest in capsule['snapshot_manifests'].items()
        if manifest.get('metadata', {}).get('schema') == S.LEGACY_SCHEMA}
    source_manifest_sha256 = W.digest({invocation: capsule['snapshot_manifests'][invocation]
                                      for invocation in expected})
    saved = store.metadata(key)
    if saved is not None:
        return saved
    H._require(not store.readonly and store.interval == 0, 'missing compact heat migration evidence')
    receipts = {}
    for invocation, meta in expected.items():
        check()
        legacy = dict(invocation=invocation, metadata=meta)
        H._require(not S._receipt(legacy, meta['result_id'], meta['bindings']), 'legacy heat receipt required')
        size = meta['metadata_bytes']
        arrays = H.read_selected_arrays(original_store, invocation,
            ['metadata_utf8', *(row['array'] for row in meta['fields'])],
            admission=admission, budget=budget, check=check)
        raw_owner = N._Allocation(budget, 65536+4*size, category='migration-heat-raw')
        values = arrays['metadata_utf8']
        raw = values.tobytes()
        slots = 1+sum(raw.count(token) for token in (b'{', b'[', b':', b','))
        decoded_owner = N._Allocation(budget, 65536+4*size+128*slots, category='migration-heat-decoded')
        decoded = json.loads(raw)
        fields = {row['name']: arrays[row['array']] for row in meta['fields']}
        snapshot = CompactHeatSnapshot.from_components(decoded, fields, scope=store.scope,
            check=check, expected_result_id=meta['result_id'])
        receipts[invocation] = S.register_legacy_lookup(store, original_store, legacy, snapshot,
            bindings=meta['bindings'], budget=budget, cancel=check)
        snapshot.close()
        del snapshot, fields, decoded, decoded_owner, raw, raw_owner, values, arrays
    row = dict(binding=binding, receipts=receipts, source_manifest_sha256=source_manifest_sha256)
    store.put(key, {'empty': np.empty(0, dtype=np.uint8)}, row, budget=budget)
    del capsule, capsule_owner
    return row
