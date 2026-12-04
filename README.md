<p align="center">
  <img src="docs/assets/hero.png" alt="PatchPilot. A proposed fix is only the beginning. Investigate in parallel, verify independently, review the diff." width="1200" />
</p>

<p align="center">
  <a href="https://github.com/AkshitCalonia/PatchPilot/actions/workflows/ci.yml"><img src="https://github.com/AkshitCalonia/PatchPilot/actions/workflows/ci.yml/badge.svg" alt="Live GitHub Actions workflow status" /></a>
  <img src="https://img.shields.io/badge/Python-3.11%2B-5ee7ee?style=flat-square&amp;labelColor=172239" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/Orchestration-LangGraph-b3a0ff?style=flat-square&amp;labelColor=172239" alt="Orchestration: LangGraph" />
  <img src="https://img.shields.io/badge/Persistence-PostgreSQL-69e4b5?style=flat-square&amp;labelColor=172239" alt="Persistence: PostgreSQL" />
  <img src="https://img.shields.io/badge/Stage-Experimental-f5cb83?style=flat-square&amp;labelColor=172239" alt="Stage: experimental" />
</p>

<p align="center">
  <strong>From a bug report to a reviewable patch, with the evidence attached.</strong><br />
  A local multi-agent investigation tool for small Python repositories.
</p>

<p align="center">
  <a href="#inside-a-run">Inside a run</a> ·
  <a href="#try-it-locally">Try it locally</a> ·
  <a href="#built-to-be-interrupted">Failure recovery</a> ·
  <a href="#measure-the-system-not-the-pitch">Benchmarks</a> ·
  <a href="VERIFICATION.md">Verification log</a>
</p>

---

## The interesting part happens after the patch

A patch can look right and still miss the bug. A worker can crash after writing an artifact. Three agents can agree on an explanation that the tests reject.

PatchPilot makes those cases part of the workflow. Reproduction, code, and test investigators gather evidence in parallel. A patch author proposes bounded edits. Deterministic checks decide whether the candidate holds up, while a dashboard exposes attempts, diffs, and verification results.

**The original repository stays untouched. You review the proposed diff.**

| Investigate | Verify | Recover |
| :--- | :--- | :--- |
| Three specialist branches with structured findings | Baseline and candidate checks in disposable Docker containers | PostgreSQL checkpoints and persisted task results |
| Evidence aggregation preserves disagreement | Independent fixture contracts stay outside model context | Idempotent submissions and content-addressed artifacts |
| Bounded source context and model budgets | Failing checks override advisory judge approval | Ordered events support reconnecting clients |

> [!NOTE]
> **Implementation is ahead of validation.** The repository records 12 passing offline unit tests and hash checks for 20 fixture suites. Full dependency-backed tests, the frontend production build, Docker/PostgreSQL integration, restart demos, and real-provider evaluation remain unverified in the recorded preparation environment. The live CI badge above reports workflow status separately. No measured repair rate, speedup, or recovery rate is claimed. [Read the evidence →](VERIFICATION.md)

## Inside a run

<img src="docs/assets/workflow.gif" alt="Animated architecture illustration: planning fans out to three investigators, findings merge into baseline checks and patch authoring, then Docker verification and judging feed a bounded repair loop. PostgreSQL persists execution state." width="1200" />

*Architecture illustration, not a recording of an executed run. [View the static diagram](docs/assets/workflow-static.png).*

The parallel mode is implemented in [`patchpilot/pipeline.py`](patchpilot/pipeline.py):

```mermaid
flowchart TD
    I["Intake + snapshot validation"] --> P["Plan"]
    P --> R["Reproduction"]
    P --> C["Code trace"]
    P --> T["Test coverage"]
    R --> E["Merge evidence"]
    C --> E
    T --> E
    E --> B["Baseline checks"]
    B --> A["Propose edits"]
    A --> V["Docker verification"]
    V --> J["Judge + deterministic verdict"]
    J -->|"Bounded repair"| A
    J --> O["Pass / fail / inconclusive"]
```

<details>
<summary><strong>What each stage contributes</strong></summary>

