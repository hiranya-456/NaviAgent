import asyncio, json, sys, uuid

# Playwright needs this event loop on Windows
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from agent import run_agent

app = FastAPI(title="NaviAgent API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

TASKS = {}  # task_id -> {"queue", "stop", "confirms", "runner"}


class TaskIn(BaseModel):
    task: str


class ConfirmIn(BaseModel):
    confirm_id: str
    approved: bool


def translate(ev):
    """Convert agent.py events into the API contract events."""
    t = ev.get("type")
    if t == "screenshot":
        return [{"type": "screenshot", "step": ev["step"], "image": ev["image"]}]
    if t == "log":
        level = ev.get("level")
        if level == "data":
            return [{"type": "result", "data": ev.get("message")}]
        action, _, detail = str(ev.get("message", "")).partition(": ")
        return [{
            "type": "step",
            "step": ev.get("step"),
            "action": action,
            "detail": detail or action,
            "status": "failed" if level == "error" else "success",
        }]
    if t == "done":
        return [
            {"type": "result", "data": ev.get("result", "")},
            {"type": "done", "summary": str(ev.get("result", ""))},
        ]
    if t == "stopped":
        return [{"type": "done", "summary": "Stopped by user."}]
    if t == "error":
        return [{"type": "error", "message": ev.get("message", "Unknown error")}]
    return []


async def run_task(task_id, text):
    s = TASKS[task_id]
    q = s["queue"]

    async def emit(ev):
        for out in translate(ev):
            await q.put(out)

    async def confirm(question):
        cid = uuid.uuid4().hex[:8]
        fut = asyncio.get_running_loop().create_future()
        s["confirms"][cid] = fut
        await q.put({"type": "confirm_required", "confirm_id": cid, "message": question})
        try:
            return await fut
        finally:
            s["confirms"].pop(cid, None)

    try:
        await run_agent(text, emit, confirm, s["stop"])
    except Exception as e:
        await q.put({"type": "error", "message": f"Agent crashed: {e}"})
    finally:
        await q.put(None)  # tells the stream to close


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/api/tasks")
async def create_task(body: TaskIn):
    if not body.task.strip():
        raise HTTPException(400, "Task is empty")
    task_id = uuid.uuid4().hex[:12]
    TASKS[task_id] = {
        "queue": asyncio.Queue(),
        "stop": asyncio.Event(),
        "confirms": {},
        "runner": None,
    }
    TASKS[task_id]["runner"] = asyncio.create_task(run_task(task_id, body.task))
    return {"task_id": task_id}


@app.get("/api/tasks/{task_id}/events")
async def events(task_id: str):
    s = TASKS.get(task_id)
    if not s:
        raise HTTPException(404, "Task not found")

    async def stream():
        while True:
            try:
                ev = await asyncio.wait_for(s["queue"].get(), timeout=15)
            except asyncio.TimeoutError:
                yield ": keepalive\n\n"
                continue
            if ev is None:
                break
            yield f"data: {json.dumps(ev)}\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/tasks/{task_id}/confirm")
async def confirm_task(task_id: str, body: ConfirmIn):
    s = TASKS.get(task_id)
    if not s:
        raise HTTPException(404, "Task not found")
    fut = s["confirms"].get(body.confirm_id)
    if not fut or fut.done():
        raise HTTPException(404, "Confirmation not found")
    fut.set_result(body.approved)
    return {"ok": True}


@app.post("/api/tasks/{task_id}/stop")
async def stop_task(task_id: str):
    s = TASKS.get(task_id)
    if not s:
        raise HTTPException(404, "Task not found")
    s["stop"].set()
    for fut in s["confirms"].values():  # release any waiting confirmation
        if not fut.done():
            fut.set_result(False)
    return {"ok": True}