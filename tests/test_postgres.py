import asyncio
import os
import uuid
from importlib.metadata import version
from typing import TypedDict

import pytest
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy
from psycopg.errors import RaiseException

from patchpilot.store import Store

DSN = os.getenv("PATCHPILOT_TEST_DATABASE")
pytestmark = [pytest.mark.integration, pytest.mark.skipif(not DSN, reason="set PATCHPILOT_TEST_DATABASE")]


class BranchState(TypedDict, total=False):
    seed: int
    good: int
    bad: int
    total: int


class Retryable(Exception):
    pass


async def test_parallel_pending_writes_native_retry_resume_and_explicit_replay():
    assert version("langgraph") == "0.6.7"
    assert version("langgraph-checkpoint-postgres") == "2.0.23"
    thread = {"configurable": {"thread_id": str(uuid.uuid4())}}
    first_branch_started = asyncio.Event()
    second_branch_started = asyncio.Event()
    calls = {"good": 0, "bad": 0, "join": 0}
    failing = True

    async def good(state):
        calls["good"] += 1
        first_branch_started.set()
        await asyncio.wait_for(second_branch_started.wait(), 2)
        return {"good": 4}

    async def bad(state):
        calls["bad"] += 1
        second_branch_started.set()
        await asyncio.wait_for(first_branch_started.wait(), 2)
        if failing:
            raise Retryable("branch deliberately unavailable")
        return {"bad": 6}

    async def join(state):
        calls["join"] += 1
        return {"total": state["good"] + state["bad"]}

    def graph(saver):
        builder = StateGraph(BranchState)
        builder.add_node("left", good)
        builder.add_node("right", bad, retry_policy=RetryPolicy(
            retry_on=Retryable, initial_interval=0.15, max_attempts=2, jitter=False,
        ))
        builder.add_node("combine", join)
        builder.add_edge(START, "left")
        builder.add_edge(START, "right")
        builder.add_edge(["left", "right"], "combine")
        builder.add_edge("combine", END)
        return builder.compile(checkpointer=saver)

    async with AsyncPostgresSaver.from_conn_string(DSN) as saver:
        await saver.setup()
        with pytest.raises(Retryable):
            await graph(saver).ainvoke({"seed": 0}, thread, durability="sync")
        assert calls == {"good": 1, "bad": 2, "join": 0}
        saved = await saver.aget_tuple(thread)
        assert any(channel == "good" and value == 4 for _, channel, value in saved.pending_writes)
        historical = saved.config

    failing = False
    async with AsyncPostgresSaver.from_conn_string(DSN) as saver:
        resumed = await graph(saver).ainvoke(None, thread, durability="sync")
        assert resumed == {"seed": 0, "good": 4, "bad": 6, "total": 10}
        assert calls == {"good": 1, "bad": 3, "join": 1}
        replayed = await graph(saver).ainvoke(None, historical, durability="sync")
        assert replayed == resumed
        assert calls == {"good": 2, "bad": 4, "join": 2}


async def test_permanent_exception_is_not_retried():
    calls = 0

    async def permanent(state):
        nonlocal calls
        calls += 1
        raise ValueError("permanent")

    builder = StateGraph(BranchState)
    builder.add_node("work", permanent, retry_policy=RetryPolicy(retry_on=Retryable, max_attempts=3))
    builder.add_edge(START, "work")
    async with AsyncPostgresSaver.from_conn_string(DSN) as saver:
        await saver.setup()
        graph = builder.compile(checkpointer=saver)
        with pytest.raises(ValueError, match="permanent"):
            await graph.ainvoke({"seed": 0}, {"configurable": {"thread_id": str(uuid.uuid4())}}, durability="sync")
    assert calls == 1


async def test_run_leases_event_order_and_artifact_idempotence():
    async with Store(DSN).open() as store:
        key = str(uuid.uuid4())
        request = {"mode": "parallel"}
        run_id = await store.submit(key, request, {"module.py": "example"}, None)
        assert await store.submit(key, request, {"module.py": "later snapshot"}, None) == run_id
        with pytest.raises(ValueError):
            await store.submit(key, {"mode": "sequential"}, {}, None)
        async with store.lease(run_id) as first:
            assert first
            async with store.lease(run_id) as second:
                assert not second
        async with store.lease(run_id) as next_owner:
            assert next_owner
            hashes = await asyncio.gather(*(store.artifact(run_id, "candidate.diff", "same") for _ in range(4)))
            assert len(set(hashes)) == 1
            with pytest.raises(RuntimeError, match="collision"):
                await store.artifact(run_id, "candidate.diff", "different")
        await asyncio.gather(*(store.event(run_id, "test", n=n) for n in range(8)))
        events = await store.all("SELECT seq,kind FROM pp_events WHERE run_id=%s ORDER BY seq", (run_id,))
        assert [event["seq"] for event in events] == list(range(1, 11))
        assert sum(event["kind"] == "artifact_written" for event in events) == 1
        with pytest.raises(RaiseException, match="append-only"):
            await store.one("DELETE FROM pp_events WHERE run_id=%s RETURNING seq", (run_id,))
        await store.cancel(run_id)
