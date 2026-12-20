"""Explicit reviewed, source-bound compatibility for a state-only transfer.

A policy is an owner-reviewed build artifact, pinned by its enclosing launcher;
it is not generated from a passing status or from matching parameter names.
This module checks the historical source tree against the policy, the stored evidence files, the historical
producer and the closed scientific plan graph before issuing a capability; the running code is not hashed (1809).
Historical acceptance remains historical. Numerical proof caches NEVER cross
the runtime boundary through this policy. This is a provenance check, not a
sandbox against arbitrary Python code in the same process.
"""
from hashlib import sha256
import json
from pathlib import Path

from atlas_shared.errors import AtlasError
from atlas_shared.execution.save_points import SavePointRefused, plain_path
from atlas_tectonics._private.integration import native_transfer as N
from atlas_tectonics._private.integration.workflow_transfer import RuntimeCompatibilityAdmission
from atlas_tectonics.integration.resources import canonical_json as canonical


SCHEMA = 'atlas.reviewed-runtime-state-transfer.v1'
CONSTRAINTS = {
    'transfer': 'unchanged accepted physical state only',
    'history': 'retain original producer and complete historical acceptance',
    'funding': 'no reset and no additional debit',
    'physics': 'identical closed scientific plan graph',
    'numeric_acceptance': 'existing approved accuracy limits unchanged',
    'cached_proofs': 'not reusable across runtime identities',
    'new_intervals': 'actual current runtime validation required',
}


class RuntimeCompatibilityRefused(ValueError, AtlasError):
    pass


def _require(condition, message):
    if not condition:
        raise RuntimeCompatibilityRefused(message)


def file_hash(path):
    value = sha256()
    with Path(path).open('rb') as stream:
        while block := stream.read(65536):
            value.update(block)
    return value.hexdigest()


def check_policy(policy, *, historical_source_root):
    """Single-pass check of policy['reviewed_changes'] against external historical source bytes."""
    changes = policy['reviewed_changes']
    _require(type(changes) is dict, 'closed reviewed-change records required')
    root_path = historical_source_root
    for name, row in changes.items():
        _require(type(name) is str and name and '\\' not in name and ':' not in name,
                 'invalid reviewed change path')
        rel = Path(name)
        _require(not rel.is_absolute() and '..' not in rel.parts,
                 'reviewed change path escapes historical source root')
        _require(type(row) is dict and 'before' in row, 'reviewed change before hash required')
        expected = row['before']
        target = root_path / rel
        if expected is None:
            try:
                target.lstat()
            except FileNotFoundError:
                continue
            raise RuntimeCompatibilityRefused('reviewed addition already exists in historical source root')
        try:
            plain_path(target, directory=False)
        except SavePointRefused as error:
            raise RuntimeCompatibilityRefused(str(error)) from error
        resolved = target.resolve(strict=True)
        _require(resolved.is_relative_to(root_path), 'reviewed change path escapes historical source root')
        _require(expected == file_hash(resolved), 'reviewed delta does not match historical source bytes')


def admit(*, policy_path, policy_sha256, evidence_root, historical_source_root,
          historical_admission, native_transfer, execution, budget):
    """Issue only for the pinned reviewed policy and transfer execution identities.

    The enclosing frozen launcher must pin policy_sha256 and this module. Passing
    a newly authored policy is NOT authorisation to call this from production.
    run_prepared_restart._compatibility only lstat()s and resolve()s policy_path and
    roots (no directory-kind check and no workspace containment on policy_path).
    No world store is read and no numerical/equation check is waived here.
    """
    policy_path = Path(policy_path)
    size = policy_path.stat().st_size
    scratch = N._Allocation(budget, 65536+16*(size+len(native_transfer._record)+
                            len(historical_admission._record)), category='runtime-compatibility-scratch')
    raw = policy_path.read_bytes()
    _require(sha256(raw).hexdigest() == policy_sha256, 'compatibility policy SHA-256 mismatch')
    policy = json.loads(raw, parse_constant=lambda _: (_ for _ in ()).throw(
        RuntimeCompatibilityRefused('nonfinite compatibility policy JSON')))
    transfer = native_transfer.record()
    comparison = N.compare_scientific_contract(transfer['input']['historical_plan_graph'],
                                              transfer['input']['current_plan_graph'])
    historical_execution = transfer['input']['historical_plan_graph']['native']['definition']['execution']
    current_execution = transfer['input']['current_plan_graph']['native']['definition']['execution']
    _require(policy['historical']['execution_identity'] == historical_execution
             and policy['current']['execution_identity'] == current_execution,
             'compatibility policy execution identities differ from transfer')
    check_policy(policy, historical_source_root=historical_source_root)
    row = dict(schema='atlas.restart-runtime-compatibility.v1',
        historical_execution_identity=historical_execution, current_execution_identity=current_execution,
        scientific_contract_id=comparison['scientific_contract_id'],
        historical_source_manifest_sha256=policy['historical']['source_manifest_sha256'],
        current_source_manifest_sha256=policy['current']['source_manifest_sha256'],
        validation_evidence=dict(policy_sha256=policy_sha256, artifacts=policy['evidence']),
        scope=CONSTRAINTS, historical_acceptance_reissued=False)
    encoded = canonical(row)
    allocation = N._Allocation(budget, len(encoded)+4096, category='runtime-compatibility-retained')
    result = object.__new__(RuntimeCompatibilityAdmission)
    object.__setattr__(result, '_record', N._RecordBytes(encoded, allocation))
    del scratch
    return result
