"""Thread-safe in-memory state manager for the orchestrator.

Replaces all global mutable variables from the original main.py with a
single, centralised state object that routers and services reference.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time

from apps.orchestrator.services.leaderboard_db import LeaderboardDB, is_unregistered_rig_driver
from shared.constants import DEFAULT_CAR_POOL
from shared.models import (
    Branding,
    GlobalSettings,
    LeaderboardEntry,
    Preset,
    RigGroup,
    TelemetryConfig,
)

logger = logging.getLogger("ridge.state")


class AppState:
    """Centralised, thread-safe state for the orchestrator."""

    def __init__(self, data_dir: str | None = None) -> None:
        self._lock = threading.Lock()
        self._rigs: dict[str, dict[str, object]] = {}
        self._groups: dict[str, RigGroup] = {}
        self._car_pool: list[str] = list(DEFAULT_CAR_POOL)
        self._map_pool: list[str] = []  # Default: empty (all deselected)
        self._map_categories: dict[str, list[str]] = {"racing": [], "nohesi": []}
        self._branding: Branding = Branding()
        self._settings: GlobalSettings = GlobalSettings()
        self._leaderboard: list[LeaderboardEntry] = []
        self._presets: list[Preset] = []
        self._car_presets: list[dict[str, object]] = []
        self._telem_config: TelemetryConfig = TelemetryConfig()
        self._server_status: str = "offline"
        self._mumble_assignments: dict[str, str] = {}  # rig_id -> channel name
        self._active_session: dict[str, object] | None = None
        self._latest_session_id: str | None = None
        self._sessions: dict[str, dict[str, object]] = {}
        self._finished_session_ids: set[str] = set()
        self._notified_podium_sessions: set[str] = set()
        self._finalized_sessions: set[str] = set()
        self._notified_start_sessions: set[str] = set()
        self.live_overtake_scores: dict[str, dict[str, object]] = {}
        self.live_positions: dict[str, dict[str, object]] = {}
        self.ac_server_manager: object | None = None

        # Persistence
        repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        raw_data_dir = data_dir or os.path.join(repo_root, "data")
        self._data_dir = os.path.abspath(os.path.normpath(raw_data_dir))
        os.makedirs(self._data_dir, exist_ok=True)
        logger.info("Data directory resolved to: %s (exists=%s)", self._data_dir, os.path.isdir(self._data_dir))
        self._presets_file = os.path.join(self._data_dir, "presets.json")
        self._car_presets_file = os.path.join(self._data_dir, "car_presets.json")
        self._telem_config_file = os.path.join(self._data_dir, "telem_config.json")
        self._groups_file = os.path.join(self._data_dir, "groups.json")
        self._car_pool_file = os.path.join(self._data_dir, "car_pool.json")
        self._map_pool_file = os.path.join(self._data_dir, "map_pool.json")
        self._map_categories_file = os.path.join(self._data_dir, "map_categories.json")
        self._settings_file = os.path.join(self._data_dir, "settings.json")
        self._branding_file = os.path.join(self._data_dir, "branding.json")
        self._mumble_assignments_file = os.path.join(self._data_dir, "mumble_assignments.json")

        # SQLite leaderboard
        self._leaderboard_db = LeaderboardDB(os.path.join(self._data_dir, "leaderboard.db"))

        self._load_persisted()

    # ------------------------------------------------------------------
    # Persistence helpers
    # ------------------------------------------------------------------

    def _load_persisted(self) -> None:
        """Load saved state from disk."""
        if os.path.exists(self._presets_file):
            try:
                with open(self._presets_file) as f:
                    raw = json.load(f)
                self._presets = [Preset(**p) for p in raw]
            except Exception:
                logger.warning("Could not load presets file, starting fresh")

        if os.path.exists(self._car_presets_file):
            try:
                with open(self._car_presets_file) as f:
                    raw_car_presets = json.load(f)
                if isinstance(raw_car_presets, list):
                    self._car_presets = raw_car_presets
            except Exception:
                logger.warning("Could not load car presets file, starting empty")

        if os.path.exists(self._telem_config_file):
            try:
                with open(self._telem_config_file) as f:
                    self._telem_config = TelemetryConfig(**json.load(f))
            except Exception:
                logger.warning("Could not load telem config, using defaults")

        if os.path.exists(self._groups_file):
            try:
                with open(self._groups_file) as f:
                    raw = json.load(f)
                # Migrate old car IDs and legacy multiplayer/solo group modes
                for g in raw:
                    if "car_pool" in g:
                        g["car_pool"] = [
                            c.replace("ks_porsche_911_gt3_r", "ks_porsche_911_gt3_rs")
                            if c == "ks_porsche_911_gt3_r" else c
                            for c in g["car_pool"]
                        ]
                    raw_mode = str(g.get("mode") or "").strip().lower()
                    raw_ai_mode = str(g.get("ai_mode") or "").strip().lower()
                    if raw_mode in ("nohesi", "no_hesi", "traffic") or (
                        raw_mode == "multiplayer" and raw_ai_mode == "traffic"
                    ):
                        g["mode"] = "nohesi"
                        g["ai_mode"] = "traffic"
                    else:
                        g["mode"] = "racing"
                        if raw_ai_mode == "traffic":
                            g["ai_mode"] = "off"
                self._groups = {g["id"]: RigGroup(**g) for g in raw}
                self._save_groups()  # persist the migration
            except Exception:
                logger.warning("Could not load groups file, starting fresh")

        if os.path.exists(self._car_pool_file):
            try:
                with open(self._car_pool_file) as f:
                    data = json.load(f)
                if isinstance(data, list):
                    self._car_pool = data
                    logger.info("Loaded car pool: %d cars", len(self._car_pool))
            except Exception:
                logger.warning("Could not load car pool, using defaults")

        if os.path.exists(self._map_pool_file):
            try:
                with open(self._map_pool_file) as f:
                    data = json.load(f)
                if isinstance(data, list):
                    self._map_pool = data
                    logger.info("Loaded map pool: %d maps", len(self._map_pool))
            except Exception:
                logger.warning("Could not load map pool, starting empty")

        if os.path.exists(self._map_categories_file):
            try:
                with open(self._map_categories_file) as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    self._map_categories = self._normalize_map_categories(data)
                    logger.info(
                        "Loaded map categories: %d racing, %d nohesi",
                        len(self._map_categories["racing"]),
                        len(self._map_categories["nohesi"]),
                    )
            except Exception:
                logger.warning("Could not load map categories, starting empty")

        if os.path.exists(self._settings_file):
            try:
                with open(self._settings_file) as f:
                    self._settings = GlobalSettings(**json.load(f))
                    logger.info("Loaded global settings from disk")
            except Exception:
                logger.warning("Could not load settings, using defaults")

        if os.path.exists(self._branding_file):
            try:
                with open(self._branding_file) as f:
                    self._branding = Branding(**json.load(f))
                    logger.info("Loaded branding from disk")
            except Exception:
                logger.warning("Could not load branding, using defaults")

        if os.path.exists(self._mumble_assignments_file):
            try:
                with open(self._mumble_assignments_file) as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    self._mumble_assignments = data
                    logger.info("Loaded mumble assignments: %d rigs", len(data))
            except Exception:
                logger.warning("Could not load mumble assignments, starting empty")

    def _atomic_save_json(self, filepath: str, data: object) -> None:
        """Atomically persist JSON data by writing to a .tmp file and renaming."""
        tmp_path = f"{filepath}.tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            os.replace(tmp_path, filepath)
        except Exception as e:
            logger.error("Failed to atomically save %s: %s", filepath, e)
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
            raise

    def _save_presets(self) -> None:
        self._atomic_save_json(self._presets_file, [p.model_dump() for p in self._presets])

    def _save_car_presets(self) -> None:
        self._atomic_save_json(self._car_presets_file, self._car_presets)

    def _save_telem_config(self) -> None:
        self._atomic_save_json(self._telem_config_file, self._telem_config.model_dump())

    def _save_groups(self) -> None:
        self._atomic_save_json(self._groups_file, [g.model_dump() for g in self._groups.values()])

    def _save_car_pool(self) -> None:
        self._atomic_save_json(self._car_pool_file, self._car_pool)

    def _save_map_pool(self) -> None:
        self._atomic_save_json(self._map_pool_file, self._map_pool)

    @staticmethod
    def _normalize_map_categories(raw: dict[str, object]) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {"racing": [], "nohesi": []}
        for key in ("racing", "nohesi"):
            items = raw.get(key, [])
            if not isinstance(items, list):
                continue
            seen: set[str] = set()
            clean: list[str] = []
            for item in items:
                val = str(item or "").strip()
                if val and val not in seen:
                    seen.add(val)
                    clean.append(val)
            out[key] = clean
        return out

    def _save_map_categories(self) -> None:
        self._atomic_save_json(self._map_categories_file, self._map_categories)

    def _save_settings(self) -> None:
        self._atomic_save_json(self._settings_file, self._settings.model_dump())

    def _save_branding(self) -> None:
        self._atomic_save_json(self._branding_file, self._branding.model_dump())

    def _save_mumble_assignments(self) -> None:
        self._atomic_save_json(self._mumble_assignments_file, self._mumble_assignments)

    # ------------------------------------------------------------------
    # Rig operations
    # ------------------------------------------------------------------

    def get_rigs(self) -> list[dict[str, object]]:
        with self._lock:
            result = []
            for r in self._rigs.values():
                d = dict(r)
                d["mumble_channel"] = self._mumble_assignments.get(str(r.get("rig_id")))
                result.append(d)
            return result

    def get_rig(self, rig_id: str) -> dict[str, object] | None:
        with self._lock:
            r = self._rigs.get(rig_id)
            if not r:
                return None
            d = dict(r)
            d["mumble_channel"] = self._mumble_assignments.get(rig_id)
            return d

    def upsert_rig(self, rig_id: str, data: dict[str, object]) -> dict[str, object]:
        with self._lock:
            if rig_id not in self._rigs:
                self._rigs[rig_id] = {
                    "rig_id": rig_id,
                    "status": "idle",
                    "mode": "lockout",
                    "cpu_temp": 0,
                    "mod_version": "unknown",
                    "last_seen": time.time(),
                    "telemetry": None,
                    "last_lap_count": 0,
                    "group_id": None,
                    "mumble_channel": self._mumble_assignments.get(rig_id),
                    **data,
                }
                logger.info("New rig discovered: %s", rig_id)
            else:
                self._rigs[rig_id].update(data)
                self._rigs[rig_id]["last_seen"] = time.time()
                if "mumble_channel" not in self._rigs[rig_id]:
                    self._rigs[rig_id]["mumble_channel"] = self._mumble_assignments.get(rig_id)
            return self._rigs[rig_id]

    def update_rig_field(self, rig_id: str, field: str, value: object) -> None:
        with self._lock:
            if rig_id in self._rigs:
                self._rigs[rig_id][field] = value

    def claim_lap_completion(self, rig_id: str, completed_laps: int) -> tuple[bool, int]:
        """Atomically check and update lap progression for a rig.

        Returns `(is_new_lap, prev_laps)` where `is_new_lap` is True only when
        `completed_laps > prev_laps` and the rig's race telemetry is armed.
        """
        with self._lock:
            r_obj = self._rigs.get(rig_id)
            if not r_obj:
                return False, 0
            prev_laps = int(r_obj.get("last_lap_count", 0) or 0)
            race_armed = bool(r_obj.get("race_armed", True))

            if completed_laps == 0:
                r_obj["last_lap_count"] = 0
                r_obj["race_armed"] = True
                return False, prev_laps
            if completed_laps < prev_laps:
                r_obj["last_lap_count"] = completed_laps
                r_obj["race_armed"] = True
                return False, prev_laps
            if completed_laps > prev_laps:
                r_obj["last_lap_count"] = completed_laps
                if not race_armed:
                    logger.debug("Rig %s: ignoring stale lap count %d before session reset", rig_id, completed_laps)
                    return False, prev_laps
                return True, prev_laps
            return False, prev_laps

    def remove_stale_rigs(self, timeout: float = 10.0) -> list[str]:
        """Remove rigs with no heartbeat for `timeout` seconds. Returns removed IDs."""
        now = time.time()
        removed: list[str] = []
        with self._lock:
            stale = [
                rid
                for rid, r in self._rigs.items()
                if isinstance(r.get("last_seen"), (int, float)) and now - float(str(r["last_seen"])) > timeout
            ]
            for rid in stale:
                del self._rigs[rid]
                removed.append(rid)
        if removed:
            logger.info("Removed stale rigs: %s", removed)
        return removed

    # ------------------------------------------------------------------
    # Group operations
    # ------------------------------------------------------------------

    def get_groups(self) -> list[RigGroup]:
        with self._lock:
            return list(self._groups.values())

    def reorder_groups(self, ordered_ids: list[str]) -> list[RigGroup]:
        """Reorder groups in memory and persist the new order to disk."""
        with self._lock:
            new_dict: dict[str, RigGroup] = {}
            for gid in ordered_ids:
                if gid in self._groups:
                    new_dict[gid] = self._groups[gid]
            for gid, grp in self._groups.items():
                if gid not in new_dict:
                    new_dict[gid] = grp
            self._groups = new_dict
            self._save_groups()
            return list(self._groups.values())

    def get_group(self, group_id: str) -> RigGroup | None:
        with self._lock:
            return self._groups.get(group_id)

    def create_group(self, name: str, mode: str = "racing", voice_channel: str | None = None) -> RigGroup:
        raw_mode = str(mode or "racing").strip().lower()
        if raw_mode == "solo":
            group = RigGroup(name=name, mode="solo", voice_channel=voice_channel)
        elif raw_mode in ("nohesi", "no_hesi", "traffic"):
            default_track = self._map_categories["nohesi"][0] if self._map_categories["nohesi"] else "monza"
            group = RigGroup(
                name=name,
                mode="nohesi",
                voice_channel=voice_channel,
                track=default_track,
                ai_mode="traffic",
                ai_count=30,
                traffic_density=10,
                traffic_max_speed_kph=110,
                traffic_aggression=0.5,
                overtake_enabled=True,
                freeplay=True,
                practice_enabled=True,
                qualy_enabled=False,
                race_enabled=False,
            )
        else:
            default_track = self._map_categories["racing"][0] if self._map_categories["racing"] else "monza"
            group = RigGroup(
                name=name,
                mode="racing",
                voice_channel=voice_channel,
                track=default_track,
                ai_mode="off",
                overtake_enabled=False,
                race_enabled=True,
                race_laps=10,
            )
        with self._lock:
            self._groups[group.id] = group
            self._save_groups()
        return group

    def update_group(self, group_id: str, **kwargs: object) -> RigGroup | None:
        with self._lock:
            group = self._groups.get(group_id)
            if not group:
                return None
            prev_mode = group.mode
            for field in ("name", "mode", "track", "track_layout", "weather", "car_pool",
                          "ai_count", "ai_difficulty",
                          "ai_mode", "traffic_density", "traffic_max_speed_kph",
                          "traffic_aggression", "traffic_two_way", "traffic_car_pool",
                          "overtake_enabled", "overtake_leaderboard_enabled", "overtake_hud_style",
                          "weather_fx_enabled", "rain_grip_reduction",
                          "dynamic_weather", "weather_transition_sec",
                          "practice_enabled", "practice_time",
                          "qualy_enabled", "qualy_time",
                          "race_enabled", "race_laps",
                          "penalties_enabled", "unlimited_fuel", "damage_enabled",
                          "allow_wrong_way", "sun_angle",
                          "time_mult", "session_duration_min",
                          "ambient_temp", "track_grip", "freeplay", "voice_channel"):
                value = kwargs.get(field)
                if value is not None:
                    if field == "mode":
                        m = str(value).strip().lower()
                        if m in ("nohesi", "no_hesi", "traffic"):
                            value = "nohesi"
                        elif m == "solo":
                            value = "solo"
                        else:
                            value = "racing"
                    # Allow empty string to clear voice_channel
                    setattr(group, field, None if (field == "voice_channel" and value == "") else value)

            # Enforce mode invariants
            if group.mode == "nohesi":
                group.ai_mode = "traffic"
                if prev_mode != "nohesi":
                    if group.ai_count == 0 and kwargs.get("ai_count") is None:
                        group.ai_count = 30
                    if kwargs.get("traffic_density") is None:
                        group.traffic_density = max(1, int(group.traffic_density or 10))
                    if kwargs.get("overtake_enabled") is None:
                        group.overtake_enabled = True
            elif group.mode == "racing" and group.ai_mode == "traffic":
                group.ai_mode = "off"

            self._save_groups()
            return group

    def delete_group(self, group_id: str) -> bool:
        with self._lock:
            if group_id not in self._groups:
                return False
            # Unassign rigs from this group
            group = self._groups[group_id]
            for rig_id in group.rig_ids:
                if rig_id in self._rigs:
                    self._rigs[rig_id]["group_id"] = None
            del self._groups[group_id]
            self._save_groups()
            return True

    def add_rig_to_group(self, group_id: str, rig_id: str) -> bool:
        with self._lock:
            group = self._groups.get(group_id)
            if not group:
                return False
            # Remove from any existing group first
            for g in self._groups.values():
                if rig_id in g.rig_ids:
                    g.rig_ids.remove(rig_id)
            group.rig_ids.append(rig_id)
            if rig_id in self._rigs:
                self._rigs[rig_id]["group_id"] = group_id
            self._save_groups()
            return True

    def remove_rig_from_group(self, group_id: str, rig_id: str) -> bool:
        with self._lock:
            group = self._groups.get(group_id)
            if not group or rig_id not in group.rig_ids:
                return False
            group.rig_ids.remove(rig_id)
            if rig_id in self._rigs:
                self._rigs[rig_id]["group_id"] = None
            self._save_groups()
            return True

    def get_group_rigs(self, group_id: str) -> list[dict[str, object]]:
        with self._lock:
            group = self._groups.get(group_id)
            if not group:
                return []
            return [self._rigs[rid] for rid in group.rig_ids if rid in self._rigs]

    # ------------------------------------------------------------------
    # Settings / car pool / branding
    # ------------------------------------------------------------------

    @property
    def car_pool(self) -> list[str]:
        with self._lock:
            return list(self._car_pool)

    @car_pool.setter
    def car_pool(self, value: list[str]) -> None:
        with self._lock:
            self._car_pool = list(value)
            self._save_car_pool()

    @property
    def map_pool(self) -> list[str]:
        with self._lock:
            return list(self._map_pool)

    @map_pool.setter
    def map_pool(self, value: list[str]) -> None:
        with self._lock:
            self._map_pool = list(value)
            self._save_map_pool()

    @property
    def map_categories(self) -> dict[str, list[str]]:
        with self._lock:
            return {
                "racing": list(self._map_categories["racing"]),
                "nohesi": list(self._map_categories["nohesi"]),
            }

    @map_categories.setter
    def map_categories(self, value: dict[str, list[str]]) -> None:
        with self._lock:
            self._map_categories = self._normalize_map_categories(value)
            self._save_map_categories()

    @property
    def branding(self) -> Branding:
        with self._lock:
            return self._branding

    @branding.setter
    def branding(self, value: Branding) -> None:
        with self._lock:
            self._branding = value
            self._save_branding()

    @property
    def settings(self) -> GlobalSettings:
        with self._lock:
            return self._settings

    @settings.setter
    def settings(self, value: GlobalSettings) -> None:
        with self._lock:
            self._settings = value
            self._save_settings()

    @property
    def server_status(self) -> str:
        with self._lock:
            return self._server_status

    @server_status.setter
    def server_status(self, value: str) -> None:
        with self._lock:
            self._server_status = value

    # ------------------------------------------------------------------
    # Leaderboard
    # ------------------------------------------------------------------

    @property
    def leaderboard(self) -> list[LeaderboardEntry]:
        return self._leaderboard_db.get_all()

    def add_leaderboard_entry(self, entry: LeaderboardEntry) -> None:
        if is_unregistered_rig_driver(entry.driver_name, entry.rig_id):
            return
        self._leaderboard_db.insert(entry)

    # ------------------------------------------------------------------
    # Live No Hesi / Overtake Scores
    # ------------------------------------------------------------------

    def update_live_overtake(
        self,
        rig_id: str,
        *,
        driver_name: str | None = None,
        group_id: str | None = None,
        session_id: str | None = None,
        score: int = 0,
        best_score: int = 0,
        combo: float = 1.0,
        overtakes: int = 0,
        near_misses: int = 0,
        track: str | None = None,
        car: str | None = None,
        source: str = "udp",
    ) -> dict[str, object]:
        now = time.time()
        with self._lock:
            existing = self.live_overtake_scores.get(rig_id, {})
            same_session = (
                not session_id
                or not existing.get("session_id")
                or existing.get("session_id") == session_id
            )
            prev_best = int(existing.get("best_score", 0) or 0) if same_session else 0
            eff_best = max(prev_best, max(0, int(score or 0)), max(0, int(best_score or 0)))
            entry: dict[str, object] = {
                "rig_id": rig_id,
                "driver_name": driver_name or existing.get("driver_name"),
                "group_id": group_id or existing.get("group_id"),
                "session_id": session_id or existing.get("session_id") or "",
                "score": max(0, int(score or 0)),
                "best_score": eff_best,
                "combo": max(1.0, float(combo or 1.0)),
                "overtakes": max(0, int(overtakes or 0)),
                "near_misses": max(0, int(near_misses or 0)),
                "track": track or existing.get("track"),
                "car": car or existing.get("car"),
                "updated_at": now,
                "source": source,
            }
            self.live_overtake_scores[rig_id] = entry
            return dict(entry)

    def get_live_overtake(self, rig_id: str) -> dict[str, object] | None:
        with self._lock:
            entry = self.live_overtake_scores.get(rig_id)
            return dict(entry) if entry else None

    def get_all_live_overtakes(self) -> dict[str, dict[str, object]]:
        with self._lock:
            return {k: dict(v) for k, v in self.live_overtake_scores.items()}

    def clear_live_overtakes(self, group_id: str | None = None) -> None:
        with self._lock:
            if group_id is None:
                self.live_overtake_scores.clear()
            else:
                for rid in [k for k, v in self.live_overtake_scores.items() if v.get("group_id") == group_id]:
                    self.live_overtake_scores.pop(rid, None)

    def update_live_position(
        self,
        rig_id: str,
        *,
        driver_name: str | None = None,
        group_id: str | None = None,
        world_pos: list[float] | None = None,
        speed_kph: float | None = None,
        normalized_pos: float | None = None,
        source: str = "lua",
    ) -> dict[str, object]:
        now = time.time()
        with self._lock:
            existing = self.live_positions.get(rig_id, {})
            entry: dict[str, object] = {
                "rig_id": rig_id,
                "driver_name": driver_name or existing.get("driver_name"),
                "group_id": group_id or existing.get("group_id"),
                "world_pos": world_pos if world_pos is not None else existing.get("world_pos"),
                "speed_kph": speed_kph if speed_kph is not None else existing.get("speed_kph"),
                "normalized_pos": normalized_pos if normalized_pos is not None else existing.get("normalized_pos"),
                "updated_at": now,
                "source": source,
            }
            self.live_positions[rig_id] = entry
            return dict(entry)

    def get_all_live_positions(self) -> dict[str, dict[str, object]]:
        with self._lock:
            return {k: dict(v) for k, v in self.live_positions.items()}

    def clear_live_positions(self, group_id: str | None = None) -> None:
        with self._lock:
            if group_id is None:
                self.live_positions.clear()
            else:
                for rid in [k for k, v in self.live_positions.items() if v.get("group_id") == group_id]:
                    self.live_positions.pop(rid, None)

    def upsert_session_best(self, entry: LeaderboardEntry) -> None:
        """Insert or update the session-best table (keeps only fastest lap per driver per session)."""
        self._leaderboard_db.upsert_session_best(entry)

    def record_lap_atomic(
        self,
        entry: LeaderboardEntry,
        *,
        time_tol_ms: int = 25,
        window_sec: float = 8.0,
    ) -> tuple[bool, int | None]:
        """Atomically deduplicate and persist a completed lap.

        Returns `(recorded, prev_best_ms)` where `recorded` is True only if this
        lap was newly inserted (not already submitted by another telemetry source)
        and `prev_best_ms` is the prior track record before insertion.
        """
        if is_unregistered_rig_driver(entry.driver_name, entry.rig_id):
            return False, None
        with self._lock:
            if self._leaderboard_db.has_recent_duplicate(
                entry.rig_id,
                entry.lap_time_ms,
                entry.timestamp,
                time_tol_ms=time_tol_ms,
                window_sec=window_sec,
            ):
                return False, None

            prev_best_ms: int | None = None
            if entry.is_valid and entry.track:
                existing_bests = self._leaderboard_db.get_by_track(entry.track, limit=1)
                if existing_bests and existing_bests[0].lap_time_ms:
                    prev_best_ms = existing_bests[0].lap_time_ms

            self._leaderboard_db.insert(entry)
            self._leaderboard.append(entry)
            if entry.is_valid:
                self._leaderboard_db.upsert_session_best(entry)
            return True, prev_best_ms

    @property
    def leaderboard_db(self) -> LeaderboardDB:
        return self._leaderboard_db

    # ------------------------------------------------------------------
    # Presets
    # ------------------------------------------------------------------

    @property
    def presets(self) -> list[Preset]:
        with self._lock:
            return list(self._presets)

    @presets.setter
    def presets(self, value: list[Preset]) -> None:
        with self._lock:
            self._presets = list(value)
            self._save_presets()

    # ------------------------------------------------------------------
    # Car Presets (subtypes)
    # ------------------------------------------------------------------

    @property
    def car_presets(self) -> list[dict[str, object]]:
        with self._lock:
            return list(self._car_presets)

    @car_presets.setter
    def car_presets(self, value: list[dict[str, object]]) -> None:
        with self._lock:
            self._car_presets = list(value)
            self._save_car_presets()

    # ------------------------------------------------------------------
    # Telemetry config
    # ------------------------------------------------------------------

    @property
    def telem_config(self) -> TelemetryConfig:
        with self._lock:
            return self._telem_config

    @telem_config.setter
    def telem_config(self, value: TelemetryConfig) -> None:
        with self._lock:
            self._telem_config = value
            self._save_telem_config()

    # ------------------------------------------------------------------
    # Mumble assignments
    # ------------------------------------------------------------------

    def get_mumble_assignments(self) -> dict[str, str]:
        with self._lock:
            return dict(self._mumble_assignments)

    def get_mumble_assignment(self, rig_id: str) -> str | None:
        with self._lock:
            return self._mumble_assignments.get(rig_id)

    def set_mumble_assignment(self, rig_id: str, channel: str) -> None:
        with self._lock:
            self._mumble_assignments[rig_id] = channel
            if rig_id in self._rigs:
                self._rigs[rig_id]["mumble_channel"] = channel
            self._save_mumble_assignments()

    def clear_mumble_assignment(self, rig_id: str) -> None:
        with self._lock:
            self._mumble_assignments.pop(rig_id, None)
            if rig_id in self._rigs:
                self._rigs[rig_id]["mumble_channel"] = None
            self._save_mumble_assignments()

    # ------------------------------------------------------------------
    # Race session tracking (supports multiple concurrent sessions)
    # ------------------------------------------------------------------

    def mark_session_podium_notified(self, session_id: str) -> bool:
        """Return True once per session when scheduling podium Discord notification."""
        with self._lock:
            if not hasattr(self, "_notified_podium_sessions"):
                self._notified_podium_sessions = set()
            if session_id in self._notified_podium_sessions:
                return False
            self._notified_podium_sessions.add(session_id)
            return True

    def mark_session_finalized(self, session_id: str) -> bool:
        """Return True once per session when scheduling final Ridge API lap sync."""
        with self._lock:
            if not hasattr(self, "_finalized_sessions"):
                self._finalized_sessions = set()
            if session_id in self._finalized_sessions:
                return False
            self._finalized_sessions.add(session_id)
            return True

    def mark_session_start_notified(self, session_id: str) -> bool:
        """Return True once per session when scheduling race-start Discord debug notification."""
        with self._lock:
            if not hasattr(self, "_notified_start_sessions"):
                self._notified_start_sessions = set()
            if session_id in self._notified_start_sessions:
                return False
            self._notified_start_sessions.add(session_id)
            return True

    def get_recent_active_session(
        self,
        group_id: str | None = None,
        rig_ids: list[str] | None = None,
        max_age_sec: float = 10.0,
    ) -> str | None:
        """Return an active 'racing' session started within `max_age_sec` for the same target."""
        now = time.time()
        req_rids = set(rig_ids or [])
        with self._lock:
            if not hasattr(self, "_sessions"):
                return None
            for sid, sdata in self._sessions.items():
                if sdata.get("status") != "racing":
                    continue
                started_at = float(sdata.get("started_at", 0) or 0)
                if now - started_at > max_age_sec:
                    continue
                s_rids = set(sdata.get("rig_ids") or [])
                if group_id is not None:
                    if sdata.get("group_id") == group_id and (not req_rids or s_rids == req_rids):
                        return sid
                else:
                    if req_rids and s_rids == req_rids:
                        return sid
                    if not req_rids and sdata.get("group_id") is None:
                        return sid
        return None

    def start_race_session(
        self,
        track: str,
        group_name: str | None = None,
        group_id: str | None = None,
        rig_ids: list[str] | None = None,
        session_id: str | None = None,
        track_layout: str | None = None,
        mode: str = "racing",
    ) -> str:
        """Create and start a new unique race session."""
        import uuid
        if not session_id:
            prefix = "test_sess" if getattr(self._settings, "ridge_test_mode", False) else "sess"
            session_id = f"{prefix}_{int(time.time())}_{uuid.uuid4().hex[:6]}"
        with self._lock:
            if not hasattr(self, "_sessions"):
                self._sessions = {}
            is_new_session = session_id not in self._sessions
            if is_new_session:
                if group_id:
                    for rid in [k for k, v in self.live_overtake_scores.items() if v.get("group_id") == group_id]:
                        self.live_overtake_scores.pop(rid, None)
                    for rid in [k for k, v in self.live_positions.items() if v.get("group_id") == group_id]:
                        self.live_positions.pop(rid, None)
                if rig_ids:
                    for rid in rig_ids:
                        self.live_overtake_scores.pop(rid, None)
                        self.live_positions.pop(rid, None)
            self._latest_session_id = session_id
            session_obj = {
                "session_id": session_id,
                "track": track,
                "track_layout": track_layout,
                "mode": str(mode or "racing").strip().lower(),
                "group_name": group_name or "Open Session",
                "group_id": group_id,
                "started_at": time.time(),
                "status": "racing",
                "rig_ids": list(rig_ids) if rig_ids else [],
            }
            self._sessions[session_id] = session_obj
            self._active_session = session_obj

            # Assign session_id to participating rigs
            if rig_ids:
                for rid in rig_ids:
                    if rid in self._rigs:
                        self._rigs[rid]["current_session_id"] = session_id
                    else:
                        self._rigs[rid] = {
                            "rig_id": rid,
                            "status": "idle",
                            "driver_name": None,
                            "selected_car": None,
                            "current_session_id": session_id,
                        }
        logger.info("Started new race session: %s (%s @ %s, rigs=%s)", session_id, group_name, track, rig_ids)
        return session_id

    def finish_race_session(
        self,
        session_id: str | None = None,
        rig_ids: list[str] | None = None,
        group_id: str | None = None,
    ) -> list[str]:
        """Mark sessions as finished and return newly finished session IDs (idempotent)."""
        finished_sids: list[str] = []
        with self._lock:
            if not hasattr(self, "_sessions"):
                self._sessions = {}
            if not hasattr(self, "_finished_session_ids"):
                self._finished_session_ids = set()
            now = time.time()

            def _clear_rigs_for_session(sid: str, session_rig_ids: object = None) -> None:
                if isinstance(session_rig_ids, (list, tuple, set)):
                    for rid in session_rig_ids:
                        r_obj = self._rigs.get(str(rid))
                        if r_obj and str(r_obj.get("current_session_id") or "") == sid:
                            r_obj["current_session_id"] = None
                for r_obj in self._rigs.values():
                    if str(r_obj.get("current_session_id") or "") == sid:
                        r_obj["current_session_id"] = None

            def _record_finished(sid: str) -> None:
                if sid not in self._finished_session_ids and sid not in finished_sids:
                    self._finished_session_ids.add(sid)
                    finished_sids.append(sid)

            if session_id and session_id in self._sessions:
                sdata = self._sessions[session_id]
                if sdata.get("status") != "finished":
                    sdata["status"] = "finished"
                    sdata["finished_at"] = now
                    _record_finished(session_id)
                    logger.info("Finished race session: %s", session_id)
                _clear_rigs_for_session(session_id, sdata.get("rig_ids"))
                if self._active_session and self._active_session.get("session_id") == session_id:
                    self._active_session["status"] = "finished"
                    self._active_session["finished_at"] = now
            elif rig_ids or group_id:
                for sid, sdata in self._sessions.items():
                    s_rids = sdata.get("rig_ids", [])
                    matches_group = bool(group_id and str(sdata.get("group_id") or "") == str(group_id))
                    matches_rig = bool(
                        rig_ids
                        and isinstance(s_rids, (list, tuple, set))
                        and any(r in s_rids for r in rig_ids)
                    )
                    if matches_group or matches_rig:
                        if sdata.get("status") != "finished":
                            sdata["status"] = "finished"
                            sdata["finished_at"] = now
                            _record_finished(sid)
                            logger.info("Finished race session (group=%s, rigs=%s): %s", group_id, rig_ids, sid)
                        _clear_rigs_for_session(sid, s_rids)
                        if self._active_session and self._active_session.get("session_id") == sid:
                            self._active_session["status"] = "finished"
                            self._active_session["finished_at"] = now
                if rig_ids:
                    for rid in rig_ids:
                        r_obj = self._rigs.get(rid)
                        if r_obj and r_obj.get("current_session_id"):
                            csid = str(r_obj["current_session_id"])
                            r_obj["current_session_id"] = None
                            sess = self._sessions.get(csid)
                            if sess is not None:
                                if sess.get("status") != "finished":
                                    sess["status"] = "finished"
                                    sess["finished_at"] = now
                                    _record_finished(csid)
                                _clear_rigs_for_session(csid, sess.get("rig_ids"))
                            else:
                                _record_finished(csid)
            else:
                for sid, sdata in self._sessions.items():
                    if sdata.get("status") == "racing":
                        sdata["status"] = "finished"
                        sdata["finished_at"] = now
                        _record_finished(sid)
                for r_obj in self._rigs.values():
                    if r_obj.get("current_session_id"):
                        csid = str(r_obj["current_session_id"])
                        r_obj["current_session_id"] = None
                        sess = self._sessions.get(csid)
                        if sess is not None:
                            if sess.get("status") != "finished":
                                sess["status"] = "finished"
                                sess["finished_at"] = now
                                _record_finished(csid)
                        else:
                            _record_finished(csid)
                if self._active_session:
                    self._active_session["status"] = "finished"
                    self._active_session["finished_at"] = now
                logger.info("Finished all active race sessions: %s", finished_sids)

        # Also mark finished sessions as closed/completed in ridge_sessions so background check-in polling stops
        for fsid in finished_sids:
            try:
                s_row = self._leaderboard_db.get_ridge_session(fsid)
                if s_row and s_row.get("status") in ("created", "registered", "receiving", "local_only"):
                    self._leaderboard_db.update_ridge_session_counts(fsid, status="completed")
            except Exception:
                pass
        return finished_sids

    def detach_rig_from_session(self, rig_id: str) -> tuple[bool, list[str]]:
        """Detach a single rig from an active session without ending it if others remain.

        Returns (detached_only, finished_session_ids).
        """
        with self._lock:
            if not hasattr(self, "_sessions"):
                self._sessions = {}
            rig_obj = self._rigs.get(rig_id)
            rig_sid = str((rig_obj or {}).get("current_session_id") or "")
            detached = False
            should_finish = False

            for sid, sdata in self._sessions.items():
                if sdata.get("status") != "racing":
                    continue
                s_rids = sdata.get("rig_ids")
                r_list = [str(r) for r in s_rids] if isinstance(s_rids, (list, tuple, set)) else []
                matches = rig_id in r_list or (rig_sid and sid == rig_sid)
                if not matches:
                    continue
                remaining = [r for r in r_list if r != rig_id]
                if remaining:
                    sdata["rig_ids"] = remaining
                    if rig_obj is not None and str(rig_obj.get("current_session_id") or "") == sid:
                        rig_obj["current_session_id"] = None
                    detached = True
                    logger.info(
                        "Detached rig %s from active session %s (%d rig(s) remaining)",
                        rig_id, sid, len(remaining),
                    )
                else:
                    should_finish = True

            if detached and not should_finish:
                if rig_obj is not None:
                    rig_obj["current_session_id"] = None
                return True, []

        if detached and should_finish:
            finished_sids = self.finish_race_session(rig_ids=[rig_id])
            return False, finished_sids

        finished_sids = self.finish_race_session(rig_ids=[rig_id])
        return False, finished_sids

    def attach_rig_to_active_session(self, group_id: str, rig_id: str) -> str | None:
        """Re-attach a rig to an already-active 'racing' session for group_id, if any."""
        with self._lock:
            if not hasattr(self, "_sessions"):
                self._sessions = {}
            for sid, sdata in self._sessions.items():
                if sdata.get("status") != "racing":
                    continue
                if str(sdata.get("group_id") or "") != str(group_id):
                    continue
                s_rids = sdata.get("rig_ids")
                r_list = [str(r) for r in s_rids] if isinstance(s_rids, (list, tuple, set)) else []
                if rig_id not in r_list:
                    r_list.append(rig_id)
                    sdata["rig_ids"] = r_list
                if rig_id in self._rigs:
                    self._rigs[rig_id]["current_session_id"] = sid
                logger.info("Attached rig %s to active session %s (group=%s)", rig_id, sid, group_id)
                return sid
        return None

    def clear_active_session(self, session_id: str | None = None) -> None:
        """Manually clear session(s)."""
        with self._lock:
            if not hasattr(self, "_sessions"):
                self._sessions = {}
            if session_id:
                self._sessions.pop(session_id, None)
                self._finished_session_ids.discard(session_id)
                self._notified_podium_sessions.discard(session_id)
                self._finalized_sessions.discard(session_id)
                self._notified_start_sessions.discard(session_id)
                for rig in self._rigs.values():
                    if rig.get("current_session_id") == session_id:
                        rig["current_session_id"] = None
            else:
                self._sessions.clear()
                self._finished_session_ids.clear()
                self._notified_podium_sessions.clear()
                self._finalized_sessions.clear()
                self._notified_start_sessions.clear()
                self._active_session = None
                self._latest_session_id = None
                for rig in self._rigs.values():
                    rig["current_session_id"] = None
        logger.info("Cleared race session(s)")

    def get_active_session(self) -> dict[str, object] | None:
        with self._lock:
            return dict(self._active_session) if self._active_session else None

    def get_session(self, session_id: str | None) -> dict[str, object] | None:
        """Return a copy of the session metadata dict for session_id, if present."""
        if not session_id:
            return None
        with self._lock:
            sessions = getattr(self, "_sessions", {})
            sdata = sessions.get(session_id)
            return dict(sdata) if sdata is not None else None

    def get_active_session_rigs(self, group_id: str) -> list[str]:
        """Return rigs still attached to an active 'racing' session for group_id.

        Excludes rigs that have already launched into a different active 'racing' session.
        """
        with self._lock:
            sessions = getattr(self, "_sessions", {})
            result: list[str] = []
            seen: set[str] = set()
            for sid, sdata in sessions.items():
                if sdata.get("status") != "racing":
                    continue
                if str(sdata.get("group_id") or "") != str(group_id):
                    continue
                s_rids = sdata.get("rig_ids")
                if isinstance(s_rids, (list, tuple, set)):
                    for rid_raw in s_rids:
                        rid = str(rid_raw)
                        r_obj = self._rigs.get(rid)
                        other_sid = str(r_obj.get("current_session_id") or "") if r_obj else ""
                        if other_sid and other_sid != sid:
                            other_sess = sessions.get(other_sid)
                            if isinstance(other_sess, dict) and other_sess.get("status") == "racing":
                                continue
                        if rid not in seen:
                            seen.add(rid)
                            result.append(rid)
                for rid, r_obj in self._rigs.items():
                    if str(r_obj.get("current_session_id") or "") == sid and rid not in seen:
                        seen.add(rid)
                        result.append(rid)
            return result

    def get_all_sessions(self, max_finished_age_seconds: int = 180) -> list[dict[str, object]]:
        with self._lock:
            if not hasattr(self, "_sessions"):
                self._sessions = {}
            now = time.time()
            active_list: list[dict[str, object]] = []
            for sid, sdata in list(self._sessions.items()):
                if sdata.get("status") == "racing":
                    active_list.append(dict(sdata))
                else:
                    finished_at = sdata.get("finished_at") or sdata.get("started_at", now)
                    if (now - finished_at) <= max_finished_age_seconds:
                        active_list.append(dict(sdata))
                    else:
                        # Auto-expire session from memory after 3 minutes
                        self._sessions.pop(sid, None)
                        if self._active_session and self._active_session.get("session_id") == sid:
                            self._active_session = None
            return active_list

    def get_latest_session_id(self) -> str | None:
        with self._lock:
            return self._latest_session_id

