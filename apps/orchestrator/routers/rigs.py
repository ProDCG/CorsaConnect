"""Rig discovery and status endpoints."""

from __future__ import annotations

import logging
import time

from fastapi import APIRouter, BackgroundTasks, Request
from pydantic import BaseModel

from apps.orchestrator.services.discord import format_lap_time, send_debug_notification
from apps.orchestrator.services.leaderboard_db import is_unregistered_rig_driver
from apps.orchestrator.state import AppState
from shared.models import LeaderboardEntry, RigStatusUpdate

logger = logging.getLogger("ridge.rigs")

router = APIRouter(tags=["rigs"])


def _parse_lap_time_ms(raw: object) -> int | None:
    """Parse a lap time value into milliseconds.

    Handles:
      - int/float already in ms (if >= 1000 or integer)
      - float seconds (if float < 1000)
      - String formats:
          - "HH:MM:SS.ffffff" or "HH:MM:SS.mmm"
          - "HH:MM:SS"
          - "MM:SS.mmm" or "MM:SS:mmm"
          - "MM:SS"
          - "SS.mmm" or "SS"
    """
    if raw is None:
        return None

    # Numeric handling
    if isinstance(raw, (int, float)):
        v = float(raw)
        if v <= 0:
            return None
        # If integer or >= 1000, it's ms (e.g. 105320 ms or 8500 ms drag)
        if isinstance(raw, int) or v >= 1000:
            return int(v)
        # If float < 1000, it's seconds (e.g. 8.25s -> 8250 ms, 105.32s -> 105320 ms)
        return int(v * 1000)

    # String parsing
    s = str(raw).strip()
    if not s or s in ("--:--", "0", "0:00.000", "00:00:00", "00:00:00.0000000"):
        return None

    try:
        # Check if plain number in string form
        try:
            val = float(s)
            if val <= 0:
                return None
            if val >= 1000:
                return int(val)
            return int(val * 1000)
        except ValueError:
            pass

        parts = s.split(":")
        if len(parts) == 3:
            # Format could be HH:MM:SS(.mmm) or MM:SS:mmm
            p0 = float(parts[0])
            p1 = float(parts[1])

            # If parts[2] has a dot (e.g., "00:01:45.320"), it is HH:MM:SS.mmm
            if "." in parts[2]:
                p2 = float(parts[2])
                ms = (p0 * 3600 + p1 * 60 + p2) * 1000
                return int(ms) if ms > 0 else None

            # If parts[2] is an integer:
            # If parts[2] >= 60 (e.g. "1:45:320"), it is MM:SS:mmm where parts[2] is milliseconds
            p2_int = int(parts[2])
            if p2_int >= 60:
                ms = (p0 * 60 + p1) * 1000 + p2_int
                return int(ms) if ms > 0 else None

            # Otherwise standard HH:MM:SS (e.g. "00:01:45" or "00:09:12")
            ms = (p0 * 3600 + p1 * 60 + p2_int) * 1000
            return int(ms) if ms > 0 else None

        elif len(parts) == 2:
            # MM:SS.mmm or MM:SS
            m, sec = float(parts[0]), float(parts[1])
            ms = (m * 60 + sec) * 1000
            return int(ms) if ms > 0 else None
        else:
            # SS.mmm or SS
            ms = float(s) * 1000
            return int(ms) if ms > 0 else None
    except (ValueError, IndexError):
        return None


class ModeUpdate(BaseModel):
    """Payload for changing a rig's mode."""

    mode: str  # "lockout" or "freeuse"


class DriverNameUpdate(BaseModel):
    """Payload for setting a rig's driver name."""

    driver_name: str


