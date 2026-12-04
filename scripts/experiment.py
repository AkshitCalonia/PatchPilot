"""Exercise a local PatchPilot API using repeated, paired model trials."""

import argparse
import hashlib
import json
import os
import random
import statistics
import subprocess
import sys
import time
import uuid
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

import httpx
import psycopg
from psycopg.rows import dict_row

from patchpilot import config
from patchpilot.cost import plan_cost


ACTIONS = {"X-PatchPilot-Action": "1"}
TERMINAL = {"pass", "fail", "inconclusive", "cancelled", "paused"}
MODES = ("single", "sequential", "parallel")
CRASHES = {"after_checkpoint": 71, "after_artifact": 72}
SCENARIOS = (
    "investigator_timeout", "rate_limit", "invalid_output", "hanging_test",
    "after_checkpoint", "after_artifact", "visible_only", "conflict", "budget",
)


def get(client, path):
    response = client.get(path)
    response.raise_for_status()
    return response.json()


def submit(client, fixture, mode, tokens, seconds, task_seconds, faults):
    response = client.post("/runs", json={
        "repository": fixture["id"], "fixture": fixture["id"], "report": fixture["report"],
        "mode": mode, "tokens": tokens, "seconds": seconds, "task_seconds": task_seconds, "faults": faults,
    }, headers={**ACTIONS, "Idempotency-Key": str(uuid.uuid4())})
    response.raise_for_status()
    return response.json()["id"]


def wait(client, run_id, limit, worker=None):
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        run = get(client, f"/runs/{run_id}")
        if run["status"] in TERMINAL:
            return run
        if worker is not None and worker.poll() is not None:
            return None
        time.sleep(0.35)
    raise TimeoutError(f"run {run_id} did not finish")


def collect(run, expected_model, prices):
    with psycopg.connect(config.DATABASE, row_factory=dict_row) as conn:
        events = conn.execute(
            "SELECT kind,data,seq,at FROM pp_events WHERE run_id=%s ORDER BY seq", (run["id"],),
        ).fetchall()
        candidates = conn.execute(
            """SELECT b.body FROM pp_artifacts a JOIN pp_blobs b ON a.hash=b.hash
               WHERE a.run_id=%s AND a.name LIKE 'candidate-%%.json'""", (run["id"],),
        ).fetchall()
        judges = conn.execute(
            """SELECT b.body FROM pp_artifacts a JOIN pp_blobs b ON a.hash=b.hash
               WHERE a.run_id=%s AND a.name LIKE 'judgment-%%.json'""", (run["id"],),
        ).fetchall()
    models = {event["data"]["model"] for event in events if event["kind"] == "worker_configuration"}
    if models != {expected_model}:
        raise RuntimeError(f"run used {models}, expected {expected_model!r}")
    restarts = [event["seq"] for event in events if event["kind"] == "checkpoint_resumed"]
    starts = {}
    repeated = 0
    for event in events:
        if event["kind"] != "attempt_started":
            continue
        task = event["data"]["task"]
        if task in starts and any(starts[task] < point < event["seq"] for point in restarts):
            repeated += 1
        starts[task] = event["seq"]
    timestamps = [event["at"] for event in events]
    if [event["seq"] for event in events] != list(range(1, len(events) + 1)):
        raise RuntimeError("execution history contains a sequence gap")
    open_branches = set()
    parallel_overlap = False
    branch_tasks = {"repro", "code", "coverage"}
    for event in events:
        task = event["data"].get("task")
        if task in branch_tasks and event["kind"] == "attempt_started":
            open_branches.add(task)
            parallel_overlap |= len(open_branches) > 1
        if task in branch_tasks and event["kind"] == "attempt_finished":
            open_branches.discard(task)
        if event["kind"] == "checkpoint_resumed":
            open_branches.clear()
    judgments = [json.loads(row["body"]) for row in judges]
    checks = [json.loads(row["body"]) for row in candidates]
    prompt, output = run["input_tokens"], run["output_tokens"]
    return {
        "run_id": run["id"], "status": run["status"],
        "verified": run["status"] == "pass",
        "regression": any(item["regressions"] for item in checks),
        "regression_final": bool((run["result"] or {}).get("verification", {}).get("regressions")),
        "claimed": sum(item["claimed"] for item in judgments),
        "false_claims": sum(item["claimed"] and item["outcome"] == "fail" for item in judgments),
        "hidden_false_claims": sum(item["claimed"] and item.get("independent_check_failed", False) for item in judgments),
        "seconds": (timestamps[-1] - timestamps[0]).total_seconds(),
        "input_tokens": prompt, "output_tokens": output,
        "unreconciled_reservation": run["budget_used"] - prompt - output,
        "cost_usd": (prompt * prices[0] + output * prices[1]) / 1_000_000,
        "repeated_attempts_after_restart": repeated,
        "checkpoint_resumes": len(restarts),
        "investigator_overlap": parallel_overlap,
        "investigator_attempts": {
            task["id"]: task["attempts"] for task in run["tasks"] if task["id"] in branch_tasks
        },
        "candidate_zero_diff_events": sum(
            event["kind"] == "artifact_written" and event["data"].get("name") == "candidate-0.diff"
            for event in events
        ),
        "faults": [e["data"]["fault"] for e in events if e["kind"] == "fault_injected"],
        "attempt_failures": [e["data"] for e in events
                             if e["kind"] == "attempt_finished" and e["data"]["status"] != "complete"],
    }


