"""Single process, single simulation clock shared by all corridor clients."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from time import monotonic
from typing import Literal

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict

from queuesense.core.state import Phase
from queuesense.simulation.live_corridor import (
    DT,
    LiveCorridorEngine,
    Mode,
    Scenario,
    Weather,
)

from .cctv import CameraReplay

ROOT = Path(__file__).resolve().parents[3]
DATABASE = ROOT / "results/raw/live_corridor.db"


class Control(BaseModel):
    model_config = ConfigDict(extra="forbid")
    view: Literal["single", "split"] | None = None
    mode: Mode | None = None
    scenario: Scenario | None = None
    weather: Weather | None = None
    paused: bool | None = None
    reset: bool = False
    ambulance: bool = False
    broken_bus: bool | None = None
    camera_lost: bool | None = None
    seed: int | None = None


class Override(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["FORCE_PHASE", "ALL_RED_HOLD", "RELEASE_TO_AUTO"]
    junction_id: Literal["J1", "J2"] | None = None
    phase: Literal["NS_GREEN", "EW_GREEN"] | None = None


WARMUP_SECONDS = {"normal": 6, "peak_rush": 28, "exit_blocked": 25}


class DualCorridorManager:
    """Keep both policies warm so changing the view never resets demand."""

    def __init__(self, mode="queuesense_v2", **options):
        self.shutdown = asyncio.Event()
        self.camera = CameraReplay(ROOT / "data/cctv_feeds/fixed_cctv_intersection.mp4")
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="uvh26")
        self.pending_frame = None
        self.clients = {}
        self.engines = {}
        try:
            self.reset(mode, **options)
        except Exception:
            self.close()
            raise

    def reset(self, mode, **options):
        # Camera processes are stateless. Reuse healthy transports across resets
        # while rebuilding the ROI, incident log handle, agents and watchdogs.
        for queue in self.clients:
            if queue.full():
                queue.get_nowait()
        self.mode = mode
        for m in ("normal_fixed", "queuesense_v2"):
            old = self.engines.get(m)
            transport = None
            if old:
                if old.supervisor.worker and not old.supervisor.failures:
                    transport, old.supervisor = old.supervisor, None
                old.close()
            self.engines[m] = LiveCorridorEngine(
                m,
                **options,
                # The surge arrives during a light cross-street green for both policies.
                initial_phase=Phase.NS_GREEN
                if options.get("scenario") == "peak_rush"
                else None,
                supervised=True,
                cold_start=old is None and not options,
                transport=transport,
                db_path=DATABASE if m == mode else ":memory:",
            )

            seconds = WARMUP_SECONDS.get(self.engines[m].scenario, 3)
            for _ in range(round(seconds / DT)):
                self.engines[m].step()

    @property
    def engine(self):
        return self.engines[self.mode]

    def snapshot(self, split=False):
        if split:
            # Passenger-car equivalents at idle. SUMO emissionsMap HBEFA3/PC_G_EU4,
            # v=a=slope=0, volumetric fuel (ml/s) and CO2 converted from mg/s to g/s.
            saved = (
                self.engines["normal_fixed"].total_wait
                - self.engines["queuesense_v2"].total_wait
            )
            return {
                "fuel_saved_ml": round(saved * 1.12833, 3),
                "co2_saved_g": round(saved * 2.62472, 3),
                "left": self.engines["normal_fixed"].snapshot(),
                "right": self.engines["queuesense_v2"].snapshot(),
                "mode": self.mode,
            }
        return self.engine.snapshot()

    def close(self):
        self.shutdown.set()
        for queue in self.clients:
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(None)
        self.pool.shutdown(wait=False, cancel_futures=True)
        for engine in self.engines.values():
            engine.close()
        self.pool.shutdown()
        self.camera.close()

    def step(self):
        for engine in self.engines.values():
            supervisor = engine.supervisor
            if supervisor.failures and (
                engine.paused or engine.receipts["J1"].watchdog_fallback
            ):
                engine.poll_camera()
                if engine.camera_ok:
                    engine.watches["J1"].observe_health(True)
            engine.step()

    async def run(self):
        loop = asyncio.get_running_loop()
        deadline = loop.time()
        while not self.shutdown.is_set():
            self.step()
            frames = {
                split: json.dumps(self.snapshot(split), separators=(",", ":"))
                for split in set(self.clients.values())
            }
            for queue, split in self.clients.items():
                if queue.full():
                    queue.get_nowait()
                queue.put_nowait(frames[split])
            deadline = max(deadline + DT, loop.time())
            await asyncio.sleep(deadline - loop.time())


@asynccontextmanager
async def lifespan(app):
    stream = app.state.stream = DualCorridorManager()
    task = asyncio.create_task(stream.run())
    try:
        yield
    finally:
        stream.shutdown.set()
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        stream.close()


app = FastAPI(lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"http://(localhost|127\.0\.0\.1):\d+",
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/api/state")
async def state():
    return app.state.stream.engine.snapshot()


@app.post("/api/control")
async def control(change: Control):
    stream = app.state.stream
    e = stream.engine
    options = {
        k: getattr(change, k) if getattr(change, k) is not None else getattr(e, k)
        for k in ("mode", "scenario", "seed", "weather", "paused")
    }
    paused = options.pop("paused")
    if (e.stopped or e.restoring) and (
        change.reset or any(options[k] != getattr(e, k) for k in ("scenario", "seed"))
    ):
        raise HTTPException(409, "Restore smart control before resetting the corridor")
    if change.reset or any(options[k] != getattr(e, k) for k in ("scenario", "seed")):
        stream.reset(**options)
    stream.mode = options["mode"]
    for engine in stream.engines.values():
        engine.paused = paused
        refresh = engine.weather != options["weather"]
        engine.weather = options["weather"]
        if change.camera_lost is not None:
            engine.camera_lost = change.camera_lost
            refresh = True
        if change.broken_bus is not None:
            engine.set_bus(change.broken_bus)
            refresh = True
        if change.ambulance:
            engine.dispatch()
            refresh = True
        if refresh:
            engine._decide()
    return stream.snapshot(change.view == "split")


@app.post("/api/fault/system-stop")
async def stop():
    for engine in app.state.stream.engines.values():
        engine.set_stop(True)
    return await state()


@app.post("/api/fault/system-restore")
async def restore():
    stream = app.state.stream
    if not stream.engine.flash_logged or not stream.engines["queuesense_v2"].flash_logged:
        raise HTTPException(409, "Wait for flashing amber before restoring")
    for engine in stream.engines.values():
        if engine.flash_logged:
            engine.set_stop(False)
        elif engine.stopped:
            engine.restore_pending = True
    stream.mode = "queuesense_v2"
    return await state()


@app.post("/api/fault/vision-crash")
async def crash():
    e = app.state.stream.engine
    worker = e.supervisor.worker
    if worker is None or not e.camera_ok:
        raise HTTPException(409, "No active camera worker")
    e.crash_vision()
    return await state()


@app.post("/api/police-override")
async def override(command: Override):
    e = app.state.stream.engine
    try:
        e.coordinator.override(
            command.action,
            e.time,
            command.junction_id,
            Phase(command.phase) if command.phase else None,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return await state()


@app.get("/api/benchmarks")
async def benchmarks(include_costs: bool = False):
    evidence = {
        p.stem: json.loads(p.read_text(encoding="utf8"))
        for p in sorted((ROOT / "results/v2_verified").glob("*.json"))
    }
    if include_costs:
        evidence["bom"] = json.loads((ROOT / "configs/bom.json").read_text())
    return evidence


@app.get("/api/cctv/frame")
async def frame():
    stream = app.state.stream
    loop = asyncio.get_running_loop()
    # Single-flight inference across viewers. Prefetch one frame while the last
    # JPEG is in transit and discard it if the PiP was closed in the meantime.
    pending = stream.pending_frame
    if pending is None or (pending.done() and monotonic() - stream.camera.started > 1):
        pending = stream.pending_frame = loop.run_in_executor(
            stream.pool, stream.camera.read
        )
    try:
        result = await asyncio.shield(pending)
    except (OSError, ImportError, ValueError, RuntimeError) as exc:
        stream.pending_frame = None
        raise HTTPException(503, "Camera or detector unavailable") from exc
    if stream.pending_frame is pending and not stream.shutdown.is_set():
        stream.pending_frame = loop.run_in_executor(stream.pool, stream.camera.read)
    return result


@app.get("/api/incidents")
async def incidents():
    return app.state.stream.engine.incidents.current()


@app.websocket("/ws/corridor")
async def corridor(socket: WebSocket, view: Literal["single", "split"] = "single"):
    await socket.accept()
    stream = app.state.stream
    queue = asyncio.Queue(maxsize=1)
    stream.clients[queue] = view == "split"
    try:
        while not stream.shutdown.is_set():
            payload = await queue.get()
            if payload is None:
                break
            await socket.send_text(payload)
    except WebSocketDisconnect:
        pass
    finally:
        stream.clients.pop(queue, None)


DIST = ROOT / "frontend" / "dist"
if (DIST / "index.html").is_file():

    @app.api_route("/", methods=["GET", "HEAD"])
    async def index():
        return FileResponse(DIST / "index.html", headers={"X-QueueSense": "live"})

    app.mount("/", StaticFiles(directory=DIST, html=True), name="frontend")
