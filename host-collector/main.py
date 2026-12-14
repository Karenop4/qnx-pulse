import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from models import ExportResult, WatchdogConfig
from stats_engine import StatsEngine

UDP_HOST = os.getenv("QNX_PULSE_UDP_HOST", "0.0.0.0")
UDP_PORT = int(os.getenv("QNX_PULSE_UDP_PORT", "9876"))
WINDOW_SIZE = int(os.getenv("QNX_PULSE_WINDOW_SIZE", "200"))
HISTORY_SIZE = int(os.getenv("QNX_PULSE_HISTORY_SIZE", "120"))
DEFAULT_DEADLINE_US = float(os.getenv("QNX_PULSE_DEADLINE_US", "500"))

BASE_DIR = Path(__file__).resolve().parent
ROOT_DIR = BASE_DIR.parent
DASHBOARD_DIR = ROOT_DIR / "dashboard"
SESSIONS_DIR = ROOT_DIR / "sessions"


class WebSocketHub:
    def __init__(self) -> None:
        self.clients: Set[WebSocket] = set()

    def add(self, ws: WebSocket) -> None:
        self.clients.add(ws)

    def remove(self, ws: WebSocket) -> None:
        self.clients.discard(ws)

    async def broadcast(self, message: Dict[str, Any]) -> None:
        if not self.clients:
            return
        data = json.dumps(message)
        dead: List[WebSocket] = []
        for ws in list(self.clients):
            try:
                await ws.send_text(data)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)


engine = StatsEngine(
    window_size=WINDOW_SIZE,
    history_size=HISTORY_SIZE,
    watchdog=WatchdogConfig(deadline_us=DEFAULT_DEADLINE_US),
)
ws_hub = WebSocketHub()


class UDPTelemetryProtocol(asyncio.DatagramProtocol):
    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop

    def datagram_received(self, data: bytes, addr: Tuple[str, int]) -> None:
        snapshot = engine.ingest_raw(data, remote_addr=f"{addr[0]}:{addr[1]}")
        if snapshot is not None:
            self.loop.create_task(ws_hub.broadcast(snapshot))


async def heartbeat_loop() -> None:
    while True:
        await asyncio.sleep(1.5)
        if ws_hub.clients:
            status, _ = engine.link_status()
            if status != "LIVE":
                await ws_hub.broadcast(engine.build_snapshot(include_history=False))


@asynccontextmanager
async def lifespan(_app: FastAPI):
    loop = asyncio.get_running_loop()
    transport, _protocol = await loop.create_datagram_endpoint(
        lambda: UDPTelemetryProtocol(loop),
        local_addr=(UDP_HOST, UDP_PORT),
    )
    hb_task = asyncio.create_task(heartbeat_loop())
    print(
        f"[qnx-pulse-collector] Listening UDP on {UDP_HOST}:{UDP_PORT} "
        f"(window={WINDOW_SIZE}, deadline={engine.watchdog.deadline_us} us)"
    )
    try:
        yield
    finally:
        hb_task.cancel()
        transport.close()


app = FastAPI(
    title="QNX-Pulse Telemetry Collector",
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health() -> Dict[str, Any]:
    status, last_seen_age_ms = engine.link_status()
    return {
        "status": "ok",
        "udp_bind": f"{UDP_HOST}:{UDP_PORT}",
        "uptime_s": round(time.monotonic() - engine.started_at, 1),
        "link_status": status,
        "last_seen_age_ms": last_seen_age_ms,
        "packets_received": engine.packets_received,
        "deadline_us": engine.watchdog.deadline_us,
        "deadline_misses": engine.deadline_misses,
        "ws_clients": len(ws_hub.clients),
    }


@app.get("/latest")
async def latest() -> JSONResponse:
    return JSONResponse(engine.build_snapshot(include_history=False))


@app.get("/stats")
async def stats(
    deadline_us: Optional[float] = Query(default=None, gt=0.0),
) -> Dict[str, Any]:
    if deadline_us is not None:
        cfg = engine.watchdog.model_copy(update={"deadline_us": deadline_us})
        engine.update_watchdog(cfg)
    return {
        "stats": engine.compute_stats(),
        "history": list(engine.history),
        "anomalies": [a.model_dump() for a in list(engine.anomalies)[:25]],
    }


@app.get("/watchdog")
async def get_watchdog() -> Dict[str, Any]:
    return engine.watchdog.model_dump()


@app.post("/watchdog")
async def set_watchdog(cfg: WatchdogConfig) -> Dict[str, Any]:
    updated = engine.update_watchdog(cfg)
    await ws_hub.broadcast(engine.build_snapshot(include_history=False))
    return updated.model_dump()


@app.get("/anomalies")
async def get_anomalies(limit: int = Query(default=50, ge=1, le=100)) -> Dict[str, Any]:
    return {
        "deadline_misses": engine.deadline_misses,
        "jitter_breaches": engine.jitter_breaches,
        "ipc_contention_events": engine.ipc_contention_events,
        "events": [a.model_dump() for a in list(engine.anomalies)[:limit]],
    }


@app.get("/export/csv")
async def export_csv() -> PlainTextResponse:
    stamp = datetime.now(tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
    return PlainTextResponse(
        content=engine.export_csv(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="qnx_pulse_{stamp}.csv"'},
    )


@app.get("/export/jsonl")
async def export_jsonl() -> PlainTextResponse:
    stamp = datetime.now(tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
    return PlainTextResponse(
        content=engine.export_jsonl(),
        media_type="application/x-ndjson",
        headers={"Content-Disposition": f'attachment; filename="qnx_pulse_{stamp}.jsonl"'},
    )


@app.post("/export/save", response_model=ExportResult)
async def save_session() -> ExportResult:
    rows, csv_path, jsonl_path = engine.save_session_files(SESSIONS_DIR)
    return ExportResult(
        rows=rows,
        csv_path=str(csv_path),
        jsonl_path=str(jsonl_path),
        saved_at_iso=datetime.now(tz=timezone.utc).isoformat(),
    )


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    ws_hub.add(ws)
    try:
        await ws.send_text(json.dumps(engine.build_snapshot(include_history=True)))
        while True:
            msg = await ws.receive_text()
            if msg == "ping":
                await ws.send_text(json.dumps({"type": "pong", "ts_ms": int(time.time() * 1000)}))
    except (WebSocketDisconnect, Exception):
        pass
    finally:
        ws_hub.remove(ws)


if DASHBOARD_DIR.is_dir():
    @app.get("/")
    async def serve_dashboard_index() -> FileResponse:
        return FileResponse(DASHBOARD_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=str(DASHBOARD_DIR)), name="static")
