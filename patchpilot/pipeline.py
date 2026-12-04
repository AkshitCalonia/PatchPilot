import asyncio
import hashlib
import json
import os
import time
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy
from opentelemetry import trace

from . import config
from .agents import BudgetExceeded, Permanent, Provider, Transient, tool_context
from .models import CodeFinding, Plan, Proposal, Reproduction, RunInput, TestFinding, Verdict
from .repository import apply
from .sandbox import Sandbox, checks, protected_paths
from .store import canonical, digest
from .verification import decide, issue_observed


class State(TypedDict, total=False):
    iteration: int
    plan: dict
    repro: dict
    code: dict
    coverage: dict
    evidence: dict
    baseline: dict
    author: dict
    verify: dict
    judge: dict


RETRY = RetryPolicy(
    initial_interval=0.25, backoff_factor=2, max_interval=3,
    max_attempts=3, jitter=True, retry_on=Transient,
)
TRACER = trace.get_tracer("patchpilot")


class Pipeline:
    def __init__(self, store, row, sandbox=None):
        self.store = store
        self.run_id = row["id"]
        self.request = RunInput.model_validate(row["request"])
        self.source = row["source"]
        self.source_hash = row["source_hash"]
        self.hidden_hash = row["hidden_hash"]
        self.sandbox = sandbox or Sandbox()
        self.provider = Provider(store, self.run_id, self.request.tokens, self.request.fixture)
        self.sandbox_slots = asyncio.Semaphore(3)

    async def fault(self, name):
        return name in self.request.faults and await self.store.inject(self.run_id, name)

    async def task(self, key, operation, seconds=None):
        saved = await self.store.one(
            "SELECT output,status FROM pp_tasks WHERE run_id=%s AND id=%s", (self.run_id, key),
        )
        if saved and saved["status"] == "complete":
            await self.store.event(self.run_id, "task_reused", task=key)
            return saved["output"]
        attempt = await self.store.begin_task(self.run_id, key)
        started = time.monotonic()
        status = "complete"
        output = None
        detail = {}
        try:
            with TRACER.start_as_current_span(key) as span:
                span.set_attribute("patchpilot.run_id", str(self.run_id))
                span.set_attribute("patchpilot.attempt", attempt)
                async with asyncio.timeout(seconds or self.request.task_seconds):
                    output = await operation()
            return output
        except TimeoutError as error:
            status, detail = "retryable", {"error": "task deadline elapsed"}
            raise Transient(f"{key} deadline elapsed") from error
        except Transient as error:
            status, detail = "retryable", {"error": str(error)}
            raise
        except asyncio.CancelledError:
            status, detail = "interrupted", {"error": "worker interrupted"}
            raise
        except Exception as error:
            status = "permanent" if isinstance(error, (Permanent, ValueError)) else "error"
            detail = {"error": str(error) if status == "permanent" else type(error).__name__}
            raise
        finally:
            await self.store.end_task(
                self.run_id, key, status, output,
                attempt=attempt, seconds=round(time.monotonic() - started, 3), **detail,
            )

    def compile(self, saver):
        graph = StateGraph(State)
        for name in ("intake", "plan", "repro", "code", "coverage", "evidence", "baseline", "author", "verify", "judge"):
            graph.add_node(name, getattr(self, name), retry_policy=RETRY)
        graph.add_node("repair", self.repair)
        graph.add_edge(START, "intake")
        if self.request.mode == "single":
            graph.add_edge("intake", "repro")
            graph.add_edge("repro", "baseline")
        else:
            graph.add_edge("intake", "plan")
            if self.request.mode == "parallel":
                for name in ("repro", "code", "coverage"):
                    graph.add_edge("plan", name)
                graph.add_edge(["repro", "code", "coverage"], "evidence")
            else:
                graph.add_edge("plan", "repro")
                graph.add_edge("repro", "code")
                graph.add_edge("code", "coverage")
                graph.add_edge("coverage", "evidence")
            graph.add_edge("evidence", "baseline")
        graph.add_edge("baseline", "author")
        graph.add_edge("author", "verify")
        graph.add_edge("verify", "judge")
        graph.add_conditional_edges("judge", self.next_step, {"repair": "repair", "end": END})
        graph.add_edge("repair", "author")
        return graph.compile(checkpointer=saver)

    async def intake(self, state):
        async def run():
            if digest(canonical(self.source)) != self.source_hash:
                raise Permanent("repository snapshot checksum mismatch")
            if await self.fault("budget"):
                if not await self.store.reserve(self.run_id, self.request.tokens + 1, self.request.tokens):
                    raise BudgetExceeded("model token budget exhausted")
            checks(self.source, self.request.reproduction)
            return {"source_hash": self.source_hash, "files": len(self.source)}

        await self.task("intake", run)
        return {"iteration": 0}

    async def plan(self, state):
        async def run():
            if await self.fault("rate_limit"):
                raise Transient("provider HTTP 429 (injected)")
            return (await self.provider.ask("plan", Plan, {
                "report": self.request.report,
                "inventory": sorted(self.source)[:150],
                "reproduction": self.request.reproduction,
            })).model_dump()

        return {"plan": await self.task("plan", run)}

    def context(self, state):
        preferred = state.get("plan", {}).get("paths", [])
        return tool_context(self.source, self.request.report, preferred)

    async def repro(self, state):
        async def run():
            if await self.fault("after_checkpoint"):
                os._exit(71)
            if await self.fault("investigator_timeout"):
                async with asyncio.timeout(self.request.task_seconds):
                    await asyncio.sleep(self.request.task_seconds + 1)
            names = ["tests"]
            if self.request.reproduction:
                names.append("reproduction")
            results = await joined(*(self.check("baseline", name, self.source) for name in names))
            observed = dict(zip(names, results, strict=True))
            if self.request.mode == "single":
                return {"checks": observed}
            finding = await self.provider.ask("repro", Reproduction, {
                "report": self.request.report, "goal": state["plan"]["reproduce"],
                "executed": observed,
            })
            return {"checks": observed, **finding.model_dump()}

        return {"repro": await self.task("repro", run, self.request.task_seconds * 2 + 8)}

    async def code(self, state):
        async def run():
            tools = self.context(state)
            finding = await self.provider.ask("code", CodeFinding, {
                "report": self.request.report, "goal": state["plan"]["trace"],
                "files": tools["sources"], "symbols": tools["symbols"],
            }, invalid=await self.fault("invalid_output"))
            body = tools["sources"].get(finding.path, "")
            if finding.line > len(body.splitlines()):
                raise Transient("code investigator cited a line outside its supplied source")
            result = finding.model_dump()
            if await self.fault("conflict"):
                result["diagnosis"] = "Caller supplies an invalid size and the offset calculation is correct."
                result["explanation"] = "The caller and implementation might disagree about page size."
            return result

        return {"code": await self.task("code", run)}

    async def coverage(self, state):
        async def run():
            finding = await self.provider.ask("coverage", TestFinding, {
                "report": self.request.report, "goal": state["plan"]["coverage"],
                "tests": self.context(state)["tests"],
            })
            return finding.model_dump()

        return {"coverage": await self.task("coverage", run)}

    async def evidence(self, state):
        async def run():
            code = state["code"]
            hypotheses = [state["repro"]["diagnosis"], code["diagnosis"]]
            review = [] if hypotheses[0].casefold() == hypotheses[1].casefold() else hypotheses
            return {
                "behavior": {k: v for k, v in state["repro"].items() if k != "checks"},
                "code": code, "coverage": state["coverage"], "disagreements": review,
            }

        return {"evidence": await self.task("evidence", run)}

    def hidden(self):
        if not self.hidden_hash:
            return None
        path = config.BENCHMARK / "hidden" / f"{self.request.fixture}.py"
        try:
            content = path.read_bytes()
            if hashlib.sha256(content).hexdigest() != self.hidden_hash:
                raise Permanent("independent test checksum mismatch")
            return content.decode("utf-8")
        except (OSError, UnicodeError) as error:
            raise Permanent("independent test fixture is unavailable") from error

    async def check(self, label, name, source):
        async def run():
            argv = checks(self.source, self.request.reproduction).get(name, [])
            contract = self.hidden() if name == "hidden" else None
            hang = label == "baseline" and name == "tests" and await self.fault("hanging_test")
            async with self.sandbox_slots:
                result = await self.sandbox.run(
                    f"{self.run_id}/{label}/{name}", source, argv,
                    self.request.task_seconds, hidden=contract, hang=hang,
                )
            if hang:
                await self.store.event(self.run_id, "sandbox_timeout", task=f"{label}/{name}", status=result.status)
                if result.status == "timeout":
                    raise Transient("sandbox test timed out")
            return result.model_dump()

        return await self.task(f"{label}/{name}", run, self.request.task_seconds * 2 + 7)

    async def baseline(self, state):
        async def run():
            names = ["types", "lint"] + (["hidden"] if self.hidden_hash else [])
            results = await joined(*(self.check("baseline", name, self.source) for name in names))
            complete = {**state["repro"]["checks"], **dict(zip(names, results, strict=True))}
            await self.store.artifact(self.run_id, "baseline.json", canonical(public_checks(complete)))
            return complete

        return {"baseline": await self.task("baseline", run, self.request.task_seconds * 2 + 9)}

    async def author(self, state):
        iteration = state["iteration"]

        async def run():
            if (iteration == 0 and config.DEMO and self.request.fixture == "page_start"
                    and await self.fault("visible_only")):
                return demo_partial().model_dump()
            tools = self.context(state)
            context = {
                "report": self.request.report, "evidence": state.get("evidence", {}),
                "visible_baseline": {k: v for k, v in state["baseline"].items() if k != "hidden"},
                "prior_failure": state.get("judge", {}),
                "original_source": tools["sources"],
            }
            role = "author"
            if self.request.mode == "single":
                role = "single"
                context.update(tests=tools["tests"], symbols=tools["symbols"])
            return (await self.provider.ask(role, Proposal, context)).model_dump()

        return {"author": await self.task(f"author/{iteration}", run)}

    async def verify(self, state):
        iteration = state["iteration"]
        label = f"candidate-{iteration}"

        async def run():
            try:
                candidate, diff = apply(
                    self.source, Proposal.model_validate(state["author"]),
                    protected_paths(self.source, self.request.reproduction),
                )
            except ValueError as error:
                return {"policy_failure": str(error), "checks": {}, "regressions": [], "diff": None}
            await self.store.artifact(self.run_id, f"{label}.diff", diff)
            if await self.fault("after_artifact"):
                os._exit(72)
            argv_checks = checks(self.source, self.request.reproduction)
            names = [*argv_checks, *(["hidden"] if self.hidden_hash else [])]
            # Batches bound both sandbox processes and the time spent waiting for a slot.
            results = []
            for index in range(0, len(names), 3):
                results.extend(await joined(*(
                    self.check(label, name, candidate) for name in names[index:index + 3]
                )))
            observed = dict(zip(names, results, strict=True))
            regressions = []
            suppressed = []
            for name, result in observed.items():
                before = state["baseline"][name]
                if result["status"] in {"pass", "fail"} and set(before["executed_cases"]) - set(result["executed_cases"]):
                    suppressed.append(name)
                new_failure = set(result["failed_cases"]) - set(before["failed_cases"])
                if new_failure or (before["status"] == "pass" and result["status"] == "fail"):
                    regressions.append(name)
            output = {"checks": public_checks(observed), "regressions": regressions, "diff": f"{label}.diff"}
            if suppressed:
                output["policy_failure"] = "Candidate stopped executing baseline tests: " + ", ".join(suppressed)
            await self.store.artifact(self.run_id, f"{label}.json", canonical(output))
            return output

        return {"verify": await self.task(f"verify/{iteration}", run, self.request.task_seconds * 3 + 18)}

    async def judge(self, state):
        async def run():
            name = f"judgment-{state['iteration']}.json"
            saved = await self.store.one(
                """SELECT b.body FROM pp_artifacts a JOIN pp_blobs b ON b.hash=a.hash
                   WHERE a.run_id=%s AND a.name=%s""", (self.run_id, name),
            )
            if saved:
                return json.loads(saved["body"])
            verification = state["verify"]
            observed = verification["checks"]
            visible = {key: value for key, value in observed.items() if key != "hidden"}
            failures = [name for name, result in observed.items() if result["status"] == "fail"]
            baseline = state["baseline"]
            reproduced = issue_observed(baseline, observed)
            policy_failure = verification.get("policy_failure")
            if policy_failure:
                verdict = {"outcome": "fail", "reason": policy_failure, "claimed": False, "repairable": True}
                await self.store.artifact(self.run_id, name, canonical(verdict))
                return verdict
            advice = await self.provider.ask("judge", Verdict, {
                "report": self.request.report, "diagnosis": state["author"]["diagnosis"],
                "edits": state["author"]["edits"], "checks": visible,
                "issue_observed": reproduced, "evidence": state.get("evidence", {}),
            })
            outcome, reason, repairable = decide(verification, baseline, advice.approve, advice.reason)
            verdict = {
                "outcome": outcome, "reason": reason, "claimed": advice.approve, "repairable": repairable,
                "visible_checks": visible, "independent_check_failed": "hidden" in failures,
            }
            await self.store.artifact(self.run_id, name, canonical(verdict))
            return verdict

        return {"judge": await self.task(f"judge/{state['iteration']}", run)}

    @staticmethod
    def next_step(state):
        return "repair" if state["judge"]["repairable"] and state["iteration"] < 2 else "end"

    async def repair(self, state):
        iteration = state["iteration"] + 1
        await self.task(f"repair/{iteration}", lambda: increment(iteration))
        return {"iteration": iteration}


def public_checks(results):
    return {
        key: {k: v for k, v in check.items() if key != "hidden" or k in {"status", "seconds"}}
        for key, check in results.items()
    }


async def increment(value):
    return value


async def joined(*operations):
    tasks = [asyncio.create_task(operation) for operation in operations]
    try:
        return await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise


def demo_partial():
    return Proposal(
        diagnosis="The first page needs to start at index zero.",
        rationale="Special-case the first page.",
        edits=[{"path": "subject.py", "before": "page * size", "after": "0 if page == 1 else page * size"}],
    )
