"""FastAPI app: the endpoints of src/data/api/ApiDataSource.ts, plus the built UI.

    GET  /api/mode                 { mode }
    POST /api/mode { mode }        { mode }, once the yellow + all-red clearance is done
    GET  /api/modes                { ppo, lqf, round_robin }: modes the live loop can run
    GET  /api/status               DeviceStatus
    GET  /api/mode/history         ModeChange[] (newest first)
    GET  /api/metrics?range=clip|session   Metrics
    POST /api/pause, /api/resume   hold / release the live loop (clip, model, signal timers); live state
    POST /api/reset                restart the model and the clips from 0:00 (fresh pipeline, same mode)
    GET  /api/live                 clip time, loop, paused, rates, errors (the LIVE readout, run_live checks)
    GET  /api/info                 run description (model, cadence, cycle) from the live engine
    GET  /api/system               device, CPU, temperature, memory, model speed and a log (Live proof)
    GET  /api/live/evidence        { observed: ObservedMetrics, series } for this clip loop
    WS   /ws/decisions             hello, then Decision objects; clock / mode / series / loop / paused
                                   messages carry a `type` field (a Decision never has one)

When dist/ exists (npm run build) the UI is served at its base path with the clips from
videos/, so one origin serves page, data, video and API.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from bridge_common import UI_ROOT
from server.live import MODES, LiveEngine
from server.system import _lan_ip, run_info, system_info

UI_BASE = "/Smart-Traffic-UI/"   # vite.config.ts BASE
NO_DEVICE = "no signal hardware is connected: the signals exist only in the UI"


class ModeBody(BaseModel):
    mode: str


def create_app(engine: LiveEngine, *, dist: Path | None = UI_ROOT / "dist", videos: Path | None = UI_ROOT / "videos",
               manage_engine: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if manage_engine:
            engine.start()
        yield
        if manage_engine:
            engine.stop()

    app = FastAPI(title="Smart Traffic live backend", lifespan=lifespan)
    app.state.engine = engine

    @app.get("/api/mode")
    def get_mode() -> dict:
        return {"mode": engine.live()["mode"]}

    @app.post("/api/mode")
    async def set_mode(body: ModeBody) -> dict:
        if body.mode not in MODES:
            raise HTTPException(400, f"unknown mode {body.mode!r} (have {', '.join(MODES)})")
        try:
            return {"mode": await run_in_threadpool(engine.request_mode, body.mode)}
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except TimeoutError as exc:
            raise HTTPException(504, str(exc)) from exc

    @app.get("/api/modes")
    def get_modes() -> dict:
        return dict(engine.available)

    @app.get("/api/status")
    def get_status() -> dict:
        live = engine.live()
        history = engine.history
        last = next((h for h in history if h.get("from")), None)
        status = {
            "piOnline": live["state"] in ("starting", "running"),
            "ip": _lan_ip() or "IP unknown",
            "esp32": False,
            "cameras": len(engine.cfg["source_videos"]),
            "camerasLabel": f"{len(engine.cfg['source_videos'])} cameras + 1 empty input (T-junction)",
            "placeholder": False,
            "failsafe": {"active": False, "applicable": False, "reason": NO_DEVICE},
        }
        if last:
            status["lastSwitch"] = {"at": last["at"], "from": last["from"], "to": last["to"]}
        return status

    @app.get("/api/mode/history")
    def get_history() -> list:
        return list(engine.history)

    @app.get("/api/metrics")
    def get_metrics(range: str = Query("clip", pattern="^(clip|session)$")) -> dict:  # noqa: A002
        return engine.metrics(range)

    @app.post("/api/pause")
    async def pause() -> dict:
        try:
            return await run_in_threadpool(engine.pause)
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except TimeoutError as exc:
            raise HTTPException(504, str(exc)) from exc

    @app.post("/api/resume")
    async def resume() -> dict:
        try:
            return await run_in_threadpool(engine.resume)
        except TimeoutError as exc:
            raise HTTPException(504, str(exc)) from exc

    @app.post("/api/reset")
    async def reset() -> dict:
        try:
            return await run_in_threadpool(engine.reset)
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except TimeoutError as exc:
            raise HTTPException(504, str(exc)) from exc

    @app.get("/api/live")
    def get_live() -> dict:
        return engine.live()

    @app.get("/api/info")
    def get_info() -> dict:
        return run_info(engine)

    @app.get("/api/system")
    def get_system() -> dict:
        return system_info(engine)

    @app.get("/api/live/evidence")
    def get_live_evidence() -> dict:
        return {"observed": engine.observed(), "series": engine.series_snapshot()}

    @app.websocket("/ws/decisions")
    async def ws_decisions(ws: WebSocket) -> None:
        await ws.accept()
        q, first = engine.subscribe()
        try:
            for msg in first:
                await ws.send_json(msg)
            while True:
                msg = await q.get()
                await ws.send_json(msg)
        except (WebSocketDisconnect, RuntimeError, asyncio.CancelledError):
            pass
        finally:
            engine.unsubscribe(q)

    if dist is not None and (dist / "index.html").is_file():
        if videos is not None and videos.is_dir():
            app.mount(f"{UI_BASE}videos", StaticFiles(directory=videos), name="videos")
        app.mount(f"{UI_BASE}assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/")
        @app.get(UI_BASE.rstrip("/"))
        def root() -> RedirectResponse:
            return RedirectResponse(UI_BASE)

        @app.get(UI_BASE + "{path:path}")
        def ui(path: str) -> FileResponse:
            # Real files (data/, favicon, ...) as they are; any other path is a client route.
            target = (dist / path).resolve()
            if path and target.is_file() and dist.resolve() in target.parents:
                return FileResponse(target)
            return FileResponse(dist / "index.html")

    return app
