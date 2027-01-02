"""Command dispatch endpoints — single rig, global, and per-group."""

from __future__ import annotations

import asyncio
import logging
import socket
import time

from fastapi import APIRouter, BackgroundTasks

from apps.orchestrator.services.discord import send_debug_notification
from apps.orchestrator.services.dispatcher import dispatch_command
from apps.orchestrator.state import AppState
from shared.constants import normalize_weather_id
from shared.models import Command, RigGroup
from shared.visual_preset import load_visual_preset

logger = logging.getLogger("ridge.commands")

router = APIRouter(tags=["commands"])


def create_router(state: AppState) -> APIRouter:
    """Create the commands router bound to the given application state."""

    from shared.constants import COMMAND_PORT

    _cached_visual_preset: dict[str, str] | None = None

    def _get_default_visual_preset() -> dict[str, str]:
        nonlocal _cached_visual_preset
        if _cached_visual_preset is None:
            _cached_visual_preset = load_visual_preset()
        return dict(_cached_visual_preset)

    def _get_server_manager() -> object | None:
        mgr = getattr(state, "ac_server_manager", None)
        if mgr is not None:
            return mgr
        try:
            from apps.orchestrator.routers import server as server_router
            return getattr(server_router, "_manager", None)
        except Exception:
            return None

    def _resolve_server_connection(group: RigGroup) -> dict[str, object] | None:
        """Resolve running server connection metadata for a group, if active."""
        srv_mgr = _get_server_manager()
        if not srv_mgr:
            return None
        default_name = f"Ridge - {group.name}"
        get_conn = getattr(srv_mgr, "get_server_connection_info", None)
        conn_info = get_conn(group.id) if callable(get_conn) else None
        if isinstance(conn_info, dict):
            backend = str(conn_info.get("backend") or "")
            raw_feats = conn_info.get("csp_features")
            csp_feats = (
                [str(f).strip() for f in raw_feats if str(f).strip()]
                if isinstance(raw_feats, (list, tuple))
                else []
            )
            resolved: dict[str, object] = {
                "ip": str(conn_info.get("ip") or _get_orchestrator_ip()),
                "port": int(str(conn_info.get("port", 9600))),
                "http_port": int(str(conn_info.get("http_port", 8080))),
                "server_name": str(conn_info.get("server_name") or default_name),
                "backend": backend,
                "is_assettoserver": bool(conn_info.get("is_assettoserver", backend == "assettoserver")),
                "csp_features": csp_feats,
            }
            if "track_layout" in conn_info and isinstance(conn_info.get("track_layout"), str):
                resolved["track_layout"] = str(conn_info.get("track_layout") or "")
            logger.info(
                "Multiplayer group '%s': server at %s:%d (backend=%s)",
                group.name, resolved["ip"], resolved["port"], backend or "unknown",
            )
            return resolved
        get_ip_port = getattr(srv_mgr, "get_server_ip_port", None)
        srv_info = get_ip_port(group.id) if callable(get_ip_port) else None
        if srv_info:
            resolved = {
                "ip": _get_orchestrator_ip(),
                "port": int(srv_info[1]),
                "http_port": int(srv_info[2]),
                "server_name": default_name,
                "backend": "",
                "is_assettoserver": False,
                "csp_features": [],
            }
            logger.info(
                "Multiplayer group '%s': server at %s:%d",
                group.name, resolved["ip"], resolved["port"],
            )
            return resolved
        logger.warning(
            "Multiplayer group '%s': no running server found! Rigs will launch offline.",
            group.name,
        )
        return None

    def _apply_group_launch_settings(
        payload: dict[str, object],
        group: RigGroup,
        server_conn: dict[str, object] | None,
    ) -> None:
        """Inject group environment, AI, and running server connection settings into a LAUNCH_RACE payload."""
        uses_server = group.mode != "solo"
        payload["track"] = payload.get("track") or group.track
        if "track_layout" not in payload or payload.get("track_layout") is None:
            payload["track_layout"] = group.track_layout
        w = payload.get("weather") or group.weather
        payload["weather"] = normalize_weather_id(str(w) if w is not None else None)
        payload["race_laps"] = payload.get("race_laps") or group.race_laps
        payload["practice_time"] = payload.get("practice_time") or group.practice_time
        payload["qualy_time"] = payload.get("qualy_time") or group.qualy_time
        eff_ai_mode = (getattr(group, "ai_mode", "off") or "off").lower()
        if group.mode == "nohesi":
            eff_ai_mode = "traffic"
        elif group.mode == "racing" and eff_ai_mode == "traffic":
            eff_ai_mode = "off"
        payload["ai_count"] = 0 if eff_ai_mode == "off" else group.ai_count
        payload["ai_difficulty"] = group.ai_difficulty
        payload["car_pool"] = group.car_pool
        payload["session_duration_min"] = group.session_duration_min
        payload["sun_angle"] = group.sun_angle
        payload["time_mult"] = group.time_mult
        payload["ambient_temp"] = group.ambient_temp
        payload["track_grip"] = group.track_grip
        payload["penalties_enabled"] = group.penalties_enabled
        payload["unlimited_fuel"] = group.unlimited_fuel
        payload["damage_enabled"] = group.damage_enabled
        payload["allow_wrong_way"] = group.allow_wrong_way
        payload["use_server"] = uses_server
        if server_conn and uses_server:
            payload["server_ip"] = server_conn["ip"]
            payload["server_port"] = server_conn["port"]
            payload["server_http_port"] = server_conn["http_port"]
            payload["server_name"] = server_conn["server_name"]
            payload["use_csp_extended"] = bool(
                server_conn.get("is_assettoserver") or getattr(state.settings, "enable_csp", False)
            )
            payload["server_backend"] = server_conn.get("backend", "")
            payload["csp_features"] = list(server_conn.get("csp_features") or [])  # type: ignore[arg-type]
            if "track_layout" in server_conn and isinstance(server_conn.get("track_layout"), str):
                payload["track_layout"] = str(server_conn.get("track_layout") or "")
        elif group.mode == "solo":
            from apps.orchestrator.services.content_scanner import resolve_track_layout
            resolved_solo = resolve_track_layout(
                str(getattr(state.settings, "content_folder", "") or ""),
                str(payload["track"]),
                payload.get("track_layout") if isinstance(payload.get("track_layout"), str) else None,
                prefer_ai=bool(payload.get("ai_count", 0)),
            )
            if resolved_solo != (payload.get("track_layout") or None):
                payload["track_layout"] = resolved_solo or ""

    def _get_orchestrator_ip() -> str:
        """Best-effort LAN IP discovery for the orchestrator machine."""
        from shared.utils import get_local_ip
        return get_local_ip()

    def _dispatch_command_delayed(
        ip: str, port: int, payload: dict[str, object], delay_sec: float
    ) -> None:
        if delay_sec > 0:
            time.sleep(delay_sec)
        dispatch_command(ip, port, payload)

    def _format_rigs_with_drivers(rig_ids: list[str]) -> str:
        """Format a list of rig IDs as a vertical bulleted list with each racer's username in parentheses."""
        if not rig_ids:
            return "None"
        lines: list[str] = []
        for rid in rig_ids:
            r_obj = state.get_rig(rid)
            d_name = str(r_obj.get("driver_name") or "").strip() if r_obj else ""
            racer_label = d_name if d_name else "Unassigned"
            lines.append(f"• {rid} ({racer_label})")
        return "\n".join(lines)

    action_status_map: dict[str, str] = {
        "SETUP_MODE": "setup",
        "KILL_RACE": "idle",
        # NOTE: LAUNCH_RACE is intentionally absent — the sled agent now
        # determines 'racing' state via AC process detection. The orchestrator
        # should not prematurely show 'racing' before AC is actually open.
    }

    def _prepare_payload(command: Command, rig: dict[str, object]) -> dict[str, object]:
        """Build the final command payload, injecting car selection if needed."""
        payload = command.model_dump()
        # Always inject the rig's selected car from state (this is what the user actually picked)
        rig_car = rig.get("selected_car")
        if rig_car and str(rig_car) not in ("", "None"):
            payload["car"] = str(rig_car)
            logger.info("Injecting car '%s' for rig %s", rig_car, rig.get("rig_id"))
        # Inject driver name for in-game display
        driver_name = rig.get("driver_name")
        if driver_name and str(driver_name).strip():
            payload["driver_name"] = str(driver_name).strip()
            
        # Sled agent Pure weather fallback: if "None", force Clear (15) to prevent rain
        if payload.get("weather") == "None":
            payload["weather"] = "15"

        # Transmit bundled visual preset with every LAUNCH_RACE so rigs always stay in sync
        if command.action == "LAUNCH_RACE":
            preset = _get_default_visual_preset()
            if preset:
                payload["visual_preset"] = preset

        return payload

    def _check_and_notify_podiums(finished_sids: list[str], bg_tasks: BackgroundTasks) -> None:
        from apps.orchestrator.services.discord import notify_session_podium
        from apps.orchestrator.services.leaderboard_db import is_unregistered_rig_driver

        webhook_url = getattr(state.settings, "discord_webhook_url", None)
        notify_podiums = getattr(state.settings, "discord_notify_podiums", False)
        ridge_svc = getattr(state, "ridge_service", None)
        all_sessions = state.get_all_sessions() if hasattr(state, "get_all_sessions") else []
        live_overtakes = state.get_all_live_overtakes() if hasattr(state, "get_all_live_overtakes") else {}

        for sid in dict.fromkeys(finished_sids):
            # Finalize & sync laps with Ridge API if auto-sync is enabled (once per session)
            if (
                ridge_svc
                and getattr(state.settings, "ridge_auto_sync", True)
                and getattr(state.settings, "ridge_api_key", None)
                and state.mark_session_finalized(sid)
            ):
                bg_tasks.add_task(ridge_svc.sync_session_laps, sid, True)

            if not (webhook_url and notify_podiums and state.mark_session_podium_notified(sid)):
                continue

            s_info = next((s for s in all_sessions if str(s.get("session_id") or "") == sid), None)
            group_id = str(s_info.get("group_id") or "") if s_info else ""
            group_name = str(s_info.get("group_name") or "") if s_info else ""
            group_obj = state.get_group(group_id) if group_id else None
            if not group_obj and group_name:
                group_obj = next((g for g in state.get_groups() if g.name == group_name), None)
                if group_obj:
                    group_id = group_obj.id

            lap_standings = state.leaderboard_db.get_session_standings(sid)

            # Build merged No Hesi score standings (persistent DB + live memory), excluding SR1-SR6 / unnamed rigs
            ot_by_rig: dict[str, dict[str, object]] = {}

            def _merge_ot(row: dict[str, object]) -> None:
                rig_id = str(row.get("rig_id") or "").strip()
                d_name = str(row.get("driver_name") or "").strip()
                if not rig_id or is_unregistered_rig_driver(d_name, rig_id):
                    return
                score_val = max(
                    int(float(str(row.get("best_score") or 0))),
                    int(float(str(row.get("score") or 0))),
                )
                if score_val <= 0:
                    return
                combo_val = float(str(row.get("best_combo") or row.get("combo") or 1.0))
                passes_val = int(float(str(row.get("overtakes") or 0)))
                near_val = int(float(str(row.get("near_misses") or 0)))
                car_val = str(row.get("car") or "").strip()
                existing = ot_by_rig.get(rig_id)
                if existing is None:
                    ot_by_rig[rig_id] = {
                        "rig_id": rig_id,
                        "driver_name": d_name,
                        "car": car_val,
                        "score": score_val,
                        "best_combo": combo_val,
                        "overtakes": passes_val,
                        "near_misses": near_val,
                    }
                else:
                    existing["score"] = max(int(existing["score"]), score_val)  # type: ignore[arg-type]
                    existing["best_combo"] = max(float(existing["best_combo"]), combo_val)  # type: ignore[arg-type]
                    existing["overtakes"] = max(int(existing["overtakes"]), passes_val)  # type: ignore[arg-type]
                    existing["near_misses"] = max(int(existing["near_misses"]), near_val)  # type: ignore[arg-type]
                    if car_val and not existing.get("car"):
                        existing["car"] = car_val

            for db_row in state.leaderboard_db.get_overtake_session(session_id=sid, limit=50):
                _merge_ot(db_row)
            for live_row in live_overtakes.values():
                row_sid = str(live_row.get("session_id") or "")
                row_gid = str(live_row.get("group_id") or "")
                if row_sid == sid or (group_id and row_gid == group_id):
                    _merge_ot(live_row)

            ot_drivers = sorted(
                ot_by_rig.values(),
                key=lambda d: (
                    int(d["score"]),  # type: ignore[arg-type]
                    float(d["best_combo"]),  # type: ignore[arg-type]
                    int(d["overtakes"]),  # type: ignore[arg-type]
                ),
                reverse=True,
            )

            is_nohesi_session = bool(
                group_obj and (group_obj.mode == "nohesi" or getattr(group_obj, "overtake_enabled", False))
            ) or (bool(ot_drivers) and not lap_standings)

            if is_nohesi_session and ot_drivers:
                nohesi_standings: dict[str, object] = {
                    "session_id": sid,
                    "track": (
                        (s_info.get("track") if s_info else None)
                        or (group_obj.track if group_obj else None)
                        or "Highway"
                    ),
                    "group_name": (
                        (s_info.get("group_name") if s_info else None)
                        or (group_obj.name if group_obj else None)
                        or "No Hesi Session"
                    ),
                    "mode": "nohesi",
                    "overtake_enabled": True,
                    "drivers": ot_drivers,
                }
                bg_tasks.add_task(notify_session_podium, str(webhook_url), nohesi_standings)
            elif lap_standings:
                bg_tasks.add_task(notify_session_podium, str(webhook_url), lap_standings)

    def _reuse_or_start_session(
        track: str,
        group_name: str,
        group_id: str | None,
        rig_ids: list[str],
        track_layout: str | None = None,
        mode: str = "racing",
        bg_tasks: BackgroundTasks | None = None,
    ) -> str:
        """Reuse an existing pre-registered or recently started active session, or create a new one."""
        recent_sid = state.get_recent_active_session(
            group_id=group_id,
            rig_ids=rig_ids,
            max_age_sec=10.0,
        )
        if recent_sid:
            for rid in rig_ids:
                state.update_rig_field(rid, "show_qr", False)
            return recent_sid

        existing_sid: str | None = None
        for rid in rig_ids:
            r_obj = state.get_rig(rid)
            if r_obj and r_obj.get("current_session_id"):
                cand = str(r_obj["current_session_id"])
                s_meta = state.leaderboard_db.get_ridge_session(cand)
                if s_meta and s_meta.get("status") in ("created", "registered", "receiving", "local_only"):
                    existing_sid = cand
                    break

        if existing_sid:
            sid = state.start_race_session(
                track=track,
                group_name=group_name,
                group_id=group_id,
                rig_ids=rig_ids,
                session_id=existing_sid,
                track_layout=track_layout,
                mode=mode,
            )
        else:
            sid = state.start_race_session(
                track=track,
                group_name=group_name,
                group_id=group_id,
                rig_ids=rig_ids,
                track_layout=track_layout,
                mode=mode,
            )
            ridge_svc = getattr(state, "ridge_service", None)
            if ridge_svc and getattr(state.settings, "ridge_auto_sync", True) and getattr(state.settings, "ridge_api_key", None):
                if bg_tasks:
                    bg_tasks.add_task(
                        ridge_svc.register_session_tokens,
                        sid,
                        rig_ids,
                        None,
                        group_id,
                        group_name,
                        track,
                        track_layout,
                        False,  # Don't show QR on top of launching race
                    )
        # Hide QR on rigs now that the race is launching
        for rid in rig_ids:
            state.update_rig_field(rid, "show_qr", False)
        return sid

    @router.post("/command")
    async def send_command(command: Command, background_tasks: BackgroundTasks) -> dict[str, str]:
        """Send a command to a single rig."""
        rig = state.get_rig(command.rig_id)
        if not rig:
            return {"status": "error", "message": "Rig not found"}

        was_active = rig.get("status") in ("racing", "ready") or bool(rig.get("current_session_id"))
        new_status = action_status_map.get(command.action)
        if new_status:
            state.update_rig_field(command.rig_id, "status", new_status)
        if command.action in ("LAUNCH_RACE", "KILL_RACE", "SETUP_MODE"):
            state.update_rig_field(command.rig_id, "last_lap_count", 0)
            state.update_rig_field(command.rig_id, "race_armed", False)

        if command.action == "KILL_RACE":
            state.update_rig_field(command.rig_id, "kill_requested_at", time.time())
            detached_only, finished_sids = state.detach_rig_from_session(command.rig_id)
            if finished_sids:
                _check_and_notify_podiums(finished_sids, background_tasks)
            if detached_only or finished_sids or was_active:
                background_tasks.add_task(
                    send_debug_notification,
                    state.settings,
                    "race_stop",
                    f"🛑 Race Stopped — {command.rig_id}",
                    f"Dispatched `KILL_RACE` to **{command.rig_id}**.",
                    None,
                    {"Rigs": _format_rigs_with_drivers([command.rig_id])},
                    {
                        "Sessions Finished": (
                            ", ".join(finished_sids)
                            if finished_sids
                            else ("Detached (session still active)" if detached_only else "None")
                        )
                    },
                )
        elif command.action == "LAUNCH_RACE":
            # Clear any previous kill guard so the sled's "racing" heartbeat
            # isn't blocked — we're intentionally starting/rejoining a race.
            state.update_rig_field(command.rig_id, "kill_requested_at", None)
            rig_group = next((g for g in state.get_groups() if command.rig_id in g.rig_ids), None)
            track = command.track or (rig_group.track if rig_group else "monza")
            t_layout = rig_group.track_layout if rig_group else None
            gname = rig_group.name if rig_group else f"Solo ({command.rig_id})"
            gid = rig_group.id if rig_group else None
            existing_live_sid = (
                state.attach_rig_to_active_session(rig_group.id, command.rig_id)
                if rig_group
                else None
            )
            if existing_live_sid:
                sid = existing_live_sid
                state.update_rig_field(command.rig_id, "show_qr", False)
            else:
                sid = _reuse_or_start_session(
                    track=track,
                    group_name=gname,
                    group_id=gid,
                    rig_ids=[command.rig_id],
                    track_layout=t_layout,
                    mode=rig_group.mode if rig_group else "solo",
                    bg_tasks=background_tasks,
                )
            if state.mark_session_start_notified(sid):
                background_tasks.add_task(
                    send_debug_notification,
                    state.settings,
                    "race_start",
                    f"🟢 Race Launched — {command.rig_id}",
                    f"Launching race on **{command.rig_id}** at **{track}**.",
                    {"Track": track, "Car": str(rig.get("selected_car") or command.car or "N/A")},
                    {"Rigs": _format_rigs_with_drivers([command.rig_id]), "UUID": str(rig.get("driver_uuid") or "N/A")},
                    {"Session ID": sid, "Group": gname},
                )

        if command.action == "SETUP_MODE":
            state.update_rig_field(command.rig_id, "selected_car", None)
            logger.info("Clearing selection for rig %s", command.rig_id)

        # Web kiosks don't have a TCP listener
        if rig.get("ip") == "web-kiosk":
            return {"status": "success", "message": f"Web kiosk {command.rig_id} updated"}

        payload = _prepare_payload(command, rig)
        if command.action == "LAUNCH_RACE":
            rig_group = next((g for g in state.get_groups() if command.rig_id in g.rig_ids), None)
            if rig_group:
                server_conn = _resolve_server_connection(rig_group) if rig_group.mode != "solo" else None
                _apply_group_launch_settings(payload, rig_group, server_conn)
        background_tasks.add_task(dispatch_command, str(rig["ip"]), COMMAND_PORT, payload)
        return {"status": "success", "message": f"Command dispatched to {command.rig_id}"}

    @router.post("/command/global")
    async def send_global_command(command: Command, background_tasks: BackgroundTasks) -> dict[str, object]:
        """Send a command to all registered rigs."""
        responses: list[str] = []
        new_status = action_status_map.get(command.action, "idle")

        if command.action == "LAUNCH_RACE":
            all_rids = [str(r["rig_id"]) for r in state.get_rigs()]
            track = command.track or "monza"
            sid = _reuse_or_start_session(track=track, group_name="Global Race", group_id=None, rig_ids=all_rids, mode="racing", bg_tasks=background_tasks)
            if state.mark_session_start_notified(sid):
                background_tasks.add_task(
                    send_debug_notification,
                    state.settings,
                    "race_start",
                    "🟢 Global Race Launched",
                    f"Launching global race across **{len(all_rids)}** rig(s) at **{track}**.",
                    {"Track": track},
                    {"Rigs": _format_rigs_with_drivers(all_rids)},
                    {"Session ID": sid, "Group": "Global Race"},
                )
        elif command.action == "KILL_RACE":
            all_rigs = state.get_rigs()
            all_rids = [str(r["rig_id"]) for r in all_rigs]
            was_any_active = any(
                r.get("status") in ("racing", "ready") or bool(r.get("current_session_id"))
                for r in all_rigs
            )
            finished_sids = state.finish_race_session()
            srv_mgr = _get_server_manager()
            if srv_mgr is not None and hasattr(srv_mgr, "stop_all"):
                await asyncio.to_thread(srv_mgr.stop_all)
                state.server_status = "offline"
            _check_and_notify_podiums(finished_sids, background_tasks)
            if finished_sids or was_any_active:
                background_tasks.add_task(
                    send_debug_notification,
                    state.settings,
                    "race_stop",
                    "🛑 Global Race Stopped",
                    "Dispatched global `KILL_RACE` to all rigs.",
                    None,
                    {"Rigs": _format_rigs_with_drivers(all_rids)},
                    {"Sessions Finished": ", ".join(finished_sids) if finished_sids else "None"},
                )

        for rig in state.get_rigs():
            rig_id = str(rig["rig_id"])

            if command.action in ("LAUNCH_RACE", "KILL_RACE", "SETUP_MODE"):
                state.update_rig_field(rig_id, "last_lap_count", 0)
                state.update_rig_field(rig_id, "race_armed", False)

            if command.action == "SETUP_MODE":
                state.update_rig_field(rig_id, "selected_car", None)
                state.update_rig_field(rig_id, "status", "setup")

            if rig.get("ip") == "web-kiosk":
                state.update_rig_field(rig_id, "status", new_status)
                if command.action == "KILL_RACE":
                    state.update_rig_field(rig_id, "kill_requested_at", time.time())
                elif command.action == "LAUNCH_RACE":
                    state.update_rig_field(rig_id, "kill_requested_at", None)
                responses.append(f"Web {rig_id}")
            else:
                state.update_rig_field(rig_id, "status", new_status)
                if command.action == "KILL_RACE":
                    state.update_rig_field(rig_id, "kill_requested_at", time.time())
                elif command.action == "LAUNCH_RACE":
                    state.update_rig_field(rig_id, "kill_requested_at", None)
                payload = _prepare_payload(command, rig)
                background_tasks.add_task(dispatch_command, str(rig["ip"]), COMMAND_PORT, payload)
                responses.append(f"Sled {rig_id}")

        return {"status": "success", "rigs_notified": responses}

    @router.post("/command/kill_all")
    async def kill_all_sessions(background_tasks: BackgroundTasks) -> dict[str, object]:
        """Global Panic Kill Switch: immediately aborts all races across all rigs."""
        cmd = Command(rig_id="ALL", action="KILL_RACE")
        return await send_global_command(cmd, background_tasks)

    @router.post("/command/group/{group_id}")
    async def send_group_command(
        group_id: str, command: Command, background_tasks: BackgroundTasks
    ) -> dict[str, object]:
        """Send a command to all rigs in a specific group."""
        group = state.get_group(group_id)
        if not group:
            return {"status": "error", "message": "Group not found"}

        responses: list[str] = []
        new_status = action_status_map.get(command.action, "idle")

        # Resolve server IP + port + CSP metadata for server-backed sessions (racing & nohesi)
        uses_server = group.mode != "solo"
        server_conn = (
            _resolve_server_connection(group)
            if (command.action == "LAUNCH_RACE" and uses_server)
            else None
        )

        # For KILL_RACE, explicitly mark ALL rigs in this group AND any rigs still
        # attached to this group's active session (even if moved to another group) as idle.
        kill_rig_ids: list[str] = list(group.rig_ids)
        if command.action == "KILL_RACE":
            active_sess_rigs = (
                state.get_active_session_rigs(group.id)
                if hasattr(state, "get_active_session_rigs")
                else []
            )
            kill_rig_ids = list(dict.fromkeys([*group.rig_ids, *active_sess_rigs]))
            kill_rig_objs = [r for rid in kill_rig_ids if (r := state.get_rig(rid)) is not None]
            was_any_active = bool(active_sess_rigs) or any(
                r.get("status") in ("racing", "ready") or bool(r.get("current_session_id"))
                for r in kill_rig_objs
            )
            for rid in kill_rig_ids:
                state.update_rig_field(rid, "status", "idle")
                state.update_rig_field(rid, "kill_requested_at", time.time())
                state.update_rig_field(rid, "last_lap_count", 0)
                state.update_rig_field(rid, "race_armed", False)
            finished_sids = state.finish_race_session(rig_ids=kill_rig_ids, group_id=group.id)
            srv_mgr = _get_server_manager()
            if (
                srv_mgr is not None
                and hasattr(srv_mgr, "stop_server")
                and group_id in getattr(srv_mgr, "_servers", {})
            ):
                await asyncio.to_thread(srv_mgr.stop_server, group_id)
                if hasattr(srv_mgr, "get_servers"):
                    remaining = srv_mgr.get_servers()
                    any_running = any(s.get("status") == "running" for s in remaining)
                    state.server_status = "online" if any_running else "offline"
                else:
                    state.server_status = "offline"
            _check_and_notify_podiums(finished_sids, background_tasks)
            if finished_sids or was_any_active:
                background_tasks.add_task(
                    send_debug_notification,
                    state.settings,
                    "race_stop",
                    f"🛑 Group Race Stopped — {group.name}",
                    f"Stopped race for group **{group.name}** ({len(kill_rig_ids)} rigs).",
                    {"Track": group.track},
                    {"Rigs": _format_rigs_with_drivers(kill_rig_ids)},
                    {"Group": group.name, "Sessions Finished": ", ".join(finished_sids) if finished_sids else "None"},
                )
            logger.info("KILL_RACE: set %d rigs to idle for group '%s'", len(kill_rig_ids), group.name)
        elif command.action == "LAUNCH_RACE":
            for rid in group.rig_ids:
                state.update_rig_field(rid, "kill_requested_at", None)
                state.update_rig_field(rid, "last_lap_count", 0)
                state.update_rig_field(rid, "race_armed", False)
            track = command.track or group.track or "monza"
            sid = _reuse_or_start_session(
                track=track,
                group_name=group.name,
                group_id=group.id,
                rig_ids=list(group.rig_ids),
                track_layout=group.track_layout,
                mode=group.mode,
                bg_tasks=background_tasks,
            )
            if state.mark_session_start_notified(sid):
                background_tasks.add_task(
                    send_debug_notification,
                    state.settings,
                    "race_start",
                    f"🟢 Group Race Launched — {group.name}",
                    f"Launching **{group.mode}** session for group **{group.name}** at **{track}**.",
                    {"Track": track, "Layout": group.track_layout or "default", "Weather": group.weather},
                    {"Rigs": _format_rigs_with_drivers(list(group.rig_ids))},
                    {"Session ID": sid, "Group": group.name, "Mode": group.mode},
                )
            logger.info("LAUNCH_RACE: cleared kill guard, started session, and reset lap counts for %d rigs in group '%s'", len(group.rig_ids), group.name)


        mp_rig_idx = 0
        dispatch_rigs = (
            [r for rid in kill_rig_ids if (r := state.get_rig(rid)) is not None]
            if command.action == "KILL_RACE"
            else state.get_group_rigs(group_id)
        )
        for rig in dispatch_rigs:
            rig_id = str(rig["rig_id"])

            if command.action == "SETUP_MODE":
                state.update_rig_field(rig_id, "selected_car", None)
                state.update_rig_field(rig_id, "last_lap_count", 0)
                state.update_rig_field(rig_id, "race_armed", False)
                state.update_rig_field(rig_id, "status", "setup")

            if rig.get("ip") == "web-kiosk":
                state.update_rig_field(rig_id, "status", new_status)
                responses.append(f"Web {rig_id}")
            else:
                state.update_rig_field(rig_id, "status", new_status)
                payload = _prepare_payload(command, rig)
                # Inject group settings for LAUNCH_RACE
                if command.action == "LAUNCH_RACE":
                    _apply_group_launch_settings(payload, group, server_conn)
                if command.action == "LAUNCH_RACE" and uses_server and mp_rig_idx > 0:
                    background_tasks.add_task(
                        _dispatch_command_delayed,
                        str(rig["ip"]),
                        COMMAND_PORT,
                        payload,
                        round(mp_rig_idx * 0.35, 2),
                    )
                else:
                    background_tasks.add_task(dispatch_command, str(rig["ip"]), COMMAND_PORT, payload)
                if command.action == "LAUNCH_RACE" and uses_server:
                    mp_rig_idx += 1
                responses.append(f"Sled {rig_id}")

        return {"status": "success", "group": group.name, "rigs_notified": responses}

    return router