def create_router(state: AppState) -> APIRouter:
    """Create the rigs router bound to the given application state."""

    @router.get("/rigs")
    async def get_rigs() -> list[dict[str, object]]:
        """Returns all currently discovered or registered rigs."""
        return state.get_rigs()

    @router.post("/rigs/{rig_id}/status")
    async def update_rig_status(
        rig_id: str, update: RigStatusUpdate, request: Request, background_tasks: BackgroundTasks
    ) -> dict[str, str]:
        """Allows kiosks and sleds to register or update their status/selection."""

        # Robust IP discovery
        forwarded = request.headers.get("X-Forwarded-For")
        if forwarded:
            client_ip = forwarded.split(",")[0].strip()
        elif update.ip and update.ip != "127.0.0.1":
            client_ip = update.ip
        else:
            client_ip = request.client.host if request.client else "unknown"

        rig = state.upsert_rig(rig_id, {"ip": client_ip})

        # Status update logic with precedence rules
        if update.status:
            current_status = str(rig.get("status", "idle"))
            new_status = update.status

            # KILL-PENDING GUARD: After KILL_RACE is dispatched, the sled's
            # process watchdog may still see AC running and try to re-promote
            # the rig to 'racing' via heartbeat before the TCP kill arrives.
            # Block any heartbeat promoting to 'racing' for 10s after kill.
            kill_req_at = rig.get("kill_requested_at")
            if new_status == "racing" and isinstance(kill_req_at, (int, float)):
                elapsed = time.time() - kill_req_at
                if elapsed < 10:
                    logger.debug(
                        "Rig %s: blocking heartbeat promotion to 'racing' "
                        "(kill requested %.1fs ago)",
                        rig_id, elapsed,
                    )
                else:
                    # Guard expired — allow and clear
                    state.update_rig_field(rig_id, "kill_requested_at", None)
                    state.update_rig_field(rig_id, "status", new_status)
                    logger.info("Rig %s -> %s (kill guard expired)", rig_id, new_status)
            elif current_status in ("racing", "ready") and new_status in ("idle", "setup"):
                # Normal downgrade — allow unless very rapid
                last_seen = rig.get("last_seen")
                if isinstance(last_seen, (int, float)) and time.time() - last_seen < 3:
                    logger.debug("Rig %s: blocking heartbeat downgrade %s -> %s (too soon)",
                                  rig_id, current_status, new_status)
                else:
                    state.update_rig_field(rig_id, "status", new_status)
                    # Clear kill guard on natural idle transition
                    state.update_rig_field(rig_id, "kill_requested_at", None)
                    logger.info("Rig %s: %s -> %s (allowed)",
                                 rig_id, current_status, new_status)
            else:
                state.update_rig_field(rig_id, "status", new_status)
                if current_status != new_status:
                    logger.info("Rig %s -> %s", rig_id, new_status)

        # Only accept car selection from explicit selection calls, NOT heartbeats.
        # Heartbeats include cpu_temp/telemetry — car picks never do.
        is_heartbeat = update.cpu_temp is not None or update.telemetry is not None
        if update.selected_car is not None and not is_heartbeat:
            if str(update.selected_car) not in ("", "None"):
                state.update_rig_field(rig_id, "selected_car", update.selected_car)
                logger.info("Rig %s car -> %s (explicit selection)", rig_id, update.selected_car)
            else:
                # Empty string = "Random" — clear the selection
                state.update_rig_field(rig_id, "selected_car", None)
                logger.info("Rig %s car -> Random (cleared)", rig_id)
        if update.cpu_temp:
            state.update_rig_field(rig_id, "cpu_temp", update.cpu_temp)
        if update.telemetry:
            state.update_rig_field(rig_id, "telemetry", update.telemetry)

            # Leaderboard: capture lap completions atomically to avoid duplicate lap processing
            current_status = str(rig.get("status", "idle"))
            completed = update.telemetry.get("completed_laps", 0)

            if current_status == "racing" and isinstance(completed, (int, float)):
                is_new_lap, _prev_laps = state.claim_lap_completion(rig_id, int(completed))
                driver_name_val = str(rig.get("driver_name") or "").strip()
                if is_new_lap and is_unregistered_rig_driver(driver_name_val, rig_id):
                    logger.debug(
                        "Rig %s lap %d completed without a registered driver name — skipping leaderboard",
                        rig_id,
                        completed,
                    )
                elif is_new_lap:
                    rig_group = next(
                        (g for g in state.get_groups() if rig_id in g.rig_ids), None
                    )
                    should_record_lap = True

                    # Resolve the rig's active session carefully so stray post-stop laps or
                    # reassigned rigs never pollute a finished session or another group's track.
                    rig_sid = str(rig.get("current_session_id") or "").strip()
                    session_obj = (
                        state.get_session(rig_sid)
                        if (rig_sid and hasattr(state, "get_session"))
                        else None
                    )
                    if isinstance(session_obj, dict):
                        if session_obj.get("status") != "racing":
                            logger.debug(
                                "Rig %s lap %d skipped — session %s is %s",
                                rig_id,
                                completed,
                                rig_sid,
                                session_obj.get("status"),
                            )
                            should_record_lap = False
                    elif not rig_sid:
                        found_sess: dict[str, object] | None = None
                        if hasattr(state, "get_all_sessions"):
                            for s_cand in state.get_all_sessions():
                                s_rids = s_cand.get("rig_ids") or []
                                if (
                                    s_cand.get("status") == "racing"
                                    and isinstance(s_rids, (list, tuple, set))
                                    and rig_id in s_rids
                                ):
                                    found_sess = s_cand
                                    break
                        if found_sess is not None:
                            rig_sid = str(found_sess.get("session_id") or "").strip()
                            session_obj = found_sess
                        else:
                            latest_sid = (
                                state.get_latest_session_id()
                                if hasattr(state, "get_latest_session_id")
                                else None
                            )
                            latest_sess = (
                                state.get_session(latest_sid)
                                if (latest_sid and hasattr(state, "get_session"))
                                else None
                            )
                            if rig.get("kill_requested_at") or (
                                isinstance(latest_sess, dict)
                                and latest_sess.get("status") != "racing"
                            ):
                                logger.debug(
                                    "Rig %s lap %d skipped — no active session (post-stop/finished)",
                                    rig_id,
                                    completed,
                                )
                                should_record_lap = False
                            else:
                                rig_sid = rig_group.id if rig_group else "session"

                    session_group = None
                    eff_group = rig_group
                    session_mode = "racing"
                    if should_record_lap:
                        if isinstance(session_obj, dict) and session_obj.get("group_id"):
                            session_group = state.get_group(str(session_obj.get("group_id")))
                        eff_group = session_group or rig_group
                        session_mode = str(
                            (session_obj.get("mode") if isinstance(session_obj, dict) else None)
                            or (eff_group.mode if eff_group else "racing")
                        ).strip().lower()
                        if session_mode == "nohesi" or (
                            eff_group is not None
                            and getattr(eff_group, "overtake_enabled", False)
                            and getattr(eff_group, "ai_mode", "") == "traffic"
                        ):
                            logger.debug(
                                "Rig %s lap %d skipped — No Hesi / traffic session",
                                rig_id,
                                completed,
                            )
                            should_record_lap = False

                    if should_record_lap:
                        # Lap validation check (reject out-laps and cut laps)
                        is_valid = update.telemetry.get("last_lap_valid")
                        if is_valid is None:
                            is_valid = update.telemetry.get("is_lap_valid", True)

                        track_name = (
                            (str(session_obj.get("track") or "") if isinstance(session_obj, dict) else "")
                            or (eff_group.track if eff_group else None)
                        )
                        track_layout = (
                            (str(session_obj.get("track_layout") or "") if isinstance(session_obj, dict) else "")
                            or (eff_group.track_layout if eff_group else None)
                        )
                        group_name = (
                            (str(session_obj.get("group_name") or "") if isinstance(session_obj, dict) else "")
                            or (eff_group.name if eff_group else None)
                        )
                        active_sid = rig_sid
                        car_val = str(rig.get("selected_car") or "")

                        # Parse lap time from telemetry
                        lap_time_ms: int | None = None
                        raw_time = update.telemetry.get("last_lap_time")
                        if raw_time is not None:
                            lap_time_ms = _parse_lap_time_ms(raw_time)

                        if is_valid is False or is_valid == 0:
                            logger.info("Rig %s lap %d completed but marked INVALID (out-lap/cut) — skipping leaderboard", rig_id, completed)
                            # Record invalid lap in raw laps DB if lap_time_ms is valid so it can be synced/inspected
                            inv_recorded = True
                            if lap_time_ms and lap_time_ms > 0:
                                inv_entry = LeaderboardEntry(
                                    rig_id=rig_id,
                                    driver_name=str(rig.get("driver_name", "")) or None,
                                    driver_email=str(rig.get("driver_email", "")) or None,
                                    driver_uuid=str(rig.get("driver_uuid", "")) or None,
                                    car=car_val,
                                    track=track_name,
                                    track_layout=track_layout,
                                    group_name=group_name,
                                    lap=int(completed),
                                    lap_time_ms=lap_time_ms,
                                    session_id=active_sid,
                                    is_valid=False,
                                )
                                inv_recorded, _ = state.record_lap_atomic(inv_entry)
                            if inv_recorded:
                                # Optional Discord debug notification for invalid lap
                                background_tasks.add_task(
                                    send_debug_notification,
                                    state.settings,
                                    "invalid_lap",
                                    f"⚠️ Invalid Lap Completed ({rig_id})",
                                    f"Lap #{int(completed)} on **{rig_id}** was marked invalid (cut/out-lap).",
                                    {
                                        "Lap": int(completed),
                                        "Lap Time": format_lap_time(lap_time_ms),
                                        "Car": car_val or "N/A",
                                        "Track": track_name or "N/A",
                                        "Valid": "False",
                                    },
                                    {
                                        "Rig": rig_id,
                                        "Driver": str(rig.get("driver_name") or "Unassigned"),
                                        "UUID": str(rig.get("driver_uuid") or "N/A"),
                                    },
                                    {
                                        "Session ID": active_sid,
                                        "Group": group_name or "N/A",
                                    },
                                )
                            else:
                                logger.debug(
                                    "Rig %s invalid lap %d (%s ms) already recorded — skipping duplicate",
                                    rig_id,
                                    completed,
                                    lap_time_ms,
                                )
                        else:
                            if lap_time_ms and lap_time_ms > 0:
                                entry = LeaderboardEntry(
                                    rig_id=rig_id,
                                    driver_name=str(rig.get("driver_name", "")) or None,
                                    driver_email=str(rig.get("driver_email", "")) or None,
                                    driver_uuid=str(rig.get("driver_uuid", "")) or None,
                                    car=car_val,
                                    track=track_name,
                                    track_layout=track_layout,
                                    group_name=group_name,
                                    lap=int(completed),
                                    lap_time_ms=lap_time_ms,
                                    session_id=active_sid,
                                    is_valid=True,
                                )
                                recorded, prev_best_ms = state.record_lap_atomic(entry)
                                if not recorded:
                                    logger.debug(
                                        "Rig %s lap %d (%d ms) already recorded (e.g. via UDP bridge) — skipping duplicate",
                                        rig_id,
                                        completed,
                                        lap_time_ms,
                                    )
                                else:
                                    logger.info(
                                        "Recorded lap for %s (driver: %s): lap %d, time: %d ms",
                                        rig_id, entry.driver_name, completed, lap_time_ms
                                    )

                                    # Send Discord Debug Notification for completed lap if enabled
                                    background_tasks.add_task(
                                        send_debug_notification,
                                        state.settings,
                                        "lap_complete",
                                        f"⏱️ Lap #{int(completed)} Completed — {rig_id}",
                                        f"**{entry.driver_name or rig_id}** completed lap #{int(completed)} in **{format_lap_time(lap_time_ms)}**.",
                                        {
                                            "Lap Time": format_lap_time(lap_time_ms),
                                            "Lap #": int(completed),
                                            "Car": entry.car or "N/A",
                                            "Track": track_name or "N/A",
                                            "Valid": "True",
                                        },
                                        {
                                            "Rig": rig_id,
                                            "Driver": entry.driver_name or "Unassigned",
                                            "UUID": entry.driver_uuid or "N/A",
                                        },
                                        {
                                            "Session ID": active_sid,
                                            "Group": group_name or "N/A",
                                        },
                                    )

                                    # Auto-sync lap batch to Ridge API if enabled
                                    if getattr(state.settings, "ridge_auto_sync", True) and getattr(state.settings, "ridge_api_key", None):
                                        ridge_svc = getattr(state, "ridge_service", None)
                                        if ridge_svc:
                                            background_tasks.add_task(ridge_svc.sync_session_laps, active_sid, False)

                                    # Check Discord notification for new all-time track record
                                    webhook_url = getattr(state.settings, "discord_webhook_url", None)
                                    notify_records = getattr(state.settings, "discord_notify_records", True)
                                    if webhook_url and notify_records and track_name:
                                        if prev_best_ms is None or lap_time_ms < prev_best_ms:
                                            from apps.orchestrator.services.discord import notify_track_record
                                            background_tasks.add_task(
                                                notify_track_record,
                                                str(webhook_url),
                                                entry.driver_name or "",
                                                track_name,
                                                entry.car or "",
                                                lap_time_ms,
                                                rig_id,
                                                prev_best_ms,
                                            )

        # Service connectivity indicators
        if update.simhub_connected is not None:
            state.update_rig_field(rig_id, "simhub_connected", update.simhub_connected)
        if update.mumble_connected is not None:
            state.update_rig_field(rig_id, "mumble_connected", update.mumble_connected)
        if update.steam_connected is not None:
            state.update_rig_field(rig_id, "steam_connected", update.steam_connected)
        if update.moza_connected is not None:
            state.update_rig_field(rig_id, "moza_connected", update.moza_connected)
        if update.simcube_connected is not None:
            state.update_rig_field(rig_id, "simcube_connected", update.simcube_connected)

        return {"status": "success"}

    @router.get("/rigs/{rig_id}/mode")
    async def get_rig_mode(rig_id: str) -> dict[str, object]:
        """Get a rig's current mode (lockout/freeuse) and status."""
        rig = state.get_rig(rig_id)
        if not rig:
            return {"mode": "lockout", "status": "unknown", "car_pool": []}

        # Find which group this rig belongs to, and use that group's car_pool
        car_pool: list[str] = list(state.car_pool)  # fallback to global
        session_duration_min: int = 30  # default
        for g in state.get_groups():
            if rig_id in g.rig_ids:
                car_pool = list(g.car_pool)
                session_duration_min = g.session_duration_min
                break

        return {
            "mode": rig.get("mode", "lockout"),
            "status": rig.get("status", "idle"),
            "selected_car": rig.get("selected_car"),
            "car_pool": car_pool,
            "session_duration_min": session_duration_min,
            "driver_name": rig.get("driver_name"),
            "driver_uuid": rig.get("driver_uuid"),
            "checkin_url": rig.get("checkin_url"),
            "checkin_status": rig.get("checkin_status"),
            "show_qr": bool(rig.get("show_qr", False)),
        }

    @router.post("/rigs/{rig_id}/mode")
    async def set_rig_mode(rig_id: str, update: ModeUpdate) -> dict[str, str]:
        """Toggle a rig between lockout and freeuse mode."""
        rig = state.get_rig(rig_id)
        if not rig:
            return {"status": "error", "message": "Rig not found"}
        state.update_rig_field(rig_id, "mode", update.mode)
        logger.info("Rig %s mode -> %s", rig_id, update.mode)
        return {"status": "success", "mode": update.mode}

    @router.post("/rigs/{rig_id}/driver_name")
    async def set_driver_name(rig_id: str, update: DriverNameUpdate) -> dict[str, str]:
        """Set or clear the display name for the driver on this rig."""
        clean_name = update.driver_name.strip() if update.driver_name else ""
        rig = state.get_rig(rig_id)
        if not clean_name:
            # Explicit unbind from admin UI: clear driver fields and persistently mark check-ins as unbound
            state.leaderboard_db.mark_rig_checkins_unbound(rig_id=rig_id)
            if not rig:
                state.upsert_rig(
                    rig_id,
                    {
                        "driver_name": None,
                        "driver_email": None,
                        "driver_uuid": None,
                        "checkin_status": None,
                        "driver_unbound": True,
                    },
                )
            else:
                state.update_rig_field(rig_id, "driver_name", None)
                state.update_rig_field(rig_id, "driver_email", None)
                state.update_rig_field(rig_id, "driver_uuid", None)
                state.update_rig_field(rig_id, "checkin_status", None)
                state.update_rig_field(rig_id, "driver_unbound", True)
            logger.info("Rig %s driver unbound by operator", rig_id)
            return {"status": "success", "driver_name": ""}

        if not rig:
            state.upsert_rig(rig_id, {"driver_name": clean_name, "driver_unbound": False})
        else:
            state.update_rig_field(rig_id, "driver_name", clean_name)
            state.update_rig_field(rig_id, "driver_unbound", False)
        logger.info("Rig %s driver_name -> %s", rig_id, clean_name)
        return {"status": "success", "driver_name": clean_name}

    @router.post("/rigs/{rig_id}/spectate")
    async def spectate_rig(rig_id: str, action: str) -> dict[str, str]:
        """Send a spectate command to a rig (camera cycling, etc)."""
        rig = state.get_rig(rig_id)
        if not rig or not rig.get("ip"):
            return {"status": "error", "message": "Rig not found or no IP"}
        
        import socket
        import json
        from shared.constants import COMMAND_PORT
        
        try:
            # Connect to the sled agent's command port
            with socket.create_connection((str(rig.get("ip")), COMMAND_PORT), timeout=2) as s:
                payload = {"action": "SPECTATE_ACTION", "spectate_action": action}
                s.sendall(json.dumps(payload).encode("utf-8") + b"\n")
            return {"status": "success", "message": f"Sent {action} to {rig_id}"}
        except Exception as e:
            logger.error("Failed to send spectate command to %s: %s", rig_id, e)
            return {"status": "error", "message": str(e)}

    return router

