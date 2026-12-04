import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import PlainTextResponse, StreamingResponse

from . import config
from .models import RunInput
from .repository import snapshot
from .sandbox import checks
from .store import Store, canonical


@asynccontextmanager
async def lifespan(app):
    async with Store().open() as store:
        app.state.store = store
        yield


app = FastAPI(title="PatchPilot", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver", "[::1]"])


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/runs", status_code=202)
async def submit(
    submission: RunInput,
    request: Request,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
):
    require_local_write(request)
    store = request.app.state.store
    body = submission.model_dump(mode="json")
    previous = await store.one(
        "SELECT id,request FROM pp_runs WHERE submission_key=%s", (idempotency_key,),
    )
    if previous:
        if previous["request"] != body:
            raise HTTPException(409, "idempotency key already used with different input")
        return {"id": previous["id"]}
    if submission.faults and not config.FAULTS:
        raise HTTPException(422, "fault injection is disabled")
    try:
        source, checksum = await asyncio.to_thread(prepare, submission)
    except (ValueError, OSError) as error:
        raise HTTPException(422, str(error)) from error
    try:
        run_id = await store.submit(idempotency_key, body, source, checksum)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    return {"id": run_id}


def prepare(submission):
    repo = (config.REPOS / submission.repository).resolve()
    hidden = (config.BENCHMARK / "hidden").resolve()
    if repo.is_relative_to(hidden) or hidden.is_relative_to(repo):
        raise ValueError("repository overlaps the independent test directory")
    checksum = None
    if submission.fixture:
        expected = (config.BENCHMARK / "repos" / submission.fixture).resolve()
        if repo != expected:
            raise ValueError("fixture does not match the selected repository")
        manifest = json.loads((config.BENCHMARK / "manifest.json").read_text(encoding="utf-8"))
        entry = next((item for item in manifest if item["id"] == submission.fixture), None)
        if entry is None:
            raise ValueError("unknown fixture")
        checksum = entry["hidden_sha256"]
    source = snapshot(config.REPOS, submission.repository)
    checks(source, submission.reproduction)
    return source, checksum


async def lookup(store, run_id):
    row = await store.one(
        """SELECT id,request,status,seq,cancel_requested,created_at,started_at,finished_at,result,
                  budget_used,input_tokens,output_tokens,source_hash FROM pp_runs WHERE id=%s""", (run_id,),
    )
    if not row:
        raise HTTPException(404, "run not found")
    return row


@app.get("/runs")
async def runs(request: Request):
    return await request.app.state.store.all(
        """SELECT id,status,created_at,request->>'report' AS report,request->>'mode' AS mode
           FROM pp_runs ORDER BY created_at DESC LIMIT 100"""
    )


@app.get("/runs/{run_id}")
async def status(run_id: uuid.UUID, request: Request):
    store = request.app.state.store
    row = await lookup(store, run_id)
    row["tasks"], row["artifacts"], table = await asyncio.gather(
        store.all("SELECT id,status,attempts FROM pp_tasks WHERE run_id=%s ORDER BY id", (run_id,)),
        store.all("SELECT name,hash FROM pp_artifacts WHERE run_id=%s ORDER BY name", (run_id,)),
        store.one("SELECT to_regclass('checkpoints') AS present"),
    )
    row["checkpoint_id"] = None
    if table["present"]:
        checkpoint = await store.one(
            """SELECT checkpoint_id FROM checkpoints WHERE thread_id=%s AND checkpoint_ns=''
               ORDER BY checkpoint_id DESC LIMIT 1""", (str(run_id),),
        )
        if checkpoint:
            row["checkpoint_id"] = checkpoint["checkpoint_id"]
    return row


def require_local_write(request):
    if "origin" in request.headers and request.headers["origin"] not in {
        f"http://{request.headers.get('host')}", f"https://{request.headers.get('host')}",
        "http://localhost:5173", "http://127.0.0.1:5173",
    }:
        raise HTTPException(403, "use the local dashboard origin")
    if request.headers.get("x-patchpilot-action") != "1":
        raise HTTPException(400, "X-PatchPilot-Action: 1 is required")


@app.post("/runs/{run_id}/cancel", status_code=202)
async def cancel(run_id: uuid.UUID, request: Request):
    require_local_write(request)
    store = request.app.state.store
    await lookup(store, run_id)
    await store.cancel(run_id)
    return await lookup(store, run_id)


@app.post("/runs/{run_id}/resume", status_code=202)
async def resume(run_id: uuid.UUID, request: Request):
    require_local_write(request)
    store = request.app.state.store
    row = await lookup(store, run_id)
    if row["status"] not in {"queued", "running", "paused"} or row["cancel_requested"]:
        raise HTTPException(409, "run is terminal or cancelling")
    async with store.pool.connection() as conn:
        updated = await conn.execute(
            "UPDATE pp_runs SET status='queued' WHERE id=%s AND status='paused' AND NOT cancel_requested", (run_id,),
        )
        if updated.rowcount:
            await store._event(conn, run_id, "resume_requested", {})
    return await lookup(store, run_id)


@app.get("/runs/{run_id}/events")
async def events(
    run_id: uuid.UUID, request: Request, after: int = 0,
    last_event_id: Annotated[str | None, Header()] = None,
):
    store = request.app.state.store
    await lookup(store, run_id)
    try:
        cursor = max(0, after, int(last_event_id or 0))
    except ValueError as error:
        raise HTTPException(400, "invalid event cursor") from error
    if cursor > 2**63 - 1:
        raise HTTPException(400, "invalid event cursor")

    async def stream():
        nonlocal cursor
        while not await request.is_disconnected():
            rows = await store.all(
                "SELECT seq,kind,data,at FROM pp_events WHERE run_id=%s AND seq>%s ORDER BY seq LIMIT 200",
                (run_id, cursor),
            )
            for row in rows:
                cursor = row["seq"]
                payload = {**row, "at": row["at"].isoformat()}
                yield f"id: {cursor}\ndata: {canonical(payload)}\n\n"
            if not rows:
                yield ": heartbeat\n\n"
                await asyncio.sleep(0.8)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/runs/{run_id}/artifacts/{name}", response_class=PlainTextResponse)
async def artifact(run_id: uuid.UUID, name: str, request: Request):
    blob = await request.app.state.store.one(
        """SELECT b.body,b.hash FROM pp_artifacts a JOIN pp_blobs b ON b.hash=a.hash
           WHERE a.run_id=%s AND a.name=%s""", (run_id, name),
    )
    if not blob:
        raise HTTPException(404, "artifact not found")
    return PlainTextResponse(blob["body"], headers={"ETag": '"' + blob["hash"] + '"', "X-Content-Type-Options": "nosniff"})
