"""Heat's process-meter policy: the schema of its reports and the categories that are heat's own.

The meter itself is ``atlas_shared.execution.process_meter``; every heat scope passes ``HEAT``.
"""
from atlas_shared.execution.process_meter import Policy

HEAT = Policy(
    schema='atlas.private.heat-process-meter.r1',
    category='heat-process-metered',
    prefix='heat-',                  # the producer's own workspaces
    kept=frozenset(('heat-completed-forward-result', 'heat-issued-seal-bundle')),   # outlive the call
    carried='heat-process-metered-carried',
    worker_peak_key=('heat', 'worker', 'peak'))
