import asyncio
import logging
import os
import signal
from datetime import datetime, timezone

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from . import config
from .agents import Permanent, Transient
from .pipeline import Pipeline
from .store import Store, canonical

LOG = logging.getLogger("patchpilot")


async def run_graph(store, run_id, graph):
    settings = {"configurable": {"thread_id": str(run_id)}, "recursion_limit": 40}
    checkpoint = await graph.aget_state(settings)
    checkpoint_id = checkpoint.config["configurable"].get("checkpoint_id")
    if checkpoint_id:
        await store.event(run_id, "checkpoint_resumed", checkpoint_id=checkpoint_id, pending=list(checkpoint.next))
    async for data in graph.astream(
        None if checkpoint_id else {"iteration": 0}, settings, stream_mode="checkpoints", durability="sync",
    ):
        checkpoint_id = data["config"]["configurable"]["checkpoint_id"]
        await store.event(run_id, "checkpoint", checkpoint_id=checkpoint_id, pending=list(data["next"]))
    return (await graph.aget_state(settings)).values


async def watch(store, run_id, stop):
    while not stop.is_set():
        row = await store.one("SELECT cancel_requested FROM pp_runs WHERE id=%s", (run_id,))
        if row["cancel_requested"]:
            return "cancel"
        try:
            await asyncio.wait_for(stop.wait(), 0.4)
        except TimeoutError:
            pass
    return "shutdown"


async def execute(store, run_id, stop):
    async with store.lease(run_id) as acquired:
        if not acquired or stop.is_set():
            return
        row = await store.start(run_id)
        if not row:
            return
        await store.event(run_id, "worker_configuration", model=config.MODEL or ("scripted" if config.DEMO else None))
        if row["cancel_requested"]:
            await store.finish(run_id, "cancelled", {})
            return
        limit = row["request"]["seconds"]
        remaining = limit - (datetime.now(timezone.utc) - row["started_at"]).total_seconds()
        if remaining <= 0:
            await store.finish(run_id, "inconclusive", {"reason": "Total run deadline elapsed"})
            return
        async with AsyncPostgresSaver.from_conn_string(config.DATABASE) as saver:
            try:
                graph = Pipeline(store, row).compile(saver)
            except ValueError:
                await store.finish(run_id, "inconclusive", {"reason": "Persisted run input is invalid"})
                return
            work = asyncio.create_task(run_graph(store, run_id, graph))
            monitor = asyncio.create_task(watch(store, run_id, stop))
            try:
                done, _ = await asyncio.wait({work, monitor}, timeout=remaining, return_when=asyncio.FIRST_COMPLETED)
                if monitor in done:
                    reason = monitor.result()
                    work.cancel()
                    await asyncio.gather(work, return_exceptions=True)
                    if reason == "shutdown":
                        await store.event(run_id, "worker_interrupted", reason="graceful shutdown")
                    else:
                        await store.finish(run_id, "cancelled", {})
                elif work not in done:
                    work.cancel()
                    await asyncio.gather(work, return_exceptions=True)
                    await store.finish(run_id, "inconclusive", {"reason": "Total run deadline elapsed"})
                else:
                    state = work.result()
                    verdict = state["judge"]
                    result = {
                        **verdict, "verification": state["verify"],
                        "diagnosis": state["author"]["diagnosis"], "rationale": state["author"]["rationale"],
                        "evidence": state.get("evidence", {}), "repairs": state["iteration"],
                    }
                    await store.artifact(run_id, "result.json", canonical(result))
                    await store.finish(run_id, verdict["outcome"], result)
            except (Permanent, Transient, ValueError) as error:
                saved = await graph.aget_state({"configurable": {"thread_id": str(run_id)}})
                verification = saved.values.get("verify", {})
                failed = verification.get("policy_failure") or any(
                    item["status"] == "fail" for item in verification.get("checks", {}).values()
                )
                await store.finish(run_id, "fail" if failed else "inconclusive", {
                    "reason": str(error), "verification": verification,
                    "evidence": saved.values.get("evidence", {}),
                })
            except Exception as error:
                LOG.exception("Worker paused run %s", run_id)
                async with store.pool.connection() as conn:
                    updated = await conn.execute(
                        "UPDATE pp_runs SET status='paused' WHERE id=%s AND status='running' AND NOT cancel_requested",
                        (run_id,),
                    )
                    if updated.rowcount:
                        await store._event(conn, run_id, "worker_paused", {"error": type(error).__name__})
                state = await store.one("SELECT cancel_requested FROM pp_runs WHERE id=%s", (run_id,))
                if state["cancel_requested"]:
                    await store.finish(run_id, "cancelled", {})
            finally:
                for task in (monitor, work):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(monitor, work, return_exceptions=True)


async def serve():
    provider = TracerProvider(resource=Resource.create({"service.name": "patchpilot-worker"}))
    if os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))
    active = {}
    try:
        async with Store().open() as store:
            async with store.pool.connection() as conn:
                await conn.execute("SELECT pg_advisory_xact_lock(41827141)")
                async with AsyncPostgresSaver.from_conn_string(config.DATABASE) as saver:
                    await saver.setup()
            while not stop.is_set():
                for run_id, task in list(active.items()):
                    if task.done():
                        try:
                            task.result()
                        except Exception:
                            LOG.exception("Run %s lost its worker lease", run_id)
                        del active[run_id]
                free = config.WORKERS - len(active)
                if free:
                    rows = await store.all(
                        """SELECT id FROM pp_runs WHERE status IN ('queued','running')
                           AND id <> ALL(%s::uuid[]) ORDER BY started_at NULLS LAST,created_at LIMIT %s""",
                        (list(active), free),
                    )
                    for row in rows:
                        run_id = row["id"]
                        active[run_id] = asyncio.create_task(execute(store, run_id, stop))
                try:
                    await asyncio.wait_for(stop.wait(), 0.35)
                except TimeoutError:
                    pass
            await asyncio.gather(*active.values(), return_exceptions=True)
    finally:
        provider.shutdown()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(serve())
