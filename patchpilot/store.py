import hashlib
import json
import uuid
from contextlib import asynccontextmanager

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from .config import DATABASE

DDL = """
CREATE TABLE IF NOT EXISTS pp_runs (
    id uuid PRIMARY KEY, submission_key text UNIQUE NOT NULL, request jsonb NOT NULL,
    source jsonb NOT NULL, source_hash text NOT NULL, hidden_hash text,
    status text NOT NULL DEFAULT 'queued', seq bigint NOT NULL DEFAULT 0,
    cancel_requested boolean NOT NULL DEFAULT false, budget_used integer NOT NULL DEFAULT 0,
    input_tokens integer NOT NULL DEFAULT 0, output_tokens integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(), started_at timestamptz,
    finished_at timestamptz, result jsonb
);
CREATE TABLE IF NOT EXISTS pp_events (
    run_id uuid REFERENCES pp_runs(id), seq bigint, kind text NOT NULL,
    data jsonb NOT NULL, at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(run_id, seq)
);
CREATE TABLE IF NOT EXISTS pp_tasks (
    run_id uuid REFERENCES pp_runs(id), id text, status text NOT NULL,
    attempts int NOT NULL DEFAULT 0, output jsonb,
    PRIMARY KEY(run_id, id)
);
CREATE TABLE IF NOT EXISTS pp_blobs (hash text PRIMARY KEY, body text NOT NULL);
CREATE TABLE IF NOT EXISTS pp_artifacts (
    run_id uuid REFERENCES pp_runs(id), name text, hash text REFERENCES pp_blobs(hash),
    PRIMARY KEY(run_id, name)
);
CREATE TABLE IF NOT EXISTS pp_faults (
    run_id uuid REFERENCES pp_runs(id), name text, PRIMARY KEY(run_id, name)
);
CREATE OR REPLACE FUNCTION pp_events_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'PatchPilot events are append-only'; END;
$$;
DROP TRIGGER IF EXISTS pp_events_immutable ON pp_events;
CREATE TRIGGER pp_events_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON pp_events
    FOR EACH STATEMENT EXECUTE FUNCTION pp_events_immutable();
"""


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