def mean(rows, field):
    return statistics.fmean(row[field] for row in rows)


def metrics(rows):
    claims = sum(row["claimed"] for row in rows)
    return {
        "verified_rate": mean(rows, "verified"),
        "any_candidate_regression_rate": mean(rows, "regression"),
        "final_regression_rate": mean(rows, "regression_final"),
        "mean_wall_seconds": mean(rows, "seconds"),
        "mean_reported_cost_usd": mean(rows, "cost_usd"),
        "false_success_rate": sum(row["false_claims"] for row in rows) / claims if claims else None,
        "hidden_false_success_rate": sum(row["hidden_false_claims"] for row in rows) / claims if claims else None,
    }


def compare(rows, seed):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["fixture"]].append(row)
    names = sorted(grouped)
    rng = random.Random(seed)
    draws = defaultdict(list)
    groups = (*MODES, "parallel_minus_sequential", "parallel_minus_single")

    def evaluate(sample):
        m = {mode: metrics([row for row in sample if row["mode"] == mode]) for mode in MODES}
        for other in ("single", "sequential"):
            m[f"parallel_minus_{other}"] = {
                key: m["parallel"][key] - m[other][key]
                if m["parallel"][key] is not None and m[other][key] is not None else None
                for key in m["parallel"]
            }
        return m

    for _ in range(2000):
        sample = [row for name in rng.choices(names, k=len(names)) for row in grouped[name]]
        estimates = evaluate(sample)
        for group in groups:
            for field, value in estimates[group].items():
                if value is not None:
                    draws[group, field].append(value)
    estimates = evaluate(rows)
    for group in groups:
        for field, estimate in estimates[group].items():
            ordered = sorted(draws[group, field])
            interval = [ordered[int(q * (len(ordered) - 1))] for q in (0.025, 0.975)] if ordered else None
            estimates[group][field] = {"estimate": estimate, "cluster_bootstrap_95": interval}
    estimates["outcomes"] = {mode: dict(Counter(row["status"] for row in rows if row["mode"] == mode)) for mode in MODES}
    latency = estimates["parallel_minus_sequential"]["mean_wall_seconds"]["cluster_bootstrap_95"]
    quality = estimates["parallel_minus_sequential"]["verified_rate"]["cluster_bootstrap_95"]
    estimates["parallel_interpretation"] = {
        "latency": "faster" if latency[1] < 0 else "slower" if latency[0] > 0 else "inconclusive",
        "verified_rate": "higher" if quality[0] > 0 else "lower" if quality[1] < 0 else "inconclusive",
    }
    return estimates


