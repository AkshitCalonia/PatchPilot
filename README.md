# PatchPilot

PatchPilot is a local tool for investigating bugs in small Python repositories. Give it a repository, a bug report, and an optional failing command. It proposes a diagnosis and reviewable diff, runs baseline and candidate checks, and records the investigation, retries, and verification in a reconnectable timeline. The original repository stays untouched.

## Architecture

FastAPI snapshots the repository and queues a run. A LangGraph worker plans the investigation, runs reproduction, code, and test investigators as parallel branches, then aggregates their findings. The author proposes bounded source edits. The verifier materializes the candidate in a disposable worktree and runs checks in Docker. PostgreSQL holds checkpoints, task attempts, content-addressed artifacts, and ordered events. The React and TypeScript dashboard follows the event stream and displays checks and diffs.

## Verification status

The offline Python unit suite passes and all 20 fixture hashes match. Dashboard TSX syntax was transpiled separately. The pinned pytest suite, PostgreSQL integration tests, full frontend build, Docker verification, provider smoke, and forced-restart demo remain unverified in the preparation environment. See [commands, observed outcomes, and Windows PowerShell instructions](VERIFICATION.md). There are no measured real-model benchmark results. See [benchmark methodology and the required USD cost cap](BENCHMARK.md).

## Start and demonstrate

