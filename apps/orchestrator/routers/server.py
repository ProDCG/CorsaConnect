"""Assetto Corsa dedicated server management endpoints.

Supports per-group servers: each group can have its own AC server instance
with unique ports, track, car list, and entry list.
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from apps.orchestrator.services.acserver import (
    ACServerManager,
    get_assettoserver_status,
    install_assettoserver,
)
from apps.orchestrator.services.director_script import (
    normalize_camera_mode,
    normalize_director_mode,
    render_director_lua,
)
from apps.orchestrator.services.overtake_script import normalize_hud_style, render_overtake_lua
from apps.orchestrator.services.spectator import SpectatorService
from apps.orchestrator.state import AppState
from shared.constants import UI_PORT

logger = logging.getLogger("ridge.server")

router = APIRouter(prefix="/server", tags=["server"])

# Spectator service singleton (one AC spectator window per admin PC)
_spectator: SpectatorService = SpectatorService()


class StartServerRequest(BaseModel):
    """Request body for starting a server for a group."""

    group_id: str
    track: str = "monza"
    track_layout: str | None = None
    cars: list[str] = Field(default_factory=list)
    race_laps: int = 10
    practice_time: int = 0
    qualy_time: int = 10
    max_clients: int = 10
    weather: str = "3_clear"
    ai_count: int = 0
    ai_difficulty: int = 80
    sun_angle: int = -16
    time_mult: int = 1
    ambient_temp: int | None = None
    track_grip: int | None = None
    ai_mode: str | None = None
    traffic_density: int | None = None
    traffic_max_speed_kph: int | None = None
    traffic_aggression: float | None = None
    traffic_two_way: bool | None = None
    traffic_car_pool: list[str] | None = None
    overtake_enabled: bool | None = None
    overtake_leaderboard_enabled: bool | None = None
    overtake_hud_style: str | None = None
    rig_cars: dict[str, str] | None = None
    weather_fx_enabled: bool | None = None
    rain_grip_reduction: float | None = None
    dynamic_weather: bool | None = None
    weather_transition_sec: int | None = None
    freeplay: bool | None = None


class LiveWeatherRequest(BaseModel):
    """Request body for pushing live CSP WeatherFX changes to a running server."""

    weather: str
    transition_sec: int = 0


class BroadcastChatRequest(BaseModel):
    """Request body for broadcasting an admin chat message to a running server."""

    message: str


class AdminCommandRequest(BaseModel):
    """Request body for sending an ACSP admin command to a running server."""

    command: str


# Singleton server manager — created when router is bound to state
_manager: ACServerManager | None = None


def stop_all_servers() -> None:
    """Stop all running dedicated servers and UDP bridges on shutdown."""
    if _manager is not None:
        _manager.stop_all()


def create_router(state: AppState) -> APIRouter:
    """Create the server router bound to the given application state."""
    global _manager
    _manager = ACServerManager(state)
    state.ac_server_manager = _manager

    @router.get("/status")
    async def get_server_status() -> dict[str, object]:
        """Get status of all running AC servers."""
        assert _manager is not None
        servers = _manager.get_servers()
        any_running = any(s["status"] == "running" for s in servers)
        state.server_status = "online" if any_running else "offline"
        return {
            "status": state.server_status,
            "servers": servers,
            "total": len(servers),
        }

    @router.get("/list")
    async def list_servers() -> list[dict[str, object]]:
        """List all server instances."""
        assert _manager is not None
        return _manager.get_servers()

    @router.post("/start")
    async def start_server(req: StartServerRequest) -> dict[str, object]:
        """Start a dedicated server for a specific group."""
        assert _manager is not None
        group = state.get_group(req.group_id)
        if not group:
            return {"status": "error", "message": f"Group '{req.group_id}' not found"}

        result = await asyncio.to_thread(
            _manager.start_server,
            group_id=req.group_id,
            group_name=group.name,
            track=req.track,
            track_layout=req.track_layout,
            cars=req.cars,
            race_laps=req.race_laps,
            practice_time=req.practice_time,
            qualy_time=req.qualy_time,
            max_clients=req.max_clients,
            weather=req.weather,
            ai_count=req.ai_count,
            ai_difficulty=req.ai_difficulty,
            sun_angle=req.sun_angle,
            time_mult=req.time_mult,
            ambient_temp=req.ambient_temp,
            track_grip=req.track_grip,
            ai_mode=req.ai_mode,
            traffic_density=req.traffic_density,
            traffic_max_speed_kph=req.traffic_max_speed_kph,
            traffic_aggression=req.traffic_aggression,
            traffic_two_way=req.traffic_two_way,
            traffic_car_pool=req.traffic_car_pool,
            overtake_enabled=req.overtake_enabled,
            overtake_leaderboard_enabled=req.overtake_leaderboard_enabled,
            overtake_hud_style=req.overtake_hud_style,
            rig_cars=req.rig_cars,
            weather_fx_enabled=req.weather_fx_enabled,
            rain_grip_reduction=req.rain_grip_reduction,
            dynamic_weather=req.dynamic_weather,
            weather_transition_sec=req.weather_transition_sec,
            freeplay=req.freeplay,
        )

        if result.get("status") == "success":
            state.server_status = "online"

        return result

    @router.post("/stop/{group_id}")
    async def stop_server(group_id: str) -> dict[str, str]:
        """Stop the AC server for a specific group."""
        assert _manager is not None
        result = await asyncio.to_thread(_manager.stop_server, group_id)
        # Update global status and finish group session
        servers = _manager.get_servers()
        any_running = any(s["status"] == "running" for s in servers)
        state.server_status = "online" if any_running else "offline"
        group = state.get_group(group_id)
        state.finish_race_session(
            rig_ids=list(group.rig_ids) if group else None,
            group_id=group_id,
        )
        return result

    @router.post("/stop-all")
    async def stop_all_servers() -> dict[str, str]:
        """Stop all running AC servers."""
        assert _manager is not None
        await asyncio.to_thread(_manager.stop_all)
        state.server_status = "offline"
        state.finish_race_session()
        return {"status": "success", "message": "All servers stopped"}

    @router.get("/logs/{group_id}")
    async def get_server_logs(group_id: str) -> dict[str, object]:
        """Diagnostic endpoint: return server stdout log, config, and entry list for a group."""
        assert _manager is not None
        import os

        server = _manager._servers.get(group_id)
        if not server:
            return {"status": "error", "message": "No server found for this group"}

        config_dir = server.config_dir
        result: dict[str, object] = {
            "group_id": group_id,
            "group_name": server.group_name,
            "port": server.port,
            "http_port": server.http_port,
            "pid": server.process.pid if server.process else None,
            "alive": server.process is not None and server.process.poll() is None,
        }

        # Read server stdout log
        log_path = os.path.join(config_dir, "server_output.log")
        try:
            with open(log_path) as f:
                result["server_log"] = f.read()[-5000:]  # Last 5KB
        except Exception as e:
            result["server_log"] = f"Could not read: {e}"

        # Read generated server_cfg.ini
        cfg_path = os.path.join(config_dir, "cfg", "server_cfg.ini")
        try:
            with open(cfg_path) as f:
                result["server_cfg"] = f.read()
        except Exception as e:
            result["server_cfg"] = f"Could not read: {e}"

        # Read generated entry_list.ini
        entry_path = os.path.join(config_dir, "cfg", "entry_list.ini")
        try:
            with open(entry_path) as f:
                result["entry_list"] = f.read()
        except Exception as e:
            result["entry_list"] = f"Could not read: {e}"

        # Read generated extra_cfg.yml (AssettoServer) if present
        extra_path = os.path.join(config_dir, "cfg", "extra_cfg.yml")
        if os.path.isfile(extra_path):
            try:
                with open(extra_path, encoding="utf-8") as f:
                    result["extra_cfg"] = f.read()
            except Exception as e:
                result["extra_cfg"] = f"Could not read: {e}"

        # Read generated csp_extra_options.ini if present
        csp_ext_path = os.path.join(config_dir, "cfg", "csp_extra_options.ini")
        if os.path.isfile(csp_ext_path):
            try:
                with open(csp_ext_path, encoding="utf-8") as f:
                    result["csp_extra_options"] = f.read()
            except Exception as e:
                result["csp_extra_options"] = f"Could not read: {e}"

        return result

    @router.get("/scripts/director_{director_mode}_{camera_mode}.lua")
    async def get_director_script_variant(
        director_mode: str,
        camera_mode: str,
        interval: int = 15,
    ) -> PlainTextResponse:
        """Serve the self-hosted Ghost Spectator Auto-Director Lua script."""
        from shared.utils import get_local_ip

        d_mode = normalize_director_mode(director_mode)
        c_mode = normalize_camera_mode(camera_mode)
        pos_url = f"http://{get_local_ip()}:{UI_PORT}/api/leaderboard/position"
        return PlainTextResponse(
            content=render_director_lua(
                director_mode=d_mode,
                camera_mode=c_mode,
                switch_interval_sec=interval,
                position_report_url=pos_url,
            ),
            media_type="text/plain; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/scripts/director.lua")
    async def get_director_script(
        mode: str = "auto",
        cam: str = "mix",
        interval: int = 15,
    ) -> PlainTextResponse:
        """Serve default Ghost Spectator Auto-Director Lua script."""
        from shared.utils import get_local_ip

        pos_url = f"http://{get_local_ip()}:{UI_PORT}/api/leaderboard/position"
        return PlainTextResponse(
            content=render_director_lua(
                director_mode=normalize_director_mode(mode),
                camera_mode=normalize_camera_mode(cam),
                switch_interval_sec=interval,
                position_report_url=pos_url,
            ),
            media_type="text/plain; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/scripts/overtake_{style}_lb{lb:int}_p{pen:int}_s{session_id}.lua")
    async def get_overtake_script_variant_session(
        style: str,
        lb: int,
        pen: int,
        session_id: str,
        min_speed: int = 80,
    ) -> PlainTextResponse:
        """Serve a per-launch cache-busted overtake Lua HUD script with clean session leaderboard."""
        clamped = max(30, min(200, int(min_speed)))
        norm_style = normalize_hud_style(style)
        show_lb = int(lb) != 0
        pen_on = int(pen) != 0
        logger.info(
            "Serving overtake HUD script (style=%s, lb=%s, penalties=%s, session=%s)",
            norm_style, show_lb, pen_on, session_id,
        )
        from shared.utils import get_local_ip

        report_url = f"http://{get_local_ip()}:{UI_PORT}/api/leaderboard/overtake"
        return PlainTextResponse(
            content=render_overtake_lua(
                min_speed_kph=clamped,
                show_leaderboard=show_lb,
                style=norm_style,
                penalties_enabled=pen_on,
                session_id=session_id,
                report_url=report_url,
            ),
            media_type="text/plain; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/scripts/overtake_{style}_lb{lb:int}_p{pen:int}.lua")
    async def get_overtake_script_variant_penalties(
        style: str,
        lb: int,
        pen: int,
        min_speed: int = 80,
    ) -> PlainTextResponse:
        """Serve a theme + leaderboard + penalties-synced variant of the overtake Lua HUD script."""
        clamped = max(30, min(200, int(min_speed)))
        norm_style = normalize_hud_style(style)
        show_lb = int(lb) != 0
        pen_on = int(pen) != 0
        logger.info("Serving overtake HUD script (style=%s, lb=%s, penalties=%s)", norm_style, show_lb, pen_on)
        return PlainTextResponse(
            content=render_overtake_lua(
                min_speed_kph=clamped,
                show_leaderboard=show_lb,
                style=norm_style,
                penalties_enabled=pen_on,
            ),
            media_type="text/plain; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/scripts/overtake_{style}_lb{lb:int}.lua")
    async def get_overtake_script_variant(
        style: str,
        lb: int,
        min_speed: int = 80,
        penalties: int = 0,
    ) -> PlainTextResponse:
        """Serve a specific theme + leaderboard variant of the overtake Lua HUD script."""
        clamped = max(30, min(200, int(min_speed)))
        norm_style = normalize_hud_style(style)
        show_lb = int(lb) != 0
        pen_on = int(penalties) != 0
        logger.info("Serving overtake HUD script (style=%s, lb=%s, penalties=%s)", norm_style, show_lb, pen_on)
        return PlainTextResponse(
            content=render_overtake_lua(
                min_speed_kph=clamped,
                show_leaderboard=show_lb,
                style=norm_style,
                penalties_enabled=pen_on,
            ),
            media_type="text/plain; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/scripts/overtake.lua")
    async def get_overtake_script(
        min_speed: int = 80,
        leaderboard: int = 1,
        style: str = "nohesi",
        penalties: int = 0,
    ) -> PlainTextResponse:
        """Serve self-hosted CSP online Lua script for No Hesi-style overtake scoring."""
        clamped = max(30, min(200, int(min_speed)))
        norm_style = normalize_hud_style(style)
        show_lb = int(leaderboard) != 0
        pen_on = int(penalties) != 0
        logger.info("Serving overtake HUD script (style=%s, lb=%s, penalties=%s)", norm_style, show_lb, pen_on)
        return PlainTextResponse(
            content=render_overtake_lua(
                min_speed_kph=clamped,
                show_leaderboard=show_lb,
                style=norm_style,
                penalties_enabled=pen_on,
            ),
            media_type="text/plain; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/preview-config/{group_id}")
    async def preview_config(group_id: str) -> dict[str, object]:
        """Preview server_cfg.ini, extra_cfg.yml, and entry_list.ini for a group."""
        assert _manager is not None
        return _manager.preview_group_configs(group_id)

    @router.get("/assettoserver/status")
    async def assettoserver_status() -> dict[str, object]:
        """Return AssettoServer binary availability, version, and backend setting."""
        status = get_assettoserver_status(state.settings.assettoserver_path)
        return {
            **status,
            "server_backend": state.settings.server_backend,
            "udp_plugin_base_port": state.settings.udp_plugin_base_port,
        }

    @router.post("/assettoserver/install")
    async def assettoserver_install() -> dict[str, object]:
        """Download and extract the latest AssettoServer release into data/assettoserver/."""
        import asyncio

        result = await asyncio.to_thread(install_assettoserver)
        if result.get("status") == "success":
            exe_path = str(result.get("exe_path", ""))
            if exe_path:
                state.settings = state.settings.model_copy(update={"assettoserver_path": exe_path})
        return result

    @router.post("/{group_id}/weather")
    async def set_live_weather(group_id: str, req: LiveWeatherRequest) -> dict[str, object]:
        """Push live CSP WeatherFX change to a running group server via UDP bridge."""
        assert _manager is not None
        result = _manager.set_live_weather(group_id, req.weather, transition_sec=req.transition_sec)
        if result.get("status") == "success":
            state.update_group(group_id, weather=req.weather)
        return result

    @router.post("/{group_id}/chat")
    async def broadcast_chat(group_id: str, req: BroadcastChatRequest) -> dict[str, object]:
        """Broadcast an admin chat message to all drivers in the group's server."""
        assert _manager is not None
        return _manager.broadcast_chat(group_id, req.message)

    @router.post("/{group_id}/admin-command")
    async def send_admin_command(group_id: str, req: AdminCommandRequest) -> dict[str, object]:
        """Send an ACSP admin command (e.g. /setcspweather, /next_session) to a server."""
        assert _manager is not None
        return _manager.send_admin_command(group_id, req.command)

    @router.get("/{group_id}/telemetry")
    async def get_group_telemetry(group_id: str) -> dict[str, object]:
        """Get live ACSP UDP plugin telemetry for a group's server."""
        assert _manager is not None
        return _manager.get_group_telemetry(group_id)

    @router.post("/spectate/{group_id}")
    async def spectate_group(
        group_id: str,
        monitor: int = 1,
        director_mode: str = "auto",
        camera_mode: str = "mix",
    ) -> dict[str, object]:
        """Launch a spectator AC window on Monitor {monitor} for the given group's server."""
        assert _manager is not None
        server = _manager._servers.get(group_id)
        if not server or not server.process or server.process.poll() is not None:
            return {"status": "error", "message": "Server is not running for this group"}

        group = state.get_group(group_id)
        if not group:
            return {"status": "error", "message": "Group not found"}

        from shared.utils import get_local_ip  # noqa: F401 (kept for reference)
        # Use localhost — spectator runs on the same machine as the server.
        server_ip = "127.0.0.1"

        # Resolve car — pick an active car actually loaded on the server so join never fails
        if server.cars:
            car = server.cars[0]
        elif group.car_pool:
            car = group.car_pool[0]
        else:
            car = "ks_ferrari_488_gt3"

        # Resolve AC path from settings
        ac_settings = state.settings
        ac_path = getattr(ac_settings, "ac_path", None) or r"C:\Program Files (x86)\Steam\steamapps\common\assettocorsa\acs.exe"

        # Resolve track config (prefer active server layout)
        config_track = server.track_layout or group.track_layout or ""

        # Resolve advertised CSP features if available
        conn_info = _manager.get_server_connection_info(group_id)
        raw_feats = conn_info.get("csp_features") if isinstance(conn_info, dict) else None
        csp_features = (
            [str(f).strip() for f in raw_feats if str(f).strip()]
            if isinstance(raw_feats, (list, tuple))
            else None
        )

        result = _spectator.launch(
            group_id=group_id,
            server_ip=server_ip,
            server_port=server.port,
            server_http_port=server.http_port,
            track=group.track,
            config_track=config_track,
            car=car,
            sun_angle=float(group.sun_angle),
            ac_path=ac_path,
            monitor_index=monitor,
            server_name=f"Ridge - {server.group_name}",
            use_csp_extended=(
                server.backend == "assettoserver"
                or bool(getattr(state.settings, "enable_csp", False))
            ),
            csp_features=csp_features,
            director_mode=director_mode,
            camera_mode=camera_mode,
        )
        return result

    @router.post("/spectate/mode")
    async def set_spectate_mode(
        director_mode: str = "auto",
        camera_mode: str = "mix",
    ) -> dict[str, object]:
        """Update Auto-Director mode / camera angle for a running spectator."""
        return _spectator.set_director_mode(director_mode=director_mode, camera_mode=camera_mode)

    @router.post("/spectate/stop")
    async def stop_spectate() -> dict[str, object]:
        """Kill the spectator AC window and restore video settings."""
        return _spectator.kill()

    @router.get("/spectate/status")
    async def spectate_status() -> dict[str, object]:
        """Return whether a spectator window is currently active."""
        return _spectator.status()

    return router