def spawn_worker():
    return subprocess.Popen(
        [sys.executable, "-m", "patchpilot.worker"],
        env={**os.environ, "PATCHPILOT_DEMO": "1", "PATCHPILOT_FAULTS": "1", "PATCHPILOT_WORKERS": "1"},
    )


def verify_review_endpoints(client, result):
    path = f"/runs/{result['id']}"
    expected = result["seq"]
    with client.stream("GET", path + "/events", headers={"Last-Event-ID": str(expected - 1)}) as stream:
        stream.raise_for_status()
        messages = (line for line in stream.iter_lines() if line)
        if next(messages) != f"id: {expected}":
            raise RuntimeError("event stream did not resume from the requested sequence")
        last = next(messages)
        if not last.startswith("data: ") or json.loads(last[6:])["kind"] != "run_finished":
            raise RuntimeError("final run event is missing")
    diff = (result["result"] or {}).get("verification", {}).get("diff")
    if diff:
        artifact = next(item for item in result["artifacts"] if item["name"] == diff)
        response = client.get(f"{path}/artifacts/{diff}")
        response.raise_for_status()
        if (response.headers["etag"] != '"' + artifact["hash"] + '"'
                or hashlib.sha256(response.content).hexdigest() != artifact["hash"]
                or not response.text.startswith("--- a/")):
            raise RuntimeError("diff artifact cannot be reviewed or its hash does not match")


def failure_suite(client, fixture, selected):
    if config.MODEL:
        raise SystemExit("Use the scripted provider for reproducible failure injection")
    observations = []
    for name in selected:
        worker = spawn_worker()
        try:
            run_id = submit(client, fixture, "parallel", 100_000, 150, 5, [name])
            print(f"{name}: {run_id}", flush=True)
            result = wait(client, run_id, 120, worker)
            if name in CRASHES:
                if result is not None or worker.poll() != CRASHES[name]:
                    raise RuntimeError(f"worker did not terminate at {name}")
                worker = spawn_worker()
                response = client.post(f"/runs/{run_id}/resume", headers=ACTIONS)
                response.raise_for_status()
                result = wait(client, run_id, 120, worker)
            if result is None:
                raise RuntimeError("worker exited unexpectedly")
            if result["status"] != "paused":
                verify_review_endpoints(client, result)
            data = collect(result, "scripted", (0, 0))
            data["scenario"] = name
            data["recovered"] = (
                name in data["faults"]
                and data["status"] == ("inconclusive" if name == "budget" else "pass")
                and (name not in CRASHES or data["checkpoint_resumes"] > 0)
                and (name != "after_artifact" or (
                    data["candidate_zero_diff_events"] == 1 and data["repeated_attempts_after_restart"] > 0
                ))
                and (name not in {"investigator_timeout", "rate_limit", "invalid_output", "hanging_test"}
                     or any(item["status"] == "retryable" for item in data["attempt_failures"]))
                and (name != "investigator_timeout" or (
                    data["investigator_overlap"]
                    and data["investigator_attempts"] == {"repro": 2, "code": 1, "coverage": 1}
                ))
                and (name != "visible_only" or data["hidden_false_claims"] > 0)
                and (name != "conflict" or bool(result["result"]["evidence"]["disagreements"]))
            )
            observations.append(data)
        finally:
            if worker.poll() is None:
                worker.terminate()
                worker.wait(timeout=25)
    return observations


