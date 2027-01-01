"""Settings, car pool, branding, presets, and telemetry config endpoints."""

from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks

from apps.orchestrator.services.dispatcher import dispatch_command
from apps.orchestrator.state import AppState
from shared.constants import COMMAND_PORT
from shared.models import (
    Branding,
    CarPoolUpdate,
    GlobalSettings,
    MapCategoriesUpdate,
    MapPoolUpdate,
    Preset,
    TelemetryConfig,
)

router = APIRouter(tags=["settings"])
logger = logging.getLogger("ridge.settings")


def create_router(state: AppState) -> APIRouter:
    """Create the settings router bound to the given application state."""

    @router.get("/settings")
    async def get_settings() -> GlobalSettings:
        return state.settings

    @router.post("/settings")
    async def update_settings(update: GlobalSettings) -> dict[str, object]:
        state.settings = update
        return {"status": "success", "settings": update.model_dump()}

    @router.post("/settings/discord/test")
    async def test_discord_webhook(payload: dict[str, str] | None = None) -> dict[str, object]:
        url = (payload.get("webhook_url") if payload else None) or getattr(state.settings, "discord_webhook_url", None)
        if not url:
            return {"status": "error", "message": "No webhook URL provided or configured"}
        from apps.orchestrator.services.discord import send_discord_webhook
        try:
            send_discord_webhook(
                str(url),
                title="🏁 Ridge-Link Discord Integration Test",
                description="Your Discord webhook integration is functioning properly!",
                fields=[
                    {"name": "Status", "value": "Online", "inline": True},
                    {"name": "Server", "value": "CorsaConnect Orchestrator", "inline": True},
                ],
            )
            return {"status": "success", "message": "Test notification dispatched"}
        except Exception as e:
            return {"status": "error", "message": str(e)}

    @router.post("/settings/discord/test_debug")
    async def test_discord_debug_webhook(payload: dict[str, str] | None = None) -> dict[str, object]:
        url = (payload.get("webhook_url") if payload else None) or getattr(state.settings, "discord_debug_webhook_url", None)
        if not url:
            return {"status": "error", "message": "No debug webhook URL provided or configured"}
        from apps.orchestrator.services.discord import send_discord_webhook
        try:
            send_discord_webhook(
                str(url),
                title="🛠️ Ridge-Link Debug Webhook Test",
                description="Your Discord Debug Webhook is connected and ready to stream filtered telemetry & API events.",
                fields=[
                    {"name": "CHANNEL", "value": str(getattr(state.settings, "discord_debug_channel_name", "#debug-logs")), "inline": True},
                    {"name": "RACE START/STOP", "value": "Enabled" if state.settings.discord_debug_race_start else "Muted", "inline": True},
                    {"name": "LAP STREAM", "value": "Enabled" if state.settings.discord_debug_lap_complete else "Muted", "inline": True},
                    {"name": "RIDGE API SYNC", "value": "Enabled" if state.settings.discord_debug_api_sync else "Muted", "inline": True},
                ],
            )
            return {"status": "success", "message": "Debug test notification dispatched"}
        except Exception as e:
            return {"status": "error", "message": str(e)}

    @router.get("/carpool")
    async def get_carpool() -> list[str]:
        return state.car_pool

    @router.post("/carpool")
    async def update_carpool(update: CarPoolUpdate) -> dict[str, object]:
        state.car_pool = update.cars
        return {"status": "success", "car_pool": update.cars}

    @router.get("/mappool")
    async def get_mappool() -> list[str]:
        return state.map_pool

    @router.post("/mappool")
    async def update_mappool(update: MapPoolUpdate) -> dict[str, object]:
        state.map_pool = update.maps
        return {"status": "success", "map_pool": update.maps}

    @router.get("/map_categories")
    async def get_map_categories() -> dict[str, list[str]]:
        return state.map_categories

    @router.post("/map_categories")
    async def update_map_categories(update: MapCategoriesUpdate) -> dict[str, object]:
        state.map_categories = {"racing": update.racing, "nohesi": update.nohesi}
        return {"status": "success", "map_categories": state.map_categories}

    @router.get("/branding")
    async def get_branding() -> Branding:
        return state.branding

    @router.post("/branding")
    async def update_branding(update: Branding) -> dict[str, object]:
        state.branding = update
        return {"status": "success", "branding": update.model_dump()}

    @router.get("/presets")
    async def get_presets() -> list[Preset]:
        return state.presets

    @router.post("/presets")
    async def save_presets(presets: list[Preset]) -> dict[str, str]:
        state.presets = presets
        return {"status": "success"}

    @router.get("/car_presets")
    async def get_car_presets() -> list[dict[str, object]]:
        return state.car_presets

    @router.post("/car_presets")
    async def save_car_presets(presets: list[dict[str, object]]) -> dict[str, str]:
        state.car_presets = presets
        return {"status": "success"}

    @router.get("/telem_config")
    async def get_telem_config() -> TelemetryConfig:
        return state.telem_config

    @router.post("/telem_config")
    async def save_telem_config(config: TelemetryConfig) -> dict[str, str]:
        state.telem_config = config
        return {"status": "success"}

    @router.post("/sync")
    async def sync_all_rigs(
        background_tasks: BackgroundTasks,
        payload_data: dict[str, object] | None = None,
    ) -> dict[str, object]:
        """Trigger a safe SYNC_MODS command on every connected rig."""
        responses: list[str] = []
        skipped_syncing: list[str] = []
        sync_source = (
            (str(payload_data.get("sync_source_path")) if payload_data and payload_data.get("sync_source_path") else None)
            or getattr(state.settings, "sync_source_path", None)
            or state.settings.content_folder
        )
        sync_target = (
            (str(payload_data.get("sync_target_path")) if payload_data and payload_data.get("sync_target_path") else None)
            or getattr(state.settings, "sync_target_path", None)
            or r"C:\Program Files (x86)\Steam\steamapps\common\assettocorsa"
        )
        sync_cars = bool(payload_data.get("sync_cars", True)) if payload_data and "sync_cars" in payload_data else True
        sync_tracks = bool(payload_data.get("sync_tracks", True)) if payload_data and "sync_tracks" in payload_data else True
        sync_csp = bool(payload_data.get("sync_csp", False)) if payload_data and "sync_csp" in payload_data else False
        sync_weather = bool(payload_data.get("sync_weather", False)) if payload_data and "sync_weather" in payload_data else False
        sync_visual_preset = (
            bool(payload_data.get("sync_visual_preset", sync_weather))
            if payload_data
            else sync_weather
        )
        raw_rig_ids = payload_data.get("rig_ids") if payload_data else None
        target_rig_ids = (
            {str(r) for r in raw_rig_ids}
            if isinstance(raw_rig_ids, list) and len(raw_rig_ids) > 0
            else None
        )

        preset_data: dict[str, str] = {}
        if sync_visual_preset:
            from shared.visual_preset import load_visual_preset

            preset_data = load_visual_preset()

        for rig in state.get_rigs():
            rig_id = str(rig["rig_id"])
            if target_rig_ids is not None and rig_id not in target_rig_ids:
                continue
            if str(rig.get("status") or "").lower() == "syncing":
                skipped_syncing.append(rig_id)
                continue
            ip = str(rig.get("ip", ""))
            if ip and ip != "web-kiosk":
                payload: dict[str, object] = {
                    "rig_id": rig_id,
                    "action": "SYNC_MODS",
                    "sync_source_path": sync_source,
                    "sync_target_path": sync_target,
                    "sync_cars": sync_cars,
                    "sync_tracks": sync_tracks,
                    "sync_csp": sync_csp,
                    "sync_weather": sync_weather,
                    "sync_visual_preset": sync_visual_preset,
                }
                if sync_visual_preset and preset_data:
                    payload["visual_preset"] = preset_data
                background_tasks.add_task(dispatch_command, ip, COMMAND_PORT, payload)
                responses.append(rig_id)
        return {
            "status": "success",
            "synced_rigs": responses,
            "skipped_syncing": skipped_syncing,
            "sync_source_path": sync_source,
            "sync_target_path": sync_target,
            "sync_cars": sync_cars,
            "sync_tracks": sync_tracks,
            "sync_csp": sync_csp,
            "sync_weather": sync_weather,
            "sync_visual_preset": sync_visual_preset,
        }

    @router.post("/sync/visual-preset")
    async def push_visual_preset(
        background_tasks: BackgroundTasks,
        payload_data: dict[str, object] | None = None,
    ) -> dict[str, object]:
        """Transmit and apply the bundled visual preset (.cmpreset) to selected rigs."""
        from shared.visual_preset import DEFAULT_VISUAL_PRESET_NAME, load_visual_preset

        preset_data = load_visual_preset()
        if not preset_data:
            return {"status": "error", "message": "Visual preset file not found"}

        sync_target = (
            (str(payload_data.get("sync_target_path")) if payload_data and payload_data.get("sync_target_path") else None)
            or getattr(state.settings, "sync_target_path", None)
            or r"C:\Program Files (x86)\Steam\steamapps\common\assettocorsa"
        )
        raw_rig_ids = payload_data.get("rig_ids") if payload_data else None
        target_rig_ids = (
            {str(r) for r in raw_rig_ids}
            if isinstance(raw_rig_ids, list) and len(raw_rig_ids) > 0
            else None
        )

        responses: list[str] = []
        for rig in state.get_rigs():
            rig_id = str(rig["rig_id"])
            if target_rig_ids is not None and rig_id not in target_rig_ids:
                continue
            ip = str(rig.get("ip", ""))
            if ip and ip != "web-kiosk":
                payload: dict[str, object] = {
                    "rig_id": rig_id,
                    "action": "APPLY_VISUAL_PRESET",
                    "preset_name": DEFAULT_VISUAL_PRESET_NAME,
                    "visual_preset": preset_data,
                    "sync_target_path": sync_target,
                }
                background_tasks.add_task(dispatch_command, ip, COMMAND_PORT, payload)
                responses.append(rig_id)
        return {
            "status": "success",
            "preset_name": DEFAULT_VISUAL_PRESET_NAME,
            "rigs_notified": responses,
        }

    @router.get("/catalogs")
    async def get_catalogs() -> dict[str, object]:
        """Return all available tracks, cars, weather for UI dropdowns.

        Dynamically scans the admin master content folder. Returns empty
        lists if the folder isn't available (never falls back to hardcoded
        catalogs which may reference content that doesn't exist on disk).
        """
        from apps.orchestrator.services.content_scanner import detect_csp_version, scan_cars, scan_tracks
        from shared.constants import WEATHER_OPTIONS

        content_folder = state.settings.content_folder

        # Dynamic scan from admin master content
        scanned_cars = scan_cars(content_folder)
        scanned_tracks = scan_tracks(content_folder)

        # Deduplicate by ID (keep first occurrence) and sort by name
        seen_car_ids: set[str] = set()
        cars_out: list[dict[str, str]] = []
        for c in scanned_cars:
            if c.id not in seen_car_ids:
                seen_car_ids.add(c.id)
                cars_out.append({"id": c.id, "name": c.name, "brand": c.brand, "car_class": c.car_class})
        cars_out.sort(key=lambda x: x["name"].lower())

        seen_track_ids: set[str] = set()
        tracks_out: list[dict[str, object]] = []
        for t in scanned_tracks:
            if t.id not in seen_track_ids:
                seen_track_ids.add(t.id)
                tracks_out.append({
                    "id": t.id,
                    "name": t.name,
                    "layouts": t.layouts,
                    "has_ai_spline": t.has_ai_spline,
                    "ai_spline_valid": t.ai_spline_valid,
                    "ai_spline_mismatch": t.ai_spline_mismatch,
                })
        tracks_out.sort(key=lambda x: str(x["name"]).lower())

        return {
            "tracks": tracks_out,
            "cars": cars_out,
            "weather": [{"id": w.id, "name": w.name} for w in WEATHER_OPTIONS],
            "csp_info": detect_csp_version(content_folder),
        }

    @router.get("/tracks/{track_id}/ai-support")
    @router.get("/tracks/{track_id}/{layout_id}/ai-support")
    async def get_track_ai_support(track_id: str, layout_id: str | None = None) -> dict[str, object]:
        """Return whether the given track/layout has AI spline files (fast_lane.ai/.aip)."""
        from apps.orchestrator.services.content_scanner import check_track_ai_support
        from shared.constants import DEFAULT_AC_FOLDER

        content_folder = state.settings.content_folder or DEFAULT_AC_FOLDER
        return check_track_ai_support(content_folder, track_id, layout_id)

    @router.get("/tracks/{track_id}/map")
    @router.get("/tracks/{track_id}/{layout_id}/map")
    async def get_track_map(track_id: str, layout_id: str | None = None) -> object:
        """Return the map.png for a given track/layout."""
        import os
        from fastapi.responses import FileResponse, Response
        from shared.constants import DEFAULT_AC_FOLDER

        content_folder = state.settings.content_folder or DEFAULT_AC_FOLDER
        
        candidates = [
            os.path.join(content_folder, "Client", "content", "tracks", track_id),
            os.path.join(content_folder, "content", "tracks", track_id),
            os.path.join(content_folder, "tracks", track_id),
        ]
        
        track_dir = None
        for path in candidates:
            if os.path.isdir(path):
                track_dir = path
                break
                
        if not track_dir:
            return Response(status_code=404, content="Track not found")
            
        # 1. User specifically requested layout
        if layout_id:
            # Try ui/layout/map.png
            p1 = os.path.join(track_dir, "ui", layout_id, "map.png")
            if os.path.isfile(p1): return FileResponse(p1)
            # Try layout/map.png
            p2 = os.path.join(track_dir, layout_id, "map.png")
            if os.path.isfile(p2): return FileResponse(p2)
            
        # 2. Try the base map.png in track's directory
        p3 = os.path.join(track_dir, "map.png")
        if os.path.isfile(p3): return FileResponse(p3)
        
        # 3. Try the base map.png in ui/ directory
        p4 = os.path.join(track_dir, "ui", "map.png")
        if os.path.isfile(p4): return FileResponse(p4)
        
        # 4. Fallback: find ANY map.png in the track directory (search up to 2 levels deep)
        for root, dirs, files in os.walk(track_dir):
            if "map.png" in files:
                return FileResponse(os.path.join(root, "map.png"))
            # Stop searching too deep to prevent lag
            if root.count(os.sep) - track_dir.count(os.sep) >= 2:
                del dirs[:]
                
        return Response(status_code=404, content="Map not found")

    @router.get("/tracks/{track_id}/map-info")
    @router.get("/tracks/{track_id}/{layout_id}/map-info")
    async def get_track_map_info(track_id: str, layout_id: str | None = None) -> dict[str, object]:
        """Return parsed data/map.ini projection parameters and map.png availability."""
        import os
        import re
        import struct
        from shared.constants import DEFAULT_AC_FOLDER

        content_folder = state.settings.content_folder or DEFAULT_AC_FOLDER
        candidates = [
            os.path.join(content_folder, "Client", "content", "tracks", track_id),
            os.path.join(content_folder, "content", "tracks", track_id),
            os.path.join(content_folder, "tracks", track_id),
        ]
        track_dir = next((p for p in candidates if os.path.isdir(p)), None)
        if not track_dir:
            return {
                "track_id": track_id,
                "layout_id": layout_id,
                "has_map": False,
                "has_map_ini": False,
                "width": None,
                "height": None,
                "x_offset": 0.0,
                "z_offset": 0.0,
                "scale_factor": 1.0,
                "margin": 0.0,
            }

        map_candidates: list[str] = []
        ini_candidates: list[str] = []
        if layout_id:
            map_candidates.extend([
                os.path.join(track_dir, "ui", layout_id, "map.png"),
                os.path.join(track_dir, layout_id, "map.png"),
            ])
            ini_candidates.append(os.path.join(track_dir, layout_id, "data", "map.ini"))
        map_candidates.extend([
            os.path.join(track_dir, "map.png"),
            os.path.join(track_dir, "ui", "map.png"),
        ])

        map_path = next((p for p in map_candidates if os.path.isfile(p)), None)
        if not map_path:
            for root, dirs, files in os.walk(track_dir):
                if "map.png" in files:
                    map_path = os.path.join(root, "map.png")
                    break
                if root.count(os.sep) - track_dir.count(os.sep) >= 3:
                    del dirs[:]

        # If layout_id was omitted and map.png lives inside a layout folder, check that layout's data/map.ini first
        if not layout_id and map_path:
            rel_parts = os.path.relpath(map_path, track_dir).split(os.sep)
            inferred_layout: str | None = None
            if len(rel_parts) == 3 and rel_parts[0].lower() == "ui" and rel_parts[2].lower() == "map.png":
                inferred_layout = rel_parts[1]
            elif len(rel_parts) == 2 and rel_parts[0].lower() != "ui" and rel_parts[1].lower() == "map.png":
                inferred_layout = rel_parts[0]
            if inferred_layout:
                ini_candidates.insert(0, os.path.join(track_dir, inferred_layout, "data", "map.ini"))

        ini_candidates.append(os.path.join(track_dir, "data", "map.ini"))
        ini_path = next((p for p in ini_candidates if os.path.isfile(p)), None)
        if not ini_path:
            for root, dirs, files in os.walk(track_dir):
                if "map.ini" in files:
                    ini_path = os.path.join(root, "map.ini")
                    break
                if root.count(os.sep) - track_dir.count(os.sep) >= 3:
                    del dirs[:]

        params: dict[str, float] = {}
        if ini_path:
            try:
                in_parameters = False
                kv_re = re.compile(r"^\s*([A-Za-z0-9_]+)\s*=\s*([+-]?\d+(?:\.\d+)?)")
                with open(ini_path, encoding="utf-8-sig", errors="replace") as f:
                    for raw_line in f:
                        line = raw_line.strip()
                        if not line:
                            continue
                        if line.startswith("[") and "]" in line:
                            sec = line[1 : line.index("]")].strip().upper()
                            in_parameters = sec == "PARAMETERS"
                            continue
                        if not in_parameters:
                            continue
                        for comment_tok in (";", "#", "//"):
                            if comment_tok in line:
                                line = line.split(comment_tok, 1)[0].strip()
                        m = kv_re.match(line)
                        if m:
                            key = m.group(1).upper()
                            if key in ("WIDTH", "HEIGHT", "X_OFFSET", "Z_OFFSET", "SCALE_FACTOR", "MARGIN"):
                                try:
                                    params[key] = float(m.group(2))
                                except ValueError:
                                    pass
            except Exception:
                params = {}

        width = params.get("WIDTH")
        height = params.get("HEIGHT")
        if (not width or not height) and map_path:
            try:
                with open(map_path, "rb") as pf:
                    hdr = pf.read(24)
                if len(hdr) == 24 and hdr[:8] == b"\x89PNG\r\n\x1a\n" and hdr[12:16] == b"IHDR":
                    pw, ph = struct.unpack(">II", hdr[16:24])
                    if not width and pw > 0:
                        width = float(pw)
                    if not height and ph > 0:
                        height = float(ph)
            except Exception:
                pass

        raw_scale = params.get("SCALE_FACTOR")
        scale_factor = raw_scale if (raw_scale is not None and raw_scale > 0) else 1.0
        has_ini = bool(
            ini_path
            and width
            and height
            and scale_factor > 0
            and ("X_OFFSET" in params or "Z_OFFSET" in params)
        )
        return {
            "track_id": track_id,
            "layout_id": layout_id,
            "has_map": bool(map_path),
            "has_map_ini": has_ini,
            "width": width,
            "height": height,
            "x_offset": params.get("X_OFFSET", 0.0),
            "z_offset": params.get("Z_OFFSET", 0.0),
            "scale_factor": scale_factor,
            "margin": params.get("MARGIN", 0.0),
        }

    @router.get("/cars/{car_id}/preview")
    async def get_car_preview(car_id: str) -> object:
        """Return preview.jpg for a given car from skins/X/preview.jpg."""
        import os
        from fastapi.responses import FileResponse, Response
        from shared.constants import DEFAULT_AC_FOLDER

        content_folder = state.settings.content_folder or DEFAULT_AC_FOLDER

        candidates = [
            os.path.join(content_folder, "Client", "content", "cars", car_id),
            os.path.join(content_folder, "content", "cars", car_id),
            os.path.join(content_folder, "cars", car_id),
        ]

        car_dir = None
        for path in candidates:
            if os.path.isdir(path):
                car_dir = path
                break

        if not car_dir:
            return Response(status_code=404, content="Car not found")

        skins_dir = os.path.join(car_dir, "skins")
        if os.path.isdir(skins_dir):
            try:
                for skin_folder in sorted(os.listdir(skins_dir)):
                    preview_path = os.path.join(skins_dir, skin_folder, "preview.jpg")
                    if os.path.isfile(preview_path):
                        return FileResponse(preview_path, media_type="image/jpeg")
            except OSError:
                pass

        return Response(status_code=404, content="Preview not found")

    @router.post("/update")
    async def full_system_update(background_tasks: BackgroundTasks) -> dict[str, object]:
        """Full system update: stop everything, update all rigs, update admin.

        Sequence:
        1. KILL_RACE on all rigs (immediate status to idle)
        2. Stop all running servers
        3. Send UPDATE command to all rigs (triggers UPDATE_RIG.bat → git pull + restart)
        4. Run UPDATE_ADMIN.bat on the admin PC (git pull + restart orchestrator)
        """
        import os
        import subprocess as _sp
        import time
        from pathlib import Path

        responses: list[str] = []
        repo_root = Path(__file__).resolve().parent.parent.parent.parent

        # 1. Kill all active races
        for rig in state.get_rigs():
            rig_id = str(rig["rig_id"])
            ip = str(rig.get("ip", ""))
            state.update_rig_field(rig_id, "status", "idle")
            if ip and ip != "web-kiosk":
                kill_payload = {"rig_id": rig_id, "action": "KILL_RACE"}
                background_tasks.add_task(dispatch_command, ip, COMMAND_PORT, kill_payload)
                responses.append(f"KILL_RACE -> {rig_id}")

        # 2. Stop all servers
        try:
            from apps.orchestrator.routers.server import _manager as srv_mgr
            if srv_mgr:
                srv_mgr.stop_all()
                responses.append("Stopped all servers")
        except Exception as e:
            responses.append(f"Server stop error: {e}")

        # 3. Send UPDATE to all rigs (delayed slightly to let KILL_RACE take effect)
        def _send_updates_sync():
            time.sleep(2)
            for rig in state.get_rigs():
                rig_id = str(rig["rig_id"])
                ip = str(rig.get("ip", ""))
                if ip and ip != "web-kiosk":
                    update_payload = {"rig_id": rig_id, "action": "UPDATE"}
                    try:
                        dispatch_command(ip, COMMAND_PORT, update_payload)
                        logger.info("Sent UPDATE to %s (%s)", rig_id, ip)
                    except Exception as e:
                        logger.error("Failed to send UPDATE to %s: %s", rig_id, e)

        background_tasks.add_task(_send_updates_sync)

        # 4. Run RESTART.bat on admin (delayed to allow rig updates to dispatch)
        def _run_admin_update():
            time.sleep(5)
            if os.name == "nt":
                # Prefer RESTART.bat (comprehensive: kills all, pulls, restarts)
                restart_bat = str(repo_root / "RESTART.bat")
                legacy_bat = str(repo_root / "UPDATE_ADMIN.bat")

                script = restart_bat if os.path.exists(restart_bat) else legacy_bat
                if os.path.exists(script):
                    logger.info("Launching admin recovery script: %s", script)
                    _sp.Popen(
                        ["cmd", "/c", script],
                        cwd=str(repo_root),
                        creationflags=_sp.CREATE_NEW_CONSOLE,
                    )
                    # The script kills python.exe — this process will die
                    time.sleep(3)
                    os._exit(0)
                else:
                    logger.error("No restart/update script found: %s", restart_bat)
            else:
                # Linux/dev: fetch and hard-sync origin/main (handles rollbacks/force-pushes)
                try:
                    if "PYTEST_CURRENT_TEST" not in os.environ:
                        fetch_res = _sp.run(["git", "fetch", "origin", "main"], cwd=str(repo_root), timeout=30)
                        if fetch_res.returncode == 0:
                            _sp.run(["git", "checkout", "-f", "-B", "main", "origin/main"], cwd=str(repo_root), timeout=30)
                            _sp.run(["git", "reset", "--hard", "origin/main"], cwd=str(repo_root), timeout=30)
                        logger.info("Git sync complete — exiting for restart")
                        os._exit(0)
                    else:
                        logger.info("Running under pytest — skipping actual git sync and os._exit")
                except Exception as e:
                    logger.error("Admin update failed: %s", e)

        background_tasks.add_task(_run_admin_update)

        return {
            "status": "success",
            "message": "Full update initiated — system will restart shortly",
            "actions": responses,
        }

    return router