| Stage | Responsibility | Source |
| --- | --- | --- |
| Intake | Validate the snapshot checksum and configured checks | [Pipeline](patchpilot/pipeline.py) |
| Planner | Separate reproduction, code tracing, and test analysis | [Agent adapter](patchpilot/agents.py) |
| Investigators | Return structured reproduction, code, and coverage findings | [Schemas](patchpilot/models.py) |
| Evidence + baseline | Combine findings and establish pre-patch behavior | [Pipeline](patchpilot/pipeline.py) |
| Author | Propose exact-match source edits without changing protected files | [Repository policy](patchpilot/repository.py) |
| Verifier | Run candidate checks and independent fixture contracts | [Sandbox](patchpilot/sandbox.py) |
| Judge + verdict | Apply deterministic precedence; allow two repair iterations after the initial candidate | [Verdict logic](patchpilot/verification.py) |

</details>

## Try it locally

**Prerequisites:** Python 3.11 or 3.12, Node 22, Docker with Compose, and registry access. Use Linux, macOS with Docker Desktop, or WSL2 with Docker integration. These are the documented setup commands; end-to-end execution is still pending in the recorded verification log.

**1 · Prepare the backend and start the API**

```bash
git clone https://github.com/AkshitCalonia/PatchPilot.git
cd PatchPilot
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'
docker compose up -d --wait
docker build -f Sandbox.Dockerfile -t patchpilot-sandbox:local .
export PATCHPILOT_SANDBOX_IMAGE=patchpilot-sandbox:local
export PATCHPILOT_FAULTS=1 PATCHPILOT_DEMO=1
python -m uvicorn patchpilot.api:app --host 127.0.0.1
```

**2 · Run the scripted recovery demonstration in a second terminal**

```bash
source .venv/bin/activate
export PATCHPILOT_SANDBOX_IMAGE=patchpilot-sandbox:local
export PATCHPILOT_FAULTS=1 PATCHPILOT_DEMO=1
unset PATCHPILOT_MODEL PATCHPILOT_MODEL_KEY
python -m scripts.experiment \
  --faults after_checkpoint after_artifact visible_only \
  --output benchmark-results/demo.json
```

The harness supervises its own worker; leave other workers stopped. This demo uses **scripted agent responses with real PostgreSQL, Docker, and verification code**. It is designed to exercise recovery and hidden-test rejection, not measure model intelligence.

**3 · Open the dashboard in a third terminal**

```bash
cd dashboard
npm install
npm run dev
```

Open **http://127.0.0.1:5173**, then select a run ID printed by the harness. Review its attempts, check results, and diff.

