"""Bounded source-labelled subduction comparison; never R4.4 or historical replay.

With fewer than three distinct spacings, exit 0 makes no convergence claim.
"""
import argparse
import hashlib
import json
from pathlib import Path
import platform
import time

import numpy as np
from atlas_tectonics.subduction.subduction import PreparedSubduction


def _sources(pkg):
    files = sorted(pkg.glob('*.py')) + sorted((pkg / 'subduction').glob('*.py'))
    return {p.relative_to(pkg).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--adapter',choices=['r2','r3'],default='r3',
        help='r3 independently derives natural outflow; r2 preserves the historical unresolved binding')
    parser.add_argument('--cases',nargs='+',choices=['1a','1b','1c','2a','2b'],default=['1a','1b','1c','2a','2b'])
    parser.add_argument('--spacing',nargs='+',type=float,default=[6.,3.,1.5])
    parser.add_argument('--mesh-grading',choices=['interface-r3','corner-r4','corner-r5'],default='interface-r3')
    parser.add_argument('--coupling-trace',choices=['nodal-p2-v1','mesh-linear-first-edge-v1'],default='nodal-p2-v1')
    parser.add_argument('--transport-lifetime',choices=['retained','phase-local'],default='retained',
        help='phase-local rebuilds projection operators to free memory during mechanics/heat')
    parser.add_argument('--refinement-json',type=Path,
        help='Explicit source-bound interior points_by_spacing_km; never changes frozen comparison levels')
    parser.add_argument('--report',type=Path,required=True)
    args=parser.parse_args()
    args.cases = list(dict.fromkeys(args.cases))
    args.spacing = list(dict.fromkeys(args.spacing))
    root=Path(__file__).resolve().parents[2]
    fixture_path=root/f'cases/w08_subduction_{args.adapter}.json'
    fixture_bytes = fixture_path.read_bytes()
    fixture = json.loads(fixture_bytes)
    digest = hashlib.sha256(fixture_bytes).hexdigest()
    kwargs=dict(source_id=fixture['adapter_id']+':'+digest,
        outflow_operator=fixture['thermal_outflow_operator'],mesh_grading=args.mesh_grading,
        coupling_trace=args.coupling_trace,transport_lifetime=args.transport_lifetime)
    refinement_input = None; refinement_digest = None
    if args.refinement_json is not None:
        with args.refinement_json.open('rb') as stream:
            encoded=stream.read(1024**2+1)
        if len(encoded) > 1024**2:
            raise ValueError('refinement input exceeds bounded 1MiB envelope')
        refinement_digest=hashlib.sha256(encoded).hexdigest()
        kwargs['source_id']+=':refine:'+refinement_digest
        refinement_input=json.loads(encoded)
        if set(refinement_input['points_by_spacing_km']) != {str(h) for h in args.spacing}:
            raise ValueError('refinement input must cover exactly the requested spacings')
    start=time.perf_counter(); rows=[]
    sources = _sources(root / 'src/atlas_tectonics')
    driver_digest = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    def write_report(*, finished=False, refinement=None):
        # Retain completed comparisons even if a later bounded solve is cancelled.
        # RUNNING is not a completed campaign or a passed acceptance assessment.
        result=dict(schema='atlas.w08-subduction-comparison.v1',source_status='WORKING NON-CANON',
            run_status='FINISHED' if finished else 'RUNNING',
            original2008_acceptance=('NOT_CLAIMED_HISTORICAL_IMPLEMENTATION' if args.adapter=='r3'
                else 'BLOCKED_SOURCE_ADAPTER'),
            operator_binding=fixture['original_2008_operator_binding'],
            published_problem_comparison_permitted=fixture.get('published_problem_comparison_permitted',False),
            fixture_sha256=digest,
            driver_sha256=driver_digest,
            sources=sources,requested_cases=args.cases,requested_spacing_km=args.spacing,
            requested_mesh_grading=args.mesh_grading,
            requested_coupling_trace=args.coupling_trace,
            refinement_input_sha256=refinement_digest,
            environment=dict(python=platform.python_version(),system=platform.system(),numpy=np.__version__),
            rows=rows,refinement=refinement or {},elapsed_s=time.perf_counter()-start)
        args.report.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n',encoding='utf-8')
        return result
    write_report()
    for h in args.spacing:
        extra={} if refinement_input is None else dict(refinement_points_km=refinement_input['points_by_spacing_km'][str(h)])
        with PreparedSubduction(h,**kwargs,**extra) as plan:
            for case in args.cases:
                t=time.perf_counter()
                try:
                    result=plan.solve(case)
                    error=np.asarray(result.diagnostics_c)-fixture['reference_rows'][case]
                    row=dict(case=case,spacing_km=h,status='COMPUTED',identity=result.identity,
                        execution_id=plan.execution_id,triangles=len(plan.mesh.cells),
                        thermal_nodes=len(plan.mesh.points),wedge_triangles=len(plan.wedge.cells),
                        diagnostics_C=result.diagnostics_c,error_C=error.tolist(),
                        comparison_error_gate=bool(np.max(np.abs(error))<=fixture['diagnostic_comparison_error_max_C']),
                        nonlinear_iterations=result.iterations,statistics=result.statistics)
                    del result  # the row contains diagnostics, not the full field
                except ValueError as exc:
                    row=dict(case=case,spacing_km=h,status='REFUSED',reason=str(exc))
                row['elapsed_s']=time.perf_counter()-t
                rows.append(row); write_report()
                print(json.dumps(dict(case=case,h=h,status=row['status'],elapsed_s=row['elapsed_s'],
                    diagnostics_C=row.get('diagnostics_C'),error_C=row.get('error_C'),reason=row.get('reason'))),flush=True)
    refinement={}
    for case in args.cases:
        candidates=sorted((r for r in rows if r['case']==case and r['status']=='COMPUTED'),
            key=lambda r:r['spacing_km'],reverse=True)
        if len(candidates)>=3:
            a,b=candidates[-2:]
            change=(np.asarray(b['diagnostics_C'])-a['diagnostics_C']).tolist()
            refinement[case]=dict(finest_change_C=change,comparison_change_gate=max(map(abs,change))<=fixture['finest_comparison_change_max_C'])
    result=write_report(finished=True,refinement=refinement)
    print(json.dumps(dict(report=str(args.report),elapsed_s=result['elapsed_s'])),flush=True)
    finest_spacing = min(args.spacing)
    passed = (
        all(r['status'] == 'COMPUTED' for r in rows)
        and all(r['comparison_error_gate'] for r in rows if r['spacing_km'] == finest_spacing)
        and all(entry['comparison_change_gate'] for entry in refinement.values())
    )
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
