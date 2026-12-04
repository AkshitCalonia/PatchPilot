# Publication verification

## Observed December 3–4, 2026

The checkout was inspected from Windows PowerShell. The available interpreter for offline checks was Python 3.12.14 from the workspace tooling. Node 22.20.0 and npm 10.9.3 were available. The commands below use `python` to denote that interpreter. Commands that could only be prepared for a different environment are listed separately.

| Command or check | Observed outcome |
| --- | --- |
| `where.exe docker.exe`, `docker version`, `docker compose version` | No Docker executable on PATH. Both Docker invocations returned PowerShell's command-not-found error. |
| `wsl.exe --list --quiet` | `Wsl/EnumDistros/Service/E_ACCESSDENIED`. |
| `Test-NetConnection -ComputerName 127.0.0.1 -Port 55432 -InformationLevel Quiet` | `False`. No connection to the expected local PostgreSQL port. |
| `curl.exe -I --connect-timeout 5 --max-time 8 https://pypi.org/simple/` and the equivalent request to `https://registry.npmjs.org/` | Both returned curl exit 7 on the HTTPS connection. |
| `python -m pip install --dry-run --disable-pip-version-check --retries 0 --timeout 5 -e '.[test]'` | Exit 1. The isolated build could not reach PyPI to fetch setuptools. pip reported Windows socket permission error 10013. |
| `python -m pip install --dry-run --disable-pip-version-check --no-build-isolation -e '.[test]'` | Exit 1. The installed build tooling produced editable metadata, then pip could not resolve the pinned FastAPI package from the unreachable index. |
| `python -m pytest -q` | Exit 1 at import. pytest was unavailable. The pinned backend, PostgreSQL, and sandbox suites did not execute. |
| `npm.cmd install --package-lock-only --ignore-scripts --no-audit --no-fund --fetch-retries=0 --fetch-timeout=5000` from dashboard | Exit 1 with `EACCES` fetching the React types metadata. Neither a transitive npm lock nor a Python lock could be resolved in this checkout. |
| `npm.cmd run build` from dashboard | Exit 1. `tsc` was unavailable, so the full type check and production bundle did not run. |
| `python -m scripts.experiment --faults after_checkpoint after_artifact visible_only --output benchmark-results/demo.json` | Exit 1 at import because httpx was unavailable. No worker process or recovery result was produced. |
| One real-provider smoke and the paid benchmark | No model requests were sent. Both depend on the real worker, PostgreSQL, and Docker verifier. No cap was supplied for a paid batch in this session. |

### Offline checks

`python -m unittest discover -s tests -p test_core.py -v` ran 12 unit tests successfully with the available interpreter and its installed Pydantic. This exercised edit policy and verdict logic, benchmark cap calculation, and the hashes and syntax of the 20 fixture suites. The unit run used the interpreter's installed Pydantic 2.14.3. The project pins Pydantic 2.11.7 for the integration environment.

Python source parsing, JSON/TOML parsing, and TSX syntax transpilation with the bundled Babel parser were also exercised. TSX syntax transpilation supplies no TypeScript type-check or production-build evidence. The previous benchmark aggregation smoke used synthetic inputs. There are no measured provider or recovery outcomes.

### Publication audit

- Workspace file names and text were checked for typical API-token formats, private-key blocks, literal credential assignments, local configuration files, dumps, logs, absolute machine paths, and private data indicators. No live key or private-data file was identified in the 115 publication files scanned. Pattern scans can miss secrets.
- Loopback development credentials are present in [Compose](compose.yaml), the [default database configuration](patchpilot/config.py), and [CI](.github/workflows/ci.yml). The local validation commands use that same disposable account. The [environment example](.env.example) contains no real provider key. [Ignore rules](.gitignore) cover local dependency trees, environment overrides, common credential files, caches, benchmark outputs, and database data directories.
- `git rev-parse --show-toplevel` and `git log --all --oneline` reported that this workspace is outside a Git repository. No history was available here. `git check-ignore --quiet --no-index` passed for 11 ignored paths and four publication paths using a temporary Git directory. Inspect the histories of all refs in the actual publication repository if files are copied into an existing clone.
- Open publication checks are to generate both lockfiles with registry access and record the full dependency, build, container, and recovery runs below. The single provider smoke and the model benchmark have separate outputs.

## Windows PowerShell