**Next:** [Windows setup](VERIFICATION.md#windows-powershell) · [One real-provider run](VERIFICATION.md#one-real-provider-run) · [Full configuration and API guide](USER_GUIDE.md) · [Dependency lockfile instructions](VERIFICATION.md#resolve-dependencies-and-retain-the-lockfiles)

## Built to be interrupted

Recovery is a designed behavior with integration checks provided. Execution of the full fault suite remains pending in the recorded verification log.

| Injected failure | Intended behavior |
| --- | --- |
| Investigator timeout | Record the deadline failure and retry the task |
| Provider rate limit | Retry a simulated HTTP 429 with backoff and jitter |
| Invalid model output | Reject malformed structured output before retrying |
| Hanging test | Terminate the sandbox subprocess and record the timeout |
| Exit after checkpoint | Resume the same run from persisted graph state |
| Exit after artifact write | Preserve the named diff and its content hash |
| Visible tests pass, independent tests fail | Reject the incomplete candidate and attempt repair |
| Conflicting diagnoses | Preserve the disagreement in collected evidence |
| Budget exhausted | Finish explicitly as inconclusive |

<details>
<summary><strong>The persistence contract: what survives, what can replay</strong></summary>

PostgreSQL holds run records, task attempts, graph checkpoints, pending writes, sequenced events, and content-addressed artifacts. Advisory locks serialize work for a run. Persisted completed tasks can be reused without a new attempt.

**This is not an exactly-once execution claim.** In-flight work can replay, including provider requests whose responses were lost. Unreconciled token reservations remain charged against the run allowance. The wall-clock deadline includes downtime.

The event stream supports `Last-Event-ID` and an `after` parameter so a reconnecting dashboard can replay missing events. Artifact responses carry SHA-256-based ETags.

[Worker implementation](patchpilot/worker.py) · [Persistence implementation](patchpilot/store.py) · [API implementation](patchpilot/api.py)

</details>

## Verification has the final word

- **Protected tests:** edits cannot modify tests, check configuration, or protected files.
- **Baseline comparison:** new failing test identifiers and disappearing baseline cases reject the candidate.
- **Independent contracts:** 20 fixture suites are stored separately, hashed, and rechecked before execution. Their raw output and identifiers stay outside model context and API artifacts.
- **Observed bug evidence:** a benchmark pass requires the independent contract to fail before the change and pass afterward.
- **Advisory judge:** model approval cannot override failed checks. Missing evidence can produce an inconclusive outcome.

<details>
<summary><strong>Sandbox boundaries and scope</strong></summary>

PatchPilot is a **loopback-only tool for trusted local repositories**, not a public service for hostile code.

Checks run as a non-root UID with networking disabled, a read-only root filesystem and source mount, dropped capabilities, and limits on CPU, memory, PIDs, temporary space, and execution time. Credentials stay outside the containers. Agents receive structured context and return findings or edits; they do not receive a host shell or Docker socket.

The worker controls Docker. Basic containers alone are insufficient as a hostile-code security boundary. The host operator can access independent tests, and candidate code executes alongside those tests inside the verifier environment.

[Inspect the sandbox configuration](patchpilot/sandbox.py)

</details>

## Measure the system, not the pitch

**Does parallel investigation actually improve the result?** The benchmark harness compares three modes under the same model, tools, check suites, token allowance, and repair limits:

| Mode | Investigation strategy |
| --- | --- |
| Single agent | One author context receives source, symbols, tests, and executed baseline evidence |
| Sequential specialists | Planner and specialist investigators execute sequentially |
| Parallel specialists | The same investigator nodes execute concurrently |

The fixture set spans parsing, boundaries, pagination, state handling, and retries. Three trials across 20 fixtures and three modes produce **180 planned runs**. Submission order is randomized within each trial. Paired comparisons use 2,000 bootstrap resamples clustered by fixture.

**Results are pending.** Synthetic aggregation and budget-guard tests are not real-model benchmark evidence. A paid batch requires explicit token prices and a USD cost cap before submission.

[Benchmark methodology and commands →](BENCHMARK.md)

<details>
<summary><strong>Metrics and interpretation</strong></summary>

- Verified repair rate and regression rates.
- Submission-to-final-event wall time and provider-token cost.
- Advisory approvals rejected by deterministic checks.
- Repeated task attempts across checkpoint resume.
- Fault scenarios reaching their expected outcomes, including an inconclusive budget stop.

A paired interval containing zero is reported as inconclusive for the parallelism comparison. Cost and regression estimates belong alongside latency and repair results. Conclusions are limited to the small Python fixtures and chosen provider configuration.

</details>

## Read the implementation

| Component | Where to look |
| --- | --- |
| FastAPI endpoints, idempotent submissions, SSE | [`patchpilot/api.py`](patchpilot/api.py) |
| LangGraph branching, retries, bounded repair | [`patchpilot/pipeline.py`](patchpilot/pipeline.py) |
| Checkpoint resume and worker lifecycle | [`patchpilot/worker.py`](patchpilot/worker.py) |
| PostgreSQL task records, events, artifacts | [`patchpilot/store.py`](patchpilot/store.py) |
| Docker execution and deterministic verdicts | [`patchpilot/sandbox.py`](patchpilot/sandbox.py), [`patchpilot/verification.py`](patchpilot/verification.py) |
| React + TypeScript dashboard | [`dashboard/src/main.tsx`](dashboard/src/main.tsx) |
| Fixtures and cost-capped experiments | [`fixtures/manifest.json`](fixtures/manifest.json), [`scripts/experiment.py`](scripts/experiment.py) |
| GitHub Actions configuration | [`.github/workflows/ci.yml`](.github/workflows/ci.yml) |

---

<p align="center">
  <strong>Inspect the evidence. Review the patch. Keep the decision yours.</strong><br />
  <a href="USER_GUIDE.md">User guide</a> ·
  <a href="VERIFICATION.md">Verification log</a> ·
  <a href="BENCHMARK.md">Benchmark design</a> ·
  <a href="RESUME_EVIDENCE.md">Claim-to-evidence map</a>
</p>