Use Linux, macOS with Docker Desktop, or WSL2 with Docker integration. Install Python 3.11 or 3.12, Docker with Compose, and Node 22. Registry access is needed to bootstrap the dependencies and retrieve images. On Windows, start from the [PowerShell and WSL2 instructions](VERIFICATION.md#windows-powershell). The following is the target sequence for a supported environment. Run it from the project root.

~~~
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'
docker compose up -d --wait
docker build -f Sandbox.Dockerfile -t patchpilot-sandbox:local .
export PATCHPILOT_SANDBOX_IMAGE=patchpilot-sandbox:local
export PATCHPILOT_FAULTS=1
export PATCHPILOT_DEMO=1
python -m uvicorn patchpilot.api:app --host 127.0.0.1
~~~

In another terminal, activate the environment, export the same variables, and run the demonstration against the idle API. The harness starts and supervises its own worker.

~~~
python -m scripts.experiment --faults after_checkpoint after_artifact visible_only --output benchmark-results/demo.json
~~~

The demonstration targets a one-based pagination bug. It uses scripted agent responses and real PostgreSQL, Docker, and verifier code. The harness checks three scenarios. A worker exits after the plan checkpoint, a worker exits after storing its diff, and an incomplete patch passes the visible test while failing the independent second-page test. In each scenario the harness requires a verified pass at the end. The [resume evidence](RESUME_EVIDENCE.md) distinguishes the implemented demonstration from its execution status.

Start the dashboard in a third terminal.

~~~
cd dashboard
npm install
npm run dev
~~~

Open http://127.0.0.1:5173. The demonstration prints run IDs and the dashboard lists those runs. For standalone submissions, keep a worker running with `python -m patchpilot.worker`. To try the scripted provider, submit repository `page_start`, describe the pagination bug, and select the fixture’s independent tests.

## Repository and model configuration

`PATCHPILOT_REPOS` defaults to `fixtures/repos`. Set it to the parent folder of the repositories you intend to inspect. Snapshots use working files, including accepted untracked files. Limits are 300 UTF-8 text files, 128 KB per file, and 2 MB total. Build additional Python dependencies into the sandbox image when needed. Direct caches and build output to `/tmp`.

The default verifier runs pytest, mypy, and Ruff. Use this repository-local `.patchpilot.json` shape to configure checks and protect additional files.

~~~json
{
  "tests": ["python", "-m", "pytest", "-q", "tests"],
  "types": ["python", "-m", "mypy", "--cache-dir=/tmp/mypy", "src"],
  "lint": ["python", "-m", "ruff", "check", "--no-cache", "src"],
  "protected": ["scripts/quality_gate.py"]
}
~~~

An optional reproduction is a JSON argv array beginning with `python` or `pytest`. Choose a command that exits nonzero when the bug is present. Results before and after the patch appear alongside the configured checks.

Set `PATCHPILOT_MODEL`, `PATCHPILOT_MODEL_KEY`, and `PATCHPILOT_MODEL_URL` for an OpenAI-compatible Chat Completions provider with JSON mode, completion token limits, and usage reporting. A configured model replaces the scripted pagination responder. Use the local hidden prompt in the [provider smoke instructions](VERIFICATION.md#one-real-provider-run) so the key stays in the worker's environment. [Environment variable reference](.env.example)

Agents send bounded source excerpts to the provider, so use a repository you are authorized to send. `PATCHPILOT_DATABASE` overrides the local Compose connection string. `OTEL_EXPORTER_OTLP_ENDPOINT` or `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` enables OpenTelemetry task spans.

## API

| Route | Behavior |
| --- | --- |
| POST /runs | Snapshot and enqueue. Require Idempotency-Key. Reuse of the same key and input returns the same ID. Changed input with a used key returns 409. |
| GET /runs | List recent runs. |
| GET /runs/{id} | Read status, task attempts, checkpoint ID, artifact hashes, and final result. |
| POST /runs/{id}/cancel | Cancel queued or paused work, or interrupt an active run. |
| POST /runs/{id}/resume | Requeue a paused run or acknowledge a run already eligible to resume. |
| GET /runs/{id}/events | Replay and follow SSE. Supports Last-Event-ID and the after query parameter. |
| GET /runs/{id}/artifacts/{name} | Read an immutable artifact. Its ETag contains its SHA-256. |

Mutating routes require `X-PatchPilot-Action: 1`. Interactive API documentation is available at http://127.0.0.1:8000/docs.

~~~bash
curl -sS -X POST http://127.0.0.1:8000/runs \
  -H 'Content-Type: application/json' -H 'X-PatchPilot-Action: 1' \
  -H 'Idempotency-Key: page-start-example' \
  -d '{"repository":"page_start","fixture":"page_start","report":"Page one skips the first two records"}'
~~~

## Verification and recovery

The author returns exact-match edits. A verifier materializes the candidate in a separate worktree and executes it in fresh containers. Tests, check configuration, and protected files are immutable. The verifier records baseline test identifiers, flags new failures, and rejects candidates that stop running baseline pytest cases. Existing failures stay visible and prevent a pass until resolved. Unavailable results can yield inconclusive.

Independent tests live outside the submitted repositories, are hashed in the fixture manifest, and are rehashed before execution. Their files, identifiers, and raw output stay outside the model context and API artifacts. A benchmark pass requires an observed failure of the independent contract before the change and a pass after it. For a general repository, the equivalent evidence comes from a failing repository test or the submitted reproduction. Judge approval is advisory. Failing checks reject a candidate, and the workflow allows two repair iterations after the initial candidate.

PostgreSQL persists the run, application task results, LangGraph checkpoints and pending writes, event sequences, and content-addressed artifacts. The worker resumes the latest checkpoint with the stable thread ID and a null input. Historical replay has separate semantics and is exercised in the integration suite. Advisory locks serialize work for a run. Task results and named artifacts are idempotent. In-flight work can replay, including provider requests whose responses were lost. Unreconciled token reservations stay charged against the run allowance.

The worker enforces task deadlines, a wall-clock limit including downtime, token and repair limits, and worker and container concurrency caps. Transient failures are retried with exponential backoff and jitter. Graceful shutdown leaves interrupted runs eligible for recovery. Events are append-only and sequenced per run, including when a client disconnects and reconnects.

## Isolation scope

PatchPilot is a loopback-only tool for trusted local repositories. Basic Docker is insufficient as a security boundary for a public service accepting hostile code. The worker controls Docker. Agents receive structured context and return structured findings or edits, with no host shell or Docker socket. Checks run as a non-root UID with networking disabled, a read-only root filesystem and source mount, and bounded temporary space, CPU, memory, PIDs, and execution time. The worker keeps provider and database credentials out of the containers. The host operator retains access to the independent tests. Candidate code executes alongside those tests inside the isolated verifier environment.

## Validate

See [benchmark methodology](BENCHMARK.md). Run the test suite against the Compose database and the configured sandbox image.

~~~bash
export PATCHPILOT_TEST_DATABASE=postgresql://patchpilot:patchpilot@127.0.0.1:55432/patchpilot
python -m pytest -q
~~~

The GitHub Actions workflow is configured to build the dashboard and sandbox, run the tests, and exercise all nine scripted failure scenarios. Workflow execution remains unverified. The project pins direct dependencies. Registry access is required to generate and validate [the transitive lockfiles](VERIFICATION.md#resolve-dependencies-and-retain-the-lockfiles) before publication.