Use a Windows machine where WSL2 and Docker Desktop are permitted. In an elevated PowerShell terminal, run `wsl.exe --install -d Ubuntu` if Ubuntu is absent. Restart and finish creating the Ubuntu user. Start Docker Desktop with its WSL2 engine and enable integration for Ubuntu. The backend runs inside WSL2, and the frontend can build in native PowerShell. [Microsoft WSL installation](https://learn.microsoft.com/en-us/windows/wsl/install) · [Docker Desktop WSL integration](https://docs.docker.com/desktop/features/wsl/)

From the project root in PowerShell, check the environment and enter WSL2. Substitute your distro name if needed.

~~~powershell
wsl.exe --list --verbose
wsl.exe -d Ubuntu -- docker version
wsl.exe -d Ubuntu -- docker compose version
node --version
npm.cmd --version
wsl.exe -d Ubuntu --cd "$((Get-Location).Path)" -- bash
~~~

### Resolve dependencies and retain the lockfiles

In the WSL2 shell, use Python 3.11 or 3.12 with venv support. Create the Python lock once using public package indexes, then sync against it. Keep `uv.lock` in the publication checkout. For subsequent setups, use `uv lock --check` and `uv sync --locked --extra test` against the existing lock. [uv locking and syncing](https://docs.astral.sh/uv/concepts/projects/sync/)

~~~bash
python3 --version
python3 -m venv .lock-tools
.lock-tools/bin/python -m pip install uv
.lock-tools/bin/uv lock
.lock-tools/bin/uv sync --locked --extra test
.lock-tools/bin/uv pip check --python .venv/bin/python
source .venv/bin/activate
~~~

In a PowerShell tab at the project root, generate `dashboard/package-lock.json` once. Use `npm.cmd ci` against that lock for subsequent installs. Keep the lock alongside `package.json`. [npm ci documentation](https://docs.npmjs.com/cli/v10/commands/npm-ci/)

~~~powershell
Push-Location dashboard
try {
    npm.cmd install --package-lock-only --ignore-scripts --no-audit --no-fund
    if ($LASTEXITCODE) { throw 'Dependency resolution failed' }
    npm.cmd ci --no-audit --no-fund
    if ($LASTEXITCODE) { throw 'Dependency installation failed' }
    npm.cmd run build
    if ($LASTEXITCODE) { throw 'Type check or production build failed' }
} finally {
    Pop-Location
}
~~~

### PostgreSQL and Docker verification

Run these inside WSL2 from the project root with the environment active. Review the pass, fail, and skip counts. The integration and sandbox selections should execute tests for their respective services.

~~~bash
source .venv/bin/activate
docker compose up -d --wait
docker compose ps
docker build -f Sandbox.Dockerfile -t patchpilot-sandbox:local .
export PATCHPILOT_SANDBOX_IMAGE=patchpilot-sandbox:local
export PATCHPILOT_TEST_DATABASE=postgresql://patchpilot:patchpilot@127.0.0.1:55432/patchpilot
python -m pytest -q -rs -m "not integration and not sandbox"
python -m pytest -q -rs -m integration
python -m pytest -q -rs -m sandbox
~~~

### Worker termination and restart

Start the API in one WSL2 tab.

~~~bash
source .venv/bin/activate
export PATCHPILOT_SANDBOX_IMAGE=patchpilot-sandbox:local
export PATCHPILOT_DEMO=1 PATCHPILOT_FAULTS=1
python -m uvicorn patchpilot.api:app --host 127.0.0.1
~~~

Run the scripted recovery demo in another WSL2 tab. Leave other workers stopped so the harness owns worker termination and restart. The commands below produce separate local reports for the three demo scenarios and the full nine-scenario suite.

~~~bash
source .venv/bin/activate
export PATCHPILOT_SANDBOX_IMAGE=patchpilot-sandbox:local
unset PATCHPILOT_MODEL PATCHPILOT_MODEL_KEY
python -m scripts.experiment --faults after_checkpoint after_artifact visible_only --output benchmark-results/demo.json
python -m scripts.experiment --faults all --output benchmark-results/recovery.json
~~~

For the dashboard, run `npm.cmd run dev` from `dashboard` in PowerShell, then open http://127.0.0.1:5173. Select the run IDs printed by the harness. Verify the checkpoint-resumed event and matching diff hash for the restart cases and the independent-test rejection in `visible_only`.

### One real-provider run

Keep the API and Compose database running and allow the scripted demo worker to finish. In a fresh WSL2 shell, enter the model identifier and key interactively. The key is read without echo and inherited by the worker process. Keep it out of shell command arguments, chat, and files. For a compatible provider other than the default, export `PATCHPILOT_MODEL_URL` with its base URL before starting the worker.

~~~bash
source .venv/bin/activate
export PATCHPILOT_SANDBOX_IMAGE=patchpilot-sandbox:local
export PATCHPILOT_DEMO=0 PATCHPILOT_FAULTS=0
read -rp 'Exact provider model ID: ' PATCHPILOT_MODEL
read -rsp 'Provider API key: ' PATCHPILOT_MODEL_KEY
printf '\n'
export PATCHPILOT_MODEL PATCHPILOT_MODEL_KEY
read -rp 'Input USD per million tokens: ' INPUT_PRICE
read -rp 'Output USD per million tokens: ' OUTPUT_PRICE
read -rp 'Maximum USD for this single run: ' COST_CAP_USD
(
  python -m patchpilot.worker &
  worker=$!
  trap 'kill "$worker" 2>/dev/null || true; wait "$worker" 2>/dev/null || true' EXIT
  python -m scripts.experiment --provider-smoke \
    --input-per-million "$INPUT_PRICE" --output-per-million "$OUTPUT_PRICE" \
    --cost-cap-usd "$COST_CAP_USD" --output benchmark-results/provider-smoke.json
)
unset PATCHPILOT_MODEL_KEY
~~~

The smoke requires a passing final run with nonzero recorded model usage, passing independent tests, and a diff that can be downloaded and checked by hash. It does not contribute to the multi-trial comparison. For repeated model runs, supply a separately chosen explicit cap and use the [benchmark commands](BENCHMARK.md#compare-model-runs).
