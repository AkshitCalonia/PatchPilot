# PatchPilot resume evidence

## Resume wording supported today

- Built a Python repair workflow with FastAPI, LangGraph, and PostgreSQL. Structured reproduction, code, and test investigators feed a patch author and Docker-based verifier. [Graph implementation](patchpilot/pipeline.py)
- Implemented durable run and task records, idempotent submissions and artifacts, checkpoint-based worker restart, and a reconnectable execution timeline. [Worker](patchpilot/worker.py) · [Persistence](patchpilot/store.py) · [API](patchpilot/api.py)
- Built a React and TypeScript dashboard for reviewing task attempts, baseline and candidate outcomes, and the proposed diff. Added 20 original Python bug fixtures with separately hashed tests and a cost-capped benchmark harness. [Dashboard](dashboard/src/main.tsx) · [Fixture manifest](fixtures/manifest.json) · [Benchmark design](BENCHMARK.md)

## Verification behind the claims

| Area | Evidence |
| --- | --- |
| Repository boundaries, exact-match edits, check protection, and deterministic verdict precedence | Offline Python unit tests passed. These tests exercise PatchPilot's implementation directly. |
| Fixture set | The offline suite checked the SHA-256 of all 20 independent suites and parsed their tests. Execution of those suites inside Docker is pending. |
| Benchmark spending guard | Offline unit tests cover missing and invalid caps, the aggregate token-cost bound, and rejection of a plan above its cap. Inputs are synthetic. |
| Dashboard | TSX was transpiled for syntax. Complete TypeScript type checking and the Vite production bundle are pending. |
| Checkpoint recovery, test isolation, and scripted demo | Implementation and runnable integration checks are present. Execution against PostgreSQL and Docker is pending. |
| Provider-backed repair and model comparison | Pending. There is no measured verified-repair rate, regression rate, latency comparison, model cost, or recovery rate. |

## Demo walkthrough

After running the scripted recovery suite on a supported machine, open the printed run IDs in the dashboard. Show the parallel investigator attempts, the injected worker exit and resumed checkpoint, the baseline and final verification results, and the downloadable diff. The `visible_only` scenario is designed to show that a passing visible check cannot override a failing independent suite. Capture the observed run IDs and statuses before citing recovery or independent verification as demonstrated behavior. Keep the single real-provider smoke result separate from the scripted recovery report and the multi-trial comparison. [Verification and demo commands](VERIFICATION.md)
