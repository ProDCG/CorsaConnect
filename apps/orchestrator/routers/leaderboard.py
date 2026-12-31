"""Leaderboard and lobby endpoints."""

from __future__ import annotations

import random
import re
import time
import uuid

from fastapi import APIRouter, Query, Request

from apps.orchestrator.state import AppState
from shared.models import LeaderboardEntry

router = APIRouter(tags=["leaderboard"])

_BOT_OR_SPECTATOR_RE = re.compile(r"^(?:spectator|traffic|ai|bot)(?:$|[\s_\-\d])", re.IGNORECASE)


def _is_excluded_driver(name: object) -> bool:
    s = str(name or "").strip()
    return bool(s) and bool(_BOT_OR_SPECTATOR_RE.match(s))


def create_router(state: AppState) -> APIRouter:
    """Create the leaderboard/lobby router bound to the given application state."""

    @router.get("/leaderboard")
    async def get_leaderboard(
        track: str | None = Query(None),
        car: str | None = Query(None),
        weather: str | None = Query(None),
        time_window: str | None = Query(None),
        session_id: str | None = Query(None),
        group: str | None = Query(None),
        view: str | None = Query(None),  # "recent", "session_best", "all_best", "today", "filtered"
        sort_desc: bool = Query(False),
    ) -> list[LeaderboardEntry]:
        """Full leaderboard data for the admin dashboard.

        Supports filtering by track, car, weather, time_window, session_id, group, or view modes:
          - "today"        → best laps from today
          - "recent"       → most recent session's raw laps
          - "session_best" → peak performance per driver (current session)
          - "all_best"     → peak performance per driver (all sessions)
          - "filtered"     → multi-parameter filter (track, car, weather, time_window)
        """
        if view == "filtered" or car or weather or time_window:
            return state.leaderboard_db.get_filtered_leaderboard(
                track=track, car=car, weather=weather, time_window=time_window
            )
        if view == "today":
            return state.leaderboard_db.get_today_best(track=track, sort_desc=sort_desc)
        if view == "session_best":
            return state.leaderboard_db.get_session_best(session_id=session_id)
        if view == "all_best":
            return state.leaderboard_db.get_session_best_all(track=track, sort_desc=sort_desc)
        if view == "recent":
            return state.leaderboard_db.get_recent_session()
        if session_id:
            return state.leaderboard_db.get_by_session(session_id)
        if track:
            return state.leaderboard_db.get_by_track(track)
        return state.leaderboard

    @router.get("/leaderboard/laps")
    async def get_raw_laps(
        track: str | None = Query(None),
        car: str | None = Query(None),
        driver_name: str | None = Query(None),
        is_valid: bool | None = Query(None),
        limit: int = Query(150),
        offset: int = Query(0),
    ) -> list[LeaderboardEntry]:
        """Return list of all recorded laps with telemetry details."""
        return state.leaderboard_db.get_raw_laps(
            track=track, car=car, driver_name=driver_name, is_valid=is_valid, limit=limit, offset=offset
        )

    @router.post("/leaderboard/laps/{record_id}/toggle_valid")
    async def toggle_lap_valid(record_id: int) -> dict[str, object]:
        """Toggle lap validity (e.g. invalidate track-limit violations or restore)."""
        success = state.leaderboard_db.toggle_lap_validity(record_id)
        if success:
            return {"status": "success", "record_id": record_id}
        return {"status": "error", "message": "Record not found"}

    @router.delete("/leaderboard")
    async def clear_leaderboard() -> dict[str, str]:
        """Clear all leaderboard data."""
        state.leaderboard_db.clear_leaderboard()
        # Also clear in-memory state if tracking recent session laps
        state.leaderboard = []
        return {"status": "success"}

    @router.delete("/leaderboard/{record_id}")
    async def delete_leaderboard_record(record_id: int) -> dict[str, str]:
        """Delete a single leaderboard record by ID."""
        if state.leaderboard_db.delete_record(record_id):
            return {"status": "success"}
        return {"status": "error", "message": "Record not found"}

    @router.post("/leaderboard/delete_entry")
    async def delete_entry_by_match(payload: dict[str, object]) -> dict[str, str]:
        """Delete an entry by ID or by rig/track/session/lap_time criteria."""
        rig_id = str(payload.get("rig_id") or "")
        track = str(payload.get("track") or "") or None
        session_id = str(payload.get("session_id") or "") or None
        lap_time_ms = payload.get("lap_time_ms")
        lap_ms = int(lap_time_ms) if isinstance(lap_time_ms, (int, float)) else None

        if payload.get("id"):
            try:
                rec_id = int(str(payload["id"]))
                if state.leaderboard_db.delete_record(rec_id):
                    return {"status": "success"}
            except ValueError:
                pass

        if state.leaderboard_db.delete_by_match(rig_id=rig_id, track=track, session_id=session_id, lap_time_ms=lap_ms):
            return {"status": "success"}
        return {"status": "error", "message": "Record not found"}

    @router.post("/leaderboard/test_lap")
    async def add_test_lap() -> dict[str, str]:
        """Inject a fake lap for UI testing."""
        import random
        import time
        import uuid
        from apps.orchestrator.services.content_scanner import scan_cars, scan_tracks
        
        content_folder = state.settings.content_folder
        cars = [c.id for c in scan_cars(content_folder)]
        tracks = [t.id for t in scan_tracks(content_folder)]
        
        if not cars:
            cars = ["ks_ferrari_488_gt3"]
        if not tracks:
            tracks = ["spa"]
            
        car = random.choice(cars)
        track = random.choice(tracks)
        
        entry = LeaderboardEntry(
            rig_id=f"RIG-{random.randint(1, 8):02d}",
            driver_name=random.choice(["Mason", "Alex", "Jordan", "Taylor", "Riley", "Casey", "Morgan", "Drew"]),
            car=car,
            track=track,
            group_name="Test Group",
            lap=random.randint(1, 10),
            lap_time_ms=random.randint(120_000, 160_000),
            session_id=str(uuid.uuid4())[:8],
            timestamp=time.time(),
        )
        state.add_leaderboard_entry(entry)
        state.upsert_session_best(entry)
        return {"status": "success"}

    @router.post("/leaderboard/clear_session")
    async def clear_session(payload: dict[str, object] | None = None) -> dict[str, str]:
        """Clear active/recent session(s) from display."""
        sid = str(payload.get("session_id")) if payload and payload.get("session_id") else None
        state.clear_active_session(session_id=sid)
        return {"status": "success"}

    def _parse_world_pos(raw: object) -> list[float] | None:
        if not isinstance(raw, (list, tuple)) or len(raw) < 3:
            return None
        try:
            x, y, z = float(raw[0]), float(raw[1]), float(raw[2])
        except (ValueError, TypeError):
            return None
        if abs(x) < 0.001 and abs(y) < 0.001 and abs(z) < 0.001:
            return None
        return [round(x, 2), round(y, 2), round(z, 2)]

    def _resolve_rig_and_group(
        payload: dict[str, object],
        request: Request | None,
    ) -> tuple[str, dict[str, object] | None, str, str, list[str]]:
        driver_name = str(payload.get("driver_name") or "").strip()
        client_ip = ""
        if request is not None:
            client = getattr(request, "client", None)
            host = getattr(client, "host", None) if client is not None else None
            if host:
                client_ip = str(host).strip()

        all_rigs = state.get_rigs()
        rig_id = str(payload.get("rig_id") or "").strip()
        if not rig_id and driver_name:
            d_low = driver_name.lower()
            for r in all_rigs:
                r_dn = str(r.get("driver_name") or "").strip().lower()
                r_id_cand = str(r.get("rig_id") or "").strip()
                if d_low == r_dn or d_low == r_id_cand.lower():
                    rig_id = r_id_cand
                    break
        if not rig_id and client_ip:
            ip_matches = [
                str(r.get("rig_id") or "").strip()
                for r in all_rigs
                if str(r.get("ip") or "").strip() == client_ip and str(r.get("rig_id") or "").strip()
            ]
            if ip_matches and (client_ip not in ("127.0.0.1", "::1", "localhost") or len(ip_matches) == 1):
                rig_id = ip_matches[0]
        if not rig_id and driver_name:
            d_low = driver_name.lower()
            for r in all_rigs:
                r_id_cand = str(r.get("rig_id") or "").strip()
                if r_id_cand and d_low.endswith(r_id_cand.lower()):
                    rig_id = r_id_cand
                    break
        if not rig_id:
            rig_id = driver_name or "UNKNOWN"

        rig_obj = state.get_rig(rig_id)
        group_id = str(payload.get("group_id") or (rig_obj.get("group_id") if rig_obj else "") or "")
        if not group_id and rig_id:
            for g in state.get_groups():
                if rig_id in getattr(g, "rig_ids", []):
                    group_id = g.id
                    break

        ac_mgr = getattr(state, "ac_server_manager", None)
        running_srv_ids: list[str] = []
        if ac_mgr is not None and hasattr(ac_mgr, "_servers"):
            for gid_cand, srv in getattr(ac_mgr, "_servers", {}).items():
                proc = getattr(srv, "process", None)
                if proc is not None and proc.poll() is None:
                    running_srv_ids.append(str(gid_cand))
        if not group_id and len(running_srv_ids) == 1:
            group_id = running_srv_ids[0]

        resolved_driver = driver_name or str((rig_obj or {}).get("driver_name") or rig_id)
        return rig_id, rig_obj, group_id, resolved_driver, running_srv_ids

    @router.post("/leaderboard/position")
    async def record_live_position(payload: dict[str, object], request: Request = None) -> dict[str, object]:
        """Ingest lightweight live world coordinates from Lua server scripts for the /lobby map."""
        driver_name = str(payload.get("driver_name") or "").strip()
        if _is_excluded_driver(driver_name):
            return {"status": "ignored", "reason": "bot_or_spectator"}
        world_pos = _parse_world_pos(payload.get("world_pos"))
        if world_pos is None:
            return {"status": "ignored", "reason": "missing_world_pos"}

        rig_id, _rig_obj, group_id, resolved_driver, _running = _resolve_rig_and_group(payload, request)
        speed_kph = None
        if payload.get("speed_kph") is not None:
            try:
                speed_kph = round(float(str(payload["speed_kph"])), 1)
            except (ValueError, TypeError):
                speed_kph = None
        norm_pos = None
        if payload.get("normalized_pos") is not None:
            try:
                norm_pos = round(max(0.0, min(1.0, float(str(payload["normalized_pos"])))), 4)
            except (ValueError, TypeError):
                norm_pos = None

        state.update_live_position(
            rig_id,
            driver_name=resolved_driver,
            group_id=group_id or None,
            world_pos=world_pos,
            speed_kph=speed_kph,
            normalized_pos=norm_pos,
            source=str(payload.get("source") or "lua"),
        )
        return {"status": "success", "rig_id": rig_id}

    @router.post("/leaderboard/overtake")
    async def record_overtake_score(payload: dict[str, object], request: Request = None) -> dict[str, object]:
        """Ingest live No Hesi / overtake score updates from rigs or tests."""
        driver_name = str(payload.get("driver_name") or "").strip()
        if _is_excluded_driver(driver_name):
            return {"status": "ignored", "reason": "bot_or_spectator"}

        rig_id, rig_obj, group_id, resolved_driver, running_srv_ids = _resolve_rig_and_group(payload, request)
        group = state.get_group(group_id) if group_id else None

        world_pos = _parse_world_pos(payload.get("world_pos"))
        if world_pos is not None:
            speed_val = None
            if payload.get("speed_kph") is not None:
                try:
                    speed_val = round(float(str(payload["speed_kph"])), 1)
                except (ValueError, TypeError):
                    speed_val = None
            norm_val = None
            if payload.get("normalized_pos") is not None:
                try:
                    norm_val = round(max(0.0, min(1.0, float(str(payload["normalized_pos"])))), 4)
                except (ValueError, TypeError):
                    norm_val = None
            state.update_live_position(
                rig_id,
                driver_name=resolved_driver,
                group_id=group_id or None,
                world_pos=world_pos,
                speed_kph=speed_val,
                normalized_pos=norm_val,
                source=str(payload.get("source") or "lua"),
            )

        all_sessions = state.get_all_sessions()
        known_sids = {str(s.get("session_id")) for s in all_sessions if s.get("session_id")}
        payload_sid = str(payload.get("session_id") or "").strip()
        active_group_sid = ""
        for s in all_sessions:
            if s.get("status") != "racing":
                continue
            s_gid = str(s.get("group_id") or "")
            s_rids = [str(x) for x in (s.get("rig_ids") or [])]
            if (group_id and s_gid == group_id) or (rig_id and rig_id in s_rids):
                active_group_sid = str(s.get("session_id") or "")
                break

        if payload_sid and payload_sid in known_sids:
            session_id = payload_sid
        elif rig_obj and rig_obj.get("current_session_id"):
            session_id = str(rig_obj["current_session_id"])
        elif active_group_sid:
            session_id = active_group_sid
        elif group_id and group_id in running_srv_ids and not payload_sid:
            session_id = f"srv_{group_id}"
        elif payload_sid:
            session_id = payload_sid
        else:
            session_id = str(state.get_latest_session_id() or group_id or "live")
        score = max(0, int(float(str(payload.get("score") or 0))))
        best_score = max(score, int(float(str(payload.get("best_score") or 0))))
        combo = max(1.0, float(str(payload.get("combo") or 1.0)))
        overtakes = max(0, int(float(str(payload.get("overtakes") or 0))))
        near_misses = max(0, int(float(str(payload.get("near_misses") or 0))))
        track = str(payload.get("track") or (group.track if group else "") or "")
        car = str(payload.get("car") or (rig_obj or {}).get("selected_car") or "")
        group_name = str(payload.get("group_name") or (group.name if group else "") or "")

        live = state.update_live_overtake(
            rig_id,
            driver_name=resolved_driver,
            group_id=group_id or None,
            session_id=session_id,
            score=score,
            best_score=best_score,
            combo=combo,
            overtakes=overtakes,
            near_misses=near_misses,
            track=track or None,
            car=car or None,
            source=str(payload.get("source") or "lua"),
        )
        if int(live["best_score"]) > 0:  # type: ignore[arg-type]
            from apps.orchestrator.services.leaderboard_db import is_unregistered_rig_driver

            if not is_unregistered_rig_driver(resolved_driver, rig_id):
                state.leaderboard_db.upsert_overtake_score(
                    rig_id=rig_id,
                    session_id=session_id,
                    score=int(live["best_score"]),  # type: ignore[arg-type]
                    driver_name=resolved_driver,
                    driver_uuid=str((rig_obj or {}).get("driver_uuid") or "") or None,
                    car=car or None,
                    track=track or None,
                    group_name=group_name or None,
                    best_combo=combo,
                    overtakes=overtakes,
                    near_misses=near_misses,
                )
        return {"status": "success", "entry": live}

    @router.get("/leaderboard/overtake")
    async def get_overtake_leaderboard(
        view: str = Query("all"),
        track: str | None = Query(None),
        session_id: str | None = Query(None),
        limit: int = Query(50),
    ) -> list[dict[str, object]]:
        """Return No Hesi / overtake leaderboard entries for today, all-time, or a session."""
        if view == "today":
            return state.leaderboard_db.get_overtake_today(track=track, limit=limit)
        if view == "session":
            return state.leaderboard_db.get_overtake_session(session_id=session_id, limit=limit)
        return state.leaderboard_db.get_overtake_all_time(track=track, limit=limit)

    @router.delete("/leaderboard/overtake")
    async def clear_overtake_leaderboard() -> dict[str, str]:
        """Clear all stored and live No Hesi overtake scores."""
        state.leaderboard_db.clear_overtake_scores()
        state.clear_live_overtakes()
        return {"status": "success"}

    @router.delete("/leaderboard/overtake/{record_id}")
    async def delete_overtake_entry(record_id: int) -> dict[str, str]:
        """Delete a single No Hesi overtake record by ID."""
        if state.leaderboard_db.delete_overtake_record(record_id):
            return {"status": "success"}
        return {"status": "error", "message": "Record not found"}

    @router.get("/lobby")
    async def get_lobby() -> dict[str, object]:
        """Public feed for TV displays — includes live track positions, sessions, No Hesi points, and records."""
        top_10_all_time = state.leaderboard_db.get_session_best_all(limit=10)
        top_10_today = state.leaderboard_db.get_today_best(limit=10)
        hall_of_fame = state.leaderboard_db.get_hall_of_fame(limit=10)
        overtake_all_time = state.leaderboard_db.get_overtake_all_time(limit=10)
        overtake_today = state.leaderboard_db.get_overtake_today(limit=10)
        live_overtakes = state.get_all_live_overtakes()
        now_ts = time.time()
        live_positions = {
            rid: pos
            for rid, pos in state.get_all_live_positions().items()
            if (now_ts - float(pos.get("updated_at") or 0)) <= 15.0
        }

        def _is_spectator_name(name: object) -> bool:
            return _is_excluded_driver(name)

        active_rigs = [
            {
                "rig_id": r["rig_id"],
                "driver_name": r.get("driver_name"),
                "status": r.get("status", "idle"),
                "selected_car": r.get("selected_car"),
                "telemetry": r.get("telemetry"),
            }
            for r in state.get_rigs()
            if r.get("status") == "racing" and not _is_spectator_name(r.get("driver_name"))
        ]

        # Collect live world positions and running dedicated servers
        udp_positions_by_group: dict[str, list[dict[str, object]]] = {}
        running_servers: list[object] = []
        active_servers_payload: list[dict[str, object]] = []
        ac_mgr = getattr(state, "ac_server_manager", None)
        has_server_mgr = ac_mgr is not None and hasattr(ac_mgr, "_servers")
        if has_server_mgr:
            for gid, srv in getattr(ac_mgr, "_servers", {}).items():
                proc = getattr(srv, "process", None)
                if proc is not None and proc.poll() is None:
                    running_servers.append(srv)
                    active_servers_payload.append({
                        "group_id": str(getattr(srv, "group_id", gid)),
                        "group_name": str(getattr(srv, "group_name", gid)),
                        "track": str(getattr(srv, "track", "") or ""),
                        "track_layout": str(getattr(srv, "track_layout", "") or "") or None,
                        "ai_mode": str(getattr(srv, "ai_mode", "race") or "race"),
                        "port": int(getattr(srv, "port", 0) or 0),
                        "http_port": int(getattr(srv, "http_port", 0) or 0),
                    })
                bridge = getattr(srv, "udp_bridge", None)
                if bridge is not None and hasattr(bridge, "get_human_positions"):
                    try:
                        udp_positions_by_group[str(gid)] = list(bridge.get_human_positions())
                    except Exception:
                        pass
        running_server_gids: set[str] = {
            str(getattr(srv, "group_id", "") or "")
            for srv in running_servers
            if getattr(srv, "group_id", None)
        }
        if has_server_mgr:
            state.server_status = "online" if running_servers else "offline"

        # Multi-session standings builder
        all_state_sessions = state.get_all_sessions()
        state_sids = [str(s["session_id"]) for s in all_state_sessions if s.get("session_id")]
        db_sids = state.leaderboard_db.get_recent_session_ids(limit=5)

        seen_sids: set[str] = set()
        ordered_sids: list[str] = []
        for sid in state_sids + db_sids:
            if sid and sid not in seen_sids:
                seen_sids.add(sid)
                ordered_sids.append(sid)

        def _enrich_driver(
            drv: dict[str, object],
            color_index: int,
            group_id: str | None,
            sid: str,
            db_ot_map: dict[str, dict[str, object]],
            session_status: str = "racing",
            session_started_at: float | None = None,
        ) -> dict[str, object]:
            rid = str(drv.get("rig_id") or "")
            d_name = str(drv.get("driver_name") or "").strip()
            rig_obj = state.get_rig(rid) if rid else None
            telem = (rig_obj or {}).get("telemetry") if isinstance((rig_obj or {}).get("telemetry"), dict) else {}

            world_pos = None
            speed_kph = None
            norm_pos = None
            d_low = d_name.lower()
            r_low = rid.lower()
            # 1) Direct live Lua position feed (works immediately on both No Hesi and regular races)
            lp = live_positions.get(rid)
            if lp is None and d_low:
                for cand_pos in live_positions.values():
                    cp_name = str(cand_pos.get("driver_name") or "").strip().lower()
                    if cp_name and (cp_name == d_low or (r_low and cp_name.endswith(r_low))):
                        lp = cand_pos
                        break
            if lp is not None:
                parsed_lp = _parse_world_pos(lp.get("world_pos"))
                if parsed_lp is not None:
                    world_pos = parsed_lp
                    speed_kph = lp.get("speed_kph")
                    norm_pos = lp.get("normalized_pos")
            # 2) Dedicated server ACSP_CAR_UPDATE position feed
            if world_pos is None and group_id and group_id in udp_positions_by_group:
                for p in udp_positions_by_group[group_id]:
                    p_name = str(p.get("driver_name") or "").strip()
                    p_low = p_name.lower()
                    if p_low and (p_low == d_low or p_low == r_low or (r_low and p_low.endswith(r_low))):
                        parsed_udp = _parse_world_pos(p.get("world_pos"))
                        if parsed_udp is not None:
                            world_pos = parsed_udp
                            speed_kph = p.get("speed_kph")
                            norm_pos = p.get("normalized_pos")
                            break
            # 3) Rig shared-memory telemetry fallback
            if world_pos is None and isinstance(telem, dict):
                parsed_tel = _parse_world_pos(telem.get("world_pos"))
                if parsed_tel is not None:
                    world_pos = parsed_tel
                if telem.get("normalized_pos") is not None:
                    norm_pos = telem.get("normalized_pos")
                vel = telem.get("velocity")
                if isinstance(vel, list) and vel:
                    try:
                        speed_kph = round(float(vel[0]), 1)
                    except (ValueError, TypeError):
                        pass

            live_ot = live_overtakes.get(rid)
            if live_ot is None and d_name:
                d_low = d_name.lower()
                for cand in live_overtakes.values():
                    if str(cand.get("driver_name") or "").strip().lower() == d_low:
                        live_ot = cand
                        break

            ot_matches_session = False
            if live_ot:
                ot_sid = str(live_ot.get("session_id") or "")
                ot_gid = str(live_ot.get("group_id") or "")
                ot_upd = live_ot.get("updated_at")
                if not ot_sid or ot_sid == sid:
                    ot_matches_session = True
                elif session_status == "racing" and group_id and ot_gid == group_id:
                    ot_matches_session = True
                elif (
                    session_status == "racing"
                    and isinstance(session_started_at, (int, float))
                    and isinstance(ot_upd, (int, float))
                    and float(ot_upd) >= (float(session_started_at) - 30.0)
                ):
                    ot_matches_session = True

            db_ot = db_ot_map.get(rid)
            ot_score = int(live_ot.get("score", 0) or 0) if (live_ot and ot_matches_session) else 0
            ot_best = max(
                int(live_ot.get("best_score", 0) or 0) if (live_ot and ot_matches_session) else 0,
                int(db_ot.get("score", 0) or 0) if db_ot else 0,
            )
            ot_combo = max(
                float(live_ot.get("combo", 1.0) or 1.0) if (live_ot and ot_matches_session) else 1.0,
                float(db_ot.get("best_combo", 1.0) or 1.0) if db_ot else 1.0,
            )
            ot_passes = max(
                int(live_ot.get("overtakes", 0) or 0) if (live_ot and ot_matches_session) else 0,
                int(db_ot.get("overtakes", 0) or 0) if db_ot else 0,
            )
            ot_near = max(
                int(live_ot.get("near_misses", 0) or 0) if (live_ot and ot_matches_session) else 0,
                int(db_ot.get("near_misses", 0) or 0) if db_ot else 0,
            )

            return {
                **drv,
                "color_index": color_index,
                "world_pos": world_pos,
                "speed_kph": speed_kph,
                "normalized_pos": norm_pos,
                "overtake_score": ot_score,
                "overtake_best": ot_best,
                "overtake_combo": round(ot_combo, 1),
                "overtakes": ot_passes,
                "near_misses": ot_near,
            }

        def _append_extra_live_drivers(
            raw_drivers: list[dict[str, object]],
            *,
            group_id: str,
            sid: str,
            track: str | None,
            group_name: str | None,
        ) -> None:
            existing_rids = {str(d.get("rig_id") or "") for d in raw_drivers}
            existing_names = {
                str(d.get("driver_name") or "").strip().lower()
                for d in raw_drivers
                if str(d.get("driver_name") or "").strip()
            }
            for rid, ot in live_overtakes.items():
                ot_sid = str(ot.get("session_id") or "")
                ot_gid = str(ot.get("group_id") or "")
                if not ((sid and ot_sid == sid) or (group_id and ot_gid == group_id)):
                    continue
                d_name = str(ot.get("driver_name") or "").strip()
                if _is_excluded_driver(d_name):
                    continue
                if rid in existing_rids or (d_name and d_name.lower() in existing_names):
                    continue
                raw_drivers.append({
                    "position": len(raw_drivers) + 1,
                    "driver_name": d_name or rid,
                    "rig_id": rid,
                    "car": ot.get("car"),
                    "track": ot.get("track") or track,
                    "group_name": group_name,
                    "best_lap_time_ms": None,
                    "gap_ms": 0,
                    "total_laps": 0,
                    "last_lap_time_ms": None,
                    "timestamp": None,
                })
                existing_rids.add(rid)
                if d_name:
                    existing_names.add(d_name.lower())
            for rid, lp in live_positions.items():
                lp_gid = str(lp.get("group_id") or "")
                if not (group_id and lp_gid == group_id):
                    continue
                d_name = str(lp.get("driver_name") or "").strip()
                if _is_excluded_driver(d_name):
                    continue
                if rid in existing_rids or (d_name and d_name.lower() in existing_names):
                    continue
                rig_lp = state.get_rig(rid)
                raw_drivers.append({
                    "position": len(raw_drivers) + 1,
                    "driver_name": d_name or rid,
                    "rig_id": rid,
                    "car": (rig_lp or {}).get("selected_car"),
                    "track": track,
                    "group_name": group_name,
                    "best_lap_time_ms": None,
                    "gap_ms": 0,
                    "total_laps": 0,
                    "last_lap_time_ms": None,
                    "timestamp": None,
                })
                existing_rids.add(rid)
                if d_name:
                    existing_names.add(d_name.lower())
            if group_id and group_id in udp_positions_by_group:
                for p in udp_positions_by_group[group_id]:
                    d_name = str(p.get("driver_name") or "").strip()
                    if not d_name or _is_excluded_driver(d_name):
                        continue
                    if d_name.lower() in existing_names or d_name in existing_rids:
                        continue
                    raw_drivers.append({
                        "position": len(raw_drivers) + 1,
                        "driver_name": d_name,
                        "rig_id": d_name,
                        "car": p.get("car_model"),
                        "track": track,
                        "group_name": group_name,
                        "best_lap_time_ms": None,
                        "gap_ms": 0,
                        "total_laps": 0,
                        "last_lap_time_ms": None,
                        "timestamp": None,
                    })
                    existing_rids.add(d_name)
                    existing_names.add(d_name.lower())

        sessions_data: list[dict[str, object]] = []
        racing_group_ids: set[str] = set()
        for sid in ordered_sids:
            s_info = next((s for s in all_state_sessions if s.get("session_id") == sid), None)
            standings = state.leaderboard_db.get_session_standings(sid)
            group_id = str(s_info.get("group_id") or "") if s_info else ""
            group_obj = state.get_group(group_id) if group_id else None
            if not group_obj and s_info and s_info.get("group_name"):
                for g in state.get_groups():
                    if g.name == s_info.get("group_name"):
                        group_obj = g
                        group_id = g.id
                        break

            s_status = str(s_info.get("status", "finished")) if s_info else "finished"
            if has_server_mgr and s_status == "racing":
                if group_id and group_id not in running_server_gids:
                    state.finish_race_session(session_id=sid)
                    s_status = "finished"
                elif not group_id:
                    s_status = "finished"
                    s_rids = s_info.get("rig_ids", []) if s_info else []
                    any_rig_racing = isinstance(s_rids, (list, tuple, set)) and any(
                        str((state.get_rig(str(rid)) or {}).get("status") or "") == "racing"
                        for rid in s_rids
                    )
                    if not any_rig_racing:
                        state.finish_race_session(session_id=sid)
            s_started_at = s_info.get("started_at") if s_info else None
            s_started_f = float(s_started_at) if isinstance(s_started_at, (int, float)) else None
            db_ot_rows = state.leaderboard_db.get_overtake_session(session_id=sid, limit=50)
            db_ot_map = {str(row.get("rig_id") or ""): row for row in db_ot_rows}
            has_live_ot_for_session = any(
                str(ot.get("session_id") or "") == sid
                or (s_status == "racing" and group_id and str(ot.get("group_id") or "") == group_id)
                for ot in live_overtakes.values()
            )
            overtake_enabled = (
                bool(getattr(group_obj, "overtake_enabled", False))
                if group_obj
                else bool(db_ot_rows or has_live_ot_for_session)
            )
            ai_mode = str(getattr(group_obj, "ai_mode", "race") or "race") if group_obj else "race"
            track_layout = (
                str(s_info.get("track_layout") or "")
                if s_info and s_info.get("track_layout")
                else str(getattr(group_obj, "track_layout", "") or "")
            )

            raw_drivers: list[dict[str, object]] = []
            if standings:
                standings["status"] = s_status
                if s_info:
                    if not standings.get("group_name") and s_info.get("group_name"):
                        standings["group_name"] = s_info.get("group_name")
                    if not standings.get("track") and s_info.get("track"):
                        standings["track"] = s_info.get("track")

                    existing_rids = {str(d.get("rig_id")) for d in standings.get("drivers", [])}
                    raw_drivers = [
                        dict(d)
                        for d in standings.get("drivers", [])
                        if not _is_spectator_name(d.get("driver_name"))
                    ]
                    for rid in s_info.get("rig_ids", []):
                        if str(rid) not in existing_rids:
                            rig_obj = state.get_rig(str(rid))
                            if rig_obj and _is_spectator_name(rig_obj.get("driver_name")):
                                continue
                            raw_drivers.append({
                                "position": len(raw_drivers) + 1,
                                "driver_name": rig_obj.get("driver_name") if rig_obj else None,
                                "rig_id": str(rid),
                                "car": rig_obj.get("selected_car") if rig_obj else None,
                                "track": s_info.get("track"),
                                "group_name": s_info.get("group_name"),
                                "best_lap_time_ms": None,
                                "gap_ms": 0,
                                "total_laps": 0,
                                "last_lap_time_ms": None,
                                "timestamp": None,
                            })
                    if s_status == "racing":
                        _append_extra_live_drivers(
                            raw_drivers,
                            group_id=group_id,
                            sid=sid,
                            track=str(standings.get("track") or "") or None,
                            group_name=str(standings.get("group_name") or "") or None,
                        )
                else:
                    raw_drivers = [
                        dict(d)
                        for d in standings.get("drivers", [])
                        if not _is_spectator_name(d.get("driver_name"))
                    ]
                enriched = [
                    _enrich_driver(d, idx, group_id or None, sid, db_ot_map, s_status, s_started_f)
                    for idx, d in enumerate(raw_drivers)
                ]
                if overtake_enabled:
                    enriched.sort(
                        key=lambda d: (
                            int(d.get("overtake_best", 0) or 0),
                            int(d.get("overtake_score", 0) or 0),
                        ),
                        reverse=True,
                    )
                standings["drivers"] = enriched
                standings["track_layout"] = track_layout or None
                standings["overtake_enabled"] = overtake_enabled
                standings["ai_mode"] = ai_mode
                standings["group_id"] = group_id or None
                sessions_data.append(standings)
                if s_status == "racing" and group_id:
                    racing_group_ids.add(group_id)
            elif s_info:
                for idx, rid in enumerate(s_info.get("rig_ids", [])):
                    rig_obj = state.get_rig(str(rid))
                    if rig_obj and _is_spectator_name(rig_obj.get("driver_name")):
                        continue
                    raw_drivers.append({
                        "position": idx + 1,
                        "driver_name": rig_obj.get("driver_name") if rig_obj else None,
                        "rig_id": str(rid),
                        "car": rig_obj.get("selected_car") if rig_obj else None,
                        "track": s_info.get("track"),
                        "group_name": s_info.get("group_name"),
                        "best_lap_time_ms": None,
                        "gap_ms": 0,
                        "total_laps": 0,
                        "last_lap_time_ms": None,
                        "timestamp": None,
                    })
                if s_status == "racing":
                    _append_extra_live_drivers(
                        raw_drivers,
                        group_id=group_id,
                        sid=sid,
                        track=str(s_info.get("track") or "") or None,
                        group_name=str(s_info.get("group_name") or "") or None,
                    )
                enriched = [
                    _enrich_driver(d, idx, group_id or None, sid, db_ot_map, s_status, s_started_f)
                    for idx, d in enumerate(raw_drivers)
                ]
                if overtake_enabled:
                    enriched.sort(
                        key=lambda d: (
                            int(d.get("overtake_best", 0) or 0),
                            int(d.get("overtake_score", 0) or 0),
                        ),
                        reverse=True,
                    )
                sessions_data.append({
                    "session_id": sid,
                    "group_id": group_id or None,
                    "track": s_info.get("track"),
                    "track_layout": track_layout or None,
                    "group_name": s_info.get("group_name"),
                    "started_at": s_info.get("started_at"),
                    "status": s_status,
                    "overtake_enabled": overtake_enabled,
                    "ai_mode": ai_mode,
                    "drivers": enriched,
                })
                if s_status == "racing" and group_id:
                    racing_group_ids.add(group_id)

        # Synthesize active racing sessions for any open dedicated servers not yet in state._sessions
        for srv in running_servers:
            srv_gid = str(getattr(srv, "group_id", "") or "")
            if not srv_gid or srv_gid in racing_group_ids:
                continue
            srv_sid = f"srv_{srv_gid}"
            group_obj = state.get_group(srv_gid)
            srv_track = str(getattr(srv, "track", "") or "")
            srv_layout = str(getattr(srv, "track_layout", "") or "")
            srv_name = str(getattr(srv, "group_name", "") or (group_obj.name if group_obj else srv_gid))
            srv_ai_mode = str(getattr(srv, "ai_mode", "race") or "race")
            has_live_srv_ot = any(
                str(ot.get("group_id") or "") == srv_gid or str(ot.get("session_id") or "") == srv_sid
                for ot in live_overtakes.values()
            )
            srv_overtake = (
                bool(getattr(group_obj, "overtake_enabled", False))
                if group_obj
                else has_live_srv_ot
            )
            db_ot_rows = state.leaderboard_db.get_overtake_session(session_id=srv_sid, limit=50)
            db_ot_map = {str(row.get("rig_id") or ""): row for row in db_ot_rows}
            raw_drivers = []
            for idx, rid in enumerate(getattr(group_obj, "rig_ids", []) if group_obj else []):
                rig_obj = state.get_rig(str(rid))
                if rig_obj and _is_spectator_name(rig_obj.get("driver_name")):
                    continue
                raw_drivers.append({
                    "position": idx + 1,
                    "driver_name": rig_obj.get("driver_name") if rig_obj else None,
                    "rig_id": str(rid),
                    "car": rig_obj.get("selected_car") if rig_obj else None,
                    "track": srv_track,
                    "group_name": srv_name,
                    "best_lap_time_ms": None,
                    "gap_ms": 0,
                    "total_laps": 0,
                    "last_lap_time_ms": None,
                    "timestamp": None,
                })
            _append_extra_live_drivers(
                raw_drivers,
                group_id=srv_gid,
                sid=srv_sid,
                track=srv_track or None,
                group_name=srv_name or None,
            )
            enriched = [
                _enrich_driver(d, idx, srv_gid, srv_sid, db_ot_map, "racing", None)
                for idx, d in enumerate(raw_drivers)
            ]
            if srv_overtake:
                enriched.sort(
                    key=lambda d: (
                        int(d.get("overtake_best", 0) or 0),
                        int(d.get("overtake_score", 0) or 0),
                    ),
                    reverse=True,
                )
            sessions_data.append({
                "session_id": srv_sid,
                "group_id": srv_gid,
                "track": srv_track or None,
                "track_layout": srv_layout or None,
                "group_name": srv_name,
                "started_at": time.time(),
                "status": "racing",
                "overtake_enabled": srv_overtake,
                "ai_mode": srv_ai_mode,
                "drivers": enriched,
            })
            racing_group_ids.add(srv_gid)

        # Always keep active racing sessions ahead of recently finished ones
        sessions_data.sort(key=lambda s: 0 if s.get("status") == "racing" else 1)

        def format_entries(entries: list[LeaderboardEntry]) -> list[dict[str, object]]:
            return [
                {
                    "rig_id": e.rig_id,
                    "driver_name": e.driver_name,
                    "car": e.car,
                    "track": e.track,
                    "lap": e.lap,
                    "lap_time_ms": e.lap_time_ms,
                    "timestamp": e.timestamp,
                }
                for e in entries
            ]

        has_live_session = (
            bool(running_servers)
            if has_server_mgr
            else any(s.get("status") == "racing" for s in sessions_data)
        )

        return {
            "top_10_all_time": format_entries(top_10_all_time),
            "top_10_today": format_entries(top_10_today),
            "hall_of_fame": hall_of_fame,
            "overtake_all_time": overtake_all_time,
            "overtake_today": overtake_today,
            "overtake_session_best": (
                state.leaderboard_db.get_overtake_session(session_id=str(sessions_data[0]["session_id"]), limit=10)
                if sessions_data
                else []
            ),
            "active_rigs": active_rigs,
            "active_servers": active_servers_payload,
            "total_rigs": len(state.get_rigs()),
            "server_status": "online" if running_servers else "offline",
            "has_live_session": has_live_session,
            "sessions": sessions_data,
            "current_session": sessions_data[0] if sessions_data else None,
        }

    return router

