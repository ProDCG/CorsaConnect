"""Ridge-Link Orchestrator — FastAPI application entry point."""

from __future__ import annotations

import asyncio
import logging
import socket
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from apps.orchestrator.routers import commands, drivers, groups, leaderboard, mumble, ridge, rigs, server, settings, stream
from apps.orchestrator.services.heartbeat import stale_rig_reaper, start_heartbeat_listener
from apps.orchestrator.services.mumble_service import MumbleService
from apps.orchestrator.services.ridge_api import RidgeApiService
from apps.orchestrator.state import AppState
from shared.constants import HEARTBEAT_PORT, UI_PORT
from shared.logging_config import setup_logging

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
setup_logging("orchestrator", "ridge_orchestrator.log")
logger = logging.getLogger("ridge.main")

# ---------------------------------------------------------------------------
# Application state (single instance)
# ---------------------------------------------------------------------------
state = AppState()
mumble_svc = MumbleService(state)
ridge_svc = RidgeApiService(state)
state.ridge_service = ridge_svc  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# Lifespan — starts background services
# ---------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Manage startup and shutdown of background services."""
    # Clean orphaned server folders, stale results, and rotated logs on startup
    try:
        from pathlib import Path
        from shared.cleanup import cleanup_orchestrator_storage

        repo_root = Path(__file__).resolve().parent.parent.parent
        active_group_ids = {g.id for g in state.get_groups()}
        cleanup_orchestrator_storage(repo_root, active_group_ids=active_group_ids)
    except Exception as exc:
        logger.warning("Startup storage cleanup skipped: %s", exc)

    # Start UDP heartbeat listener
    transport = await start_heartbeat_listener(state)

    # Start stale-rig reaper
    reaper_task = asyncio.create_task(stale_rig_reaper(state))

    logger.info("Background services started (heartbeat on :%d)", HEARTBEAT_PORT)

    # Start Mumble voice chat service
    mumble_svc.start()

    # Start Ridge API check-in poller
    ridge_svc.start()

    yield

    # Cleanup
    reaper_task.cancel()
    transport.close()
    server.stop_all_servers()
    mumble_svc.stop()
    ridge_svc.stop()
    logger.info("Background services stopped")


# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------
app = FastAPI(
    title="Ridge-Link Orchestrator",
    version="2.0.0",
    lifespan=lifespan,
)

# CORS — allow the Vite dev server and any LAN client
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount routers (both at root and with /api prefix for transparent reverse proxy compatibility)
_routers = [
    rigs.create_router(state),
    commands.create_router(state),
    groups.create_router(state, mumble_svc),
    settings.create_router(state),
    server.create_router(state),
    leaderboard.create_router(state),
    mumble.create_router(state, mumble_svc),
    drivers.create_router(state),
    ridge.create_router(state, ridge_svc),
    stream.create_router(state, mumble_svc),
]
for r in _routers:
    app.include_router(r)
    app.include_router(r, prefix="/api")


# ---------------------------------------------------------------------------
# Health check
# ---------------------------------------------------------------------------
@app.get("/health")
async def health_check() -> dict[str, str]:
    return {"status": "ok", "version": "2.0.0"}


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------
from shared.utils import get_local_ip

def _get_local_ip() -> str:
    """Best-effort local IP discovery."""
    return get_local_ip()


if __name__ == "__main__":
    local_ip = _get_local_ip()
    print()
    print("=" * 50)
    print(" RIDGE-LINK ORCHESTRATOR v2.0")
    print(f" Admin Dashboard:  http://{local_ip}:5173")
    print(f" Rig Kiosk URL:    http://{local_ip}:5173/kiosk")
    print(f" Lobby Display:    http://{local_ip}:5173/lobby")
    print(f" API Server:       http://{local_ip}:{UI_PORT}")
    print(f" Setup Rigs to:    {local_ip}")
    print("=" * 50)
    print()

    uvicorn.run(app, host="0.0.0.0", port=UI_PORT)