class Store:
    def __init__(self, dsn: str = DATABASE):
        self.pool = AsyncConnectionPool(
            dsn, open=False, min_size=1, max_size=24, kwargs={"row_factory": dict_row},
        )

    @asynccontextmanager
    async def open(self):
        async with self.pool:
            async with self.pool.connection() as conn:
                await conn.execute("SELECT pg_advisory_xact_lock(41827140)")
                await conn.execute(DDL)
            yield self

    async def one(self, sql, params=()):
        async with self.pool.connection() as conn:
            return await (await conn.execute(sql, params)).fetchone()

    async def all(self, sql, params=()):
        async with self.pool.connection() as conn:
            return await (await conn.execute(sql, params)).fetchall()

    async def _event(self, conn, run_id, kind, data):
        row = await (await conn.execute(
            "UPDATE pp_runs SET seq=seq+1 WHERE id=%s RETURNING seq", (run_id,)
        )).fetchone()
        await conn.execute(
            "INSERT INTO pp_events(run_id,seq,kind,data) VALUES (%s,%s,%s,%s)",
            (run_id, row["seq"], kind, Jsonb(data)),
        )

    async def event(self, run_id, kind, **data):
        async with self.pool.connection() as conn:
            await self._event(conn, run_id, kind, data)

    async def submit(self, key, request, source, hidden_hash):
        run_id = uuid.uuid4()
        async with self.pool.connection() as conn:
            cursor = await conn.execute(
                """INSERT INTO pp_runs(id,submission_key,request,source,source_hash,hidden_hash)
                   VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(submission_key) DO NOTHING RETURNING id""",
                (run_id, key, Jsonb(request), Jsonb(source), digest(canonical(source)), hidden_hash),
            )
            if await cursor.fetchone():
                await self._event(conn, run_id, "submitted", {"mode": request["mode"]})
                return run_id
            row = await (await conn.execute(
                "SELECT id,request FROM pp_runs WHERE submission_key=%s", (key,),
            )).fetchone()
            if row["request"] != request:
                raise ValueError("idempotency key already used with different input")
            return row["id"]

    @asynccontextmanager
    async def lease(self, run_id):
        async with self.pool.connection() as conn:
            params = (str(run_id),)
            lock = "hashtextextended(%s, 2213)"
            row = await (await conn.execute(f"SELECT pg_try_advisory_lock({lock}) AS locked", params)).fetchone()
            await conn.commit()
            try:
                yield row["locked"]
            finally:
                if row["locked"]:
                    await conn.execute(f"SELECT pg_advisory_unlock({lock})", params)

    async def start(self, run_id):
        async with self.pool.connection() as conn:
            row = await (await conn.execute(
                """UPDATE pp_runs SET status='running',started_at=coalesce(started_at,now())
                   WHERE id=%s AND status IN ('queued','running') RETURNING *""", (run_id,)
            )).fetchone()
            if row:
                await self._event(conn, run_id, "worker_started", {})
            return row

    async def finish(self, run_id, status, result):
        async with self.pool.connection() as conn:
            row = await (await conn.execute(
                """UPDATE pp_runs SET status=CASE WHEN cancel_requested THEN 'cancelled' ELSE %s END,
                   result=CASE WHEN cancel_requested THEN '{"reason":"Cancellation requested"}'::jsonb ELSE %s END,
                   finished_at=now() WHERE id=%s AND status IN ('running','queued') RETURNING status""",
                (status, Jsonb(result), run_id)
            )).fetchone()
            if row:
                await self._event(conn, run_id, "run_finished", {"status": row["status"]})

    async def cancel(self, run_id):
        async with self.pool.connection() as conn:
            row = await (await conn.execute(
                """UPDATE pp_runs SET cancel_requested=true,
                   status=CASE WHEN status IN ('queued','paused') THEN 'cancelled' ELSE status END,
                   finished_at=CASE WHEN status IN ('queued','paused') THEN now() ELSE finished_at END
                   WHERE id=%s AND status IN ('running','queued','paused') AND NOT cancel_requested RETURNING status""",
                (run_id,),
            )).fetchone()
            if row:
                await self._event(conn, run_id, "cancel_requested", {})
                if row["status"] == "cancelled":
                    await self._event(conn, run_id, "run_finished", {"status": "cancelled"})

    async def begin_task(self, run_id, task):
        async with self.pool.connection() as conn:
            row = await (await conn.execute(
                """INSERT INTO pp_tasks(run_id,id,status,attempts) VALUES (%s,%s,'running',1)
                   ON CONFLICT(run_id,id) DO UPDATE SET status='running',attempts=pp_tasks.attempts+1
                   RETURNING attempts""", (run_id, task),
            )).fetchone()
            await self._event(conn, run_id, "attempt_started", {"task": task, "attempt": row["attempts"]})
            return row["attempts"]

    async def end_task(self, run_id, task, status, output, **details):
        async with self.pool.connection() as conn:
            await conn.execute(
                "UPDATE pp_tasks SET status=%s,output=%s WHERE run_id=%s AND id=%s",
                (status, Jsonb(output), run_id, task),
            )
            await self._event(conn, run_id, "attempt_finished", {"task": task, "status": status, **details})

    async def artifact(self, run_id, name, body):
        checksum = digest(body)
        async with self.pool.connection() as conn:
            await conn.execute("INSERT INTO pp_blobs VALUES (%s,%s) ON CONFLICT DO NOTHING", (checksum, body))
            cursor = await conn.execute(
                "INSERT INTO pp_artifacts VALUES (%s,%s,%s) ON CONFLICT DO NOTHING RETURNING hash",
                (run_id, name, checksum),
            )
            if await cursor.fetchone():
                await self._event(conn, run_id, "artifact_written", {"name": name, "hash": checksum})
            else:
                row = await (await conn.execute(
                    "SELECT hash FROM pp_artifacts WHERE run_id=%s AND name=%s", (run_id, name),
                )).fetchone()
                if row["hash"] != checksum:
                    raise RuntimeError(f"immutable artifact collision: {name}")
        return checksum

    async def inject(self, run_id, name):
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "INSERT INTO pp_faults VALUES (%s,%s) ON CONFLICT DO NOTHING RETURNING name", (run_id, name)
            )
            if await cur.fetchone():
                await self._event(conn, run_id, "fault_injected", {"fault": name})
                return True
            return False

    async def reserve(self, run_id, amount, limit):
        return bool(await self.one(
            """UPDATE pp_runs SET budget_used=budget_used+%s WHERE id=%s
               AND budget_used+%s<=%s RETURNING id""", (amount, run_id, amount, limit),
        ))

    async def usage(self, run_id, reserved, input_tokens, output_tokens):
        await self.one(
            """UPDATE pp_runs SET budget_used=budget_used-%s+%s+%s,
               input_tokens=input_tokens+%s,output_tokens=output_tokens+%s WHERE id=%s RETURNING id""",
            (reserved, input_tokens, output_tokens, input_tokens, output_tokens, run_id),
        )