def money(value):
    try:
        return Decimal(value)
    except InvalidOperation as error:
        raise argparse.ArgumentTypeError("enter a decimal amount in USD") from error


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--tokens", type=int, default=100_000)
    parser.add_argument("--seconds", type=int, default=240)
    parser.add_argument("--task-seconds", type=int, default=30)
    parser.add_argument("--input-per-million", type=money)
    parser.add_argument("--output-per-million", type=money)
    parser.add_argument("--cost-cap-usd", type=money)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--faults", nargs="+", choices=(*SCENARIOS, "all"))
    mode.add_argument("--provider-smoke", action="store_true", help="run one real-model pagination case")
    args = parser.parse_args()
    fixtures = json.loads((config.BENCHMARK / "manifest.json").read_text(encoding="utf-8"))
    fixture = next(item for item in fixtures if item["id"] == "page_start")
    if not args.faults:
        if not config.MODEL:
            parser.error("set PATCHPILOT_MODEL for a provider-backed run")
        if not args.provider_smoke and args.trials < 2:
            parser.error("comparison requires at least two trials")
        prices = (args.input_per_million, args.output_per_million)
        run_count = 1 if args.provider_smoke else len(fixtures) * len(MODES) * args.trials
        try:
            bound = plan_cost(run_count, args.tokens, *prices, args.cost_cap_usd)
        except ValueError as error:
            parser.error(str(error))
        cost_plan = {
            "cost_cap_usd": str(args.cost_cap_usd), "planned_maximum_token_cost_usd": str(bound),
            "planned_runs": run_count, "tokens_per_run": args.tokens,
            "prices_per_million": [str(price) for price in prices],
        }
        print(f"Planned {run_count} run(s), maximum accounted token cost USD {bound}", flush=True)
    with httpx.Client(base_url=args.api, timeout=15, trust_env=False) as client:
        if args.faults:
            selected = SCENARIOS if "all" in args.faults else args.faults
            observations = failure_suite(client, fixture, selected)
            report = {"kind": "scripted_recovery", "scenarios": observations,
                      "recovery_success_rate": mean(observations, "recovered")}
        elif args.provider_smoke:
            run_id = submit(client, fixture, "parallel", args.tokens, args.seconds, args.task_seconds, [])
            print(f"provider smoke {fixture['id']} {run_id}", flush=True)
            result = wait(client, run_id, args.seconds + 60)
            row = collect(result, config.MODEL, tuple(map(float, prices)))
            report = {"kind": "provider_smoke", "model": config.MODEL, "budget": cost_plan,
                      "fixture": fixture["id"], "run": row}
            write(args.output, report)
            if (result["status"] != "pass" or row["input_tokens"] + row["output_tokens"] == 0
                    or result["result"]["verification"]["checks"].get("hidden", {}).get("status") != "pass"):
                raise SystemExit("provider smoke did not produce a verified repair with recorded model usage")
            verify_review_endpoints(client, result)
            if result["budget_used"] > args.tokens:
                raise SystemExit("provider usage exceeded the run's token budget")
        else:
            rng = random.Random(args.seed)
            observations = []
            for trial in range(1, args.trials + 1):
                for fixture in rng.sample(fixtures, k=len(fixtures)):
                    for mode in rng.sample(MODES, k=len(MODES)):
                        run_id = submit(client, fixture, mode, args.tokens, args.seconds, args.task_seconds, [])
                        print(f"{trial} {fixture['id']} {mode} {run_id}", flush=True)
                        result = wait(client, run_id, args.seconds + 60)
                        observations.append({
                            **collect(result, config.MODEL, tuple(map(float, prices))), "fixture": fixture["id"],
                            "trial": trial, "mode": mode,
                        })
                        write(args.output, {"kind": "model_comparison", "complete": False,
                                            "budget": cost_plan, "runs": observations})
                        if result["budget_used"] > args.tokens:
                            raise SystemExit("provider usage exceeded a run's token budget, remaining trials were stopped")
            report = {
                "kind": "model_comparison", "complete": True, "model": config.MODEL, "seed": args.seed, "trials": args.trials,
                "tokens": args.tokens, "seconds": args.seconds, "task_seconds": args.task_seconds,
                "budget": cost_plan, "runs": observations, "summary": compare(observations, args.seed),
            }
    write(args.output, report)
    if args.faults and report["recovery_success_rate"] != 1:
        raise SystemExit("one or more injected scenarios did not recover as expected")


def write(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


if __name__ == "__main__":
    main()
