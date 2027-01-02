"""AC Dedicated Server Manager — spawns/kills AssettoServer or acServer instances per group.

Each group gets its own server instance on a unique port. The manager generates
server_cfg.ini, entry_list.ini, and extra_cfg.yml (for AssettoServer) per server,
wires up the bidirectional ACSP UDP plugin bridge, starts the process, and tracks
its lifecycle.
"""

from __future__ import annotations

import json
import logging
import os
import random
import secrets
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from apps.orchestrator.services.content_scanner import (
    _has_spline_in_dir,
    check_track_ai_support,
    resolve_track_layout,
)
from apps.orchestrator.services.overtake_script import normalize_hud_style
from apps.orchestrator.services.udp_plugin import ACServerUDPBridge
from shared.constants import DEFAULT_AC_FOLDER, DEFAULT_CONTENT_FOLDER, DEFAULT_TRACK_LAYOUTS, UI_PORT
from shared.utils import sun_angle_to_seconds

if TYPE_CHECKING:
    from apps.orchestrator.state import AppState

logger = logging.getLogger("ridge.acserver")

IS_WINDOWS = os.name == "nt"

# Default base port — each server gets BASE + offset
BASE_UDP_PORT = 9600
BASE_TCP_PORT = 9600
BASE_HTTP_PORT = 8080
DEFAULT_UDP_PLUGIN_BASE_PORT = 11000

ASSETTO_SERVER_RELEASES_API = "https://api.github.com/repos/compujuckel/AssettoServer/releases/latest"
ASSETTO_SERVER_EXE_NAME = "AssettoServer.exe" if IS_WINDOWS else "AssettoServer"
ASSETTO_SERVER_CANDIDATE_NAMES = ("AssettoServer.exe", "AssettoServer")
KUNOS_STEAM_DLLS = {"steam_api.dll", "steam_api64.dll"}

_LEGACY_WEATHER_MAP: dict[str, int] = {
    "0_sun": 15,
    "1_light_fog": 20,
    "2_heavy_fog": 21,
    "3_clear": 15,
    "4_mid_clear": 16,
    "5_light_clouds": 17,
    "6_heavy_clouds": 19,
}


def _default_assettoserver_dir() -> str:
    """Return the default installation directory for AssettoServer."""
    return os.path.join(os.getcwd(), "data", "assettoserver")


def _find_exe_in_path(path: str, names: tuple[str, ...]) -> str:
    """Resolve an executable path from a file or directory path."""
    if not path:
        return ""
    if os.path.isfile(path):
        return path
    if os.path.isdir(path):
        for name in names:
            candidate = os.path.join(path, name)
            if os.path.isfile(candidate):
                return candidate
    return ""


def get_assettoserver_status(configured_path: str = "") -> dict[str, object]:
    """Return AssettoServer installation status, path, and version metadata."""
    exe_path = ""
    if isinstance(configured_path, str) and configured_path.strip():
        exe_path = _find_exe_in_path(configured_path.strip(), ASSETTO_SERVER_CANDIDATE_NAMES)
    if not exe_path:
        exe_path = _find_exe_in_path(_default_assettoserver_dir(), ASSETTO_SERVER_CANDIDATE_NAMES)

    install_dir = os.path.dirname(exe_path) if exe_path else _default_assettoserver_dir()
    version_meta: dict[str, str] = {}
    meta_path = os.path.join(install_dir, "version.json")
    if os.path.isfile(meta_path):
        try:
            with open(meta_path, encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, dict):
                    version_meta = {str(k): str(v) for k, v in loaded.items()}
        except Exception:
            pass

    return {
        "installed": bool(exe_path and os.path.isfile(exe_path)),
        "exe_path": exe_path,
        "install_dir": install_dir,
        "version": version_meta.get("tag_name") or version_meta.get("version") or "",
        "installed_at": version_meta.get("installed_at", ""),
        "platform": "windows" if IS_WINDOWS else "linux",
        "expected_asset": "assetto-server-win-x64.zip" if IS_WINDOWS else "assetto-server-linux-x64.tar.gz",
    }


def _safe_extract_archive(archive_path: str, dest_dir: str) -> None:
    """Safely extract a .zip or .tar.gz archive into dest_dir without path traversal."""
    dest_real = os.path.realpath(dest_dir)
    if archive_path.lower().endswith(".zip"):
        with zipfile.ZipFile(archive_path, "r") as zf:
            for member in zf.infolist():
                target = os.path.realpath(os.path.join(dest_real, member.filename))
                if target != dest_real and not target.startswith(dest_real + os.sep):
                    raise ValueError(f"Unsafe zip member path: {member.filename}")
            zf.extractall(dest_real)
    else:
        with tarfile.open(archive_path, "r:gz") as tf:
            for member in tf.getmembers():
                target = os.path.realpath(os.path.join(dest_real, member.name))
                if target != dest_real and not target.startswith(dest_real + os.sep):
                    raise ValueError(f"Unsafe tar member path: {member.name}")
            tf.extractall(dest_real)


def _flatten_single_subdir(dest_dir: str) -> None:
    """If extraction created one top-level folder containing the exe, hoist its contents."""
    if _find_exe_in_path(dest_dir, ASSETTO_SERVER_CANDIDATE_NAMES):
        return
    entries = [os.path.join(dest_dir, name) for name in os.listdir(dest_dir)]
    dirs = [p for p in entries if os.path.isdir(p)]
    files = [p for p in entries if os.path.isfile(p)]
    if len(dirs) == 1 and not files:
        nested = dirs[0]
        if _find_exe_in_path(nested, ASSETTO_SERVER_CANDIDATE_NAMES):
            for child in os.listdir(nested):
                shutil.move(os.path.join(nested, child), os.path.join(dest_dir, child))
            shutil.rmtree(nested, ignore_errors=True)


def install_assettoserver(target_dir: str | None = None, timeout: int = 120) -> dict[str, object]:
    """Download and extract the latest AssettoServer release from GitHub."""
    dest_dir = os.path.abspath(target_dir) if target_dir else _default_assettoserver_dir()
    os.makedirs(dest_dir, exist_ok=True)

    try:
        req = urllib.request.Request(
            ASSETTO_SERVER_RELEASES_API,
            headers={"Accept": "application/vnd.github+json", "User-Agent": "CorsaConnect"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            release_data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        logger.error("Failed to fetch AssettoServer release metadata: %s", exc)
        return {"status": "error", "message": f"Failed to query GitHub releases: {exc}"}

    tag_name = str(release_data.get("tag_name", "unknown"))
    assets = release_data.get("assets", [])
    if not isinstance(assets, list):
        return {"status": "error", "message": "Invalid release asset payload from GitHub"}

    preferred_tokens = ("win-x64", ".zip") if IS_WINDOWS else ("linux-x64", ".tar.gz")
    selected_asset: dict[str, object] | None = None
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name", "")).lower()
        if all(tok in name for tok in preferred_tokens) and "musl" not in name:
            selected_asset = asset
            break
    if selected_asset is None:
        platform_token = "win" if IS_WINDOWS else "linux"
        ext_token = ".zip" if IS_WINDOWS else ".tar.gz"
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name", "")).lower()
            if platform_token in name and name.endswith(ext_token) and "arm" not in name:
                selected_asset = asset
                break

    if selected_asset is None:
        return {"status": "error", "message": f"No compatible AssettoServer binary found in release {tag_name}"}

    asset_name = str(selected_asset.get("name", ""))
    download_url = str(selected_asset.get("browser_download_url", ""))
    if not download_url:
        return {"status": "error", "message": f"Missing download URL for {asset_name}"}

    suffix = ".zip" if asset_name.lower().endswith(".zip") else ".tar.gz"
    tmp_archive = ""
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix, dir=dest_dir) as tmp_file:
            tmp_archive = tmp_file.name
        dl_req = urllib.request.Request(download_url, headers={"User-Agent": "CorsaConnect"})
        with urllib.request.urlopen(dl_req, timeout=timeout) as resp, open(tmp_archive, "wb") as out_f:
            shutil.copyfileobj(resp, out_f)

        _safe_extract_archive(tmp_archive, dest_dir)
        _flatten_single_subdir(dest_dir)
    except Exception as exc:
        logger.error("Failed to download/extract AssettoServer (%s): %s", asset_name, exc)
        return {"status": "error", "message": f"Download/extract failed: {exc}"}
    finally:
        if tmp_archive and os.path.exists(tmp_archive):
            try:
                os.remove(tmp_archive)
            except OSError:
                pass

    exe_path = _find_exe_in_path(dest_dir, ASSETTO_SERVER_CANDIDATE_NAMES)
    if not exe_path:
        return {"status": "error", "message": f"Extracted {asset_name}, but executable was not found in {dest_dir}"}

    if not IS_WINDOWS:
        try:
            os.chmod(exe_path, os.stat(exe_path).st_mode | 0o111)
        except OSError:
            pass

    meta = {
        "tag_name": tag_name,
        "asset_name": asset_name,
        "download_url": download_url,
        "installed_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        with open(os.path.join(dest_dir, "version.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2)
    except OSError:
        pass

    logger.info("Installed AssettoServer %s at %s", tag_name, exe_path)
    return {
        "status": "success",
        "exe_path": exe_path,
        "install_dir": dest_dir,
        "version": tag_name,
    }


@dataclass
class ACServerInstance:
    """Tracks a running AC / AssettoServer dedicated server."""

    group_id: str
    group_name: str
    port: int
    http_port: int
    process: subprocess.Popen[bytes] | None = None
    config_dir: str = ""
    track: str = "monza"
    track_layout: str = ""
    cars: list[str] = field(default_factory=list)
    max_clients: int = 10
    ai_count: int = 0
    ai_difficulty: int = 80
    backend: str = "acserver"
    ai_mode: str = "race"
    udp_plugin_port: int | None = None
    udp_plugin_listen_port: int | None = None
    udp_bridge: ACServerUDPBridge | None = None
    weather_fx_enabled: bool = True
    csp_features: list[str] = field(default_factory=list)


class ACServerManager:
    """Manages multiple AssettoServer / acServer.exe instances, one per group."""

    MAX_UNIQUE_AI_CAR_MODELS: int = 12

    def __init__(self, state: AppState, ac_server_path: str = "") -> None:
        self.state = state
        self._servers: dict[str, ACServerInstance] = {}

        # Fallback Kunos acServer.exe path
        if ac_server_path and os.path.exists(ac_server_path):
            self.ac_server_exe = ac_server_path
        elif IS_WINDOWS:
            self.ac_server_exe = r"C:\Program Files (x86)\Steam\steamapps\common\assettocorsa\server\acServer.exe"
        else:
            self.ac_server_exe = ""

        # Working directory for server configs
        self._work_dir = os.path.join(os.getcwd(), "data", "servers")
        os.makedirs(self._work_dir, exist_ok=True)

    def _resolve_ac_root(self) -> str:
        """Resolve the main Assetto Corsa root directory containing content/."""
        candidates: list[str] = []
        cf = getattr(self.state.settings, "content_folder", "")
        if isinstance(cf, str) and cf.strip():
            cf_clean = cf.strip()
            candidates.extend([cf_clean, os.path.join(cf_clean, "Client")])
        for default_path in (DEFAULT_CONTENT_FOLDER, DEFAULT_AC_FOLDER):
            candidates.extend([default_path, os.path.join(default_path, "Client")])
        if self.ac_server_exe:
            candidates.append(os.path.dirname(os.path.dirname(self.ac_server_exe)))

        for cand in candidates:
            if cand and os.path.isdir(os.path.join(cand, "content")):
                return cand
        if isinstance(cf, str) and cf.strip():
            return cf.strip()
        if self.ac_server_exe:
            return os.path.dirname(os.path.dirname(self.ac_server_exe))
        return DEFAULT_AC_FOLDER

    def _resolve_ac_content_dir(self) -> str:
        """Return path to the main AC content/ directory."""
        return os.path.join(self._resolve_ac_root(), "content")

    def _resolve_server_exe(self, backend_override: str | None = None) -> tuple[str, bool]:
        """Resolve (executable_path, is_assettoserver) honoring backend preference."""
        raw_backend = backend_override if backend_override is not None else getattr(self.state.settings, "server_backend", "auto")
        backend = raw_backend.strip().lower() if isinstance(raw_backend, str) and raw_backend.strip() else "auto"

        as_cfg = getattr(self.state.settings, "assettoserver_path", "")
        as_exe = _find_exe_in_path(as_cfg.strip(), ASSETTO_SERVER_CANDIDATE_NAMES) if isinstance(as_cfg, str) and as_cfg.strip() else ""
        if not as_exe:
            as_exe = _find_exe_in_path(_default_assettoserver_dir(), ASSETTO_SERVER_CANDIDATE_NAMES)
        if not as_exe:
            as_exe = _find_exe_in_path(os.path.join(self._resolve_ac_root(), "server"), ASSETTO_SERVER_CANDIDATE_NAMES)

        kunos_exe = ""
        if self.ac_server_exe and os.path.isfile(self.ac_server_exe):
            kunos_exe = self.ac_server_exe
        else:
            kunos_exe = _find_exe_in_path(
                os.path.join(self._resolve_ac_root(), "server"),
                ("acServer.exe", "acServer"),
            )

        if backend == "assettoserver":
            return (as_exe, True)
        if backend == "acserver":
            return (kunos_exe, False)
        if as_exe:
            return (as_exe, True)
        return (kunos_exe or self.ac_server_exe, False)

    def get_servers(self) -> list[dict[str, object]]:
        """Return status info for all running servers."""
        result: list[dict[str, object]] = []
        for sid, srv in self._servers.items():
            alive = srv.process is not None and srv.process.poll() is None
            pid = srv.process.pid if srv.process else None
            result.append({
                "group_id": sid,
                "group_name": srv.group_name,
                "port": srv.port,
                "http_port": srv.http_port,
                "track": srv.track,
                "cars": srv.cars,
                "max_clients": srv.max_clients,
                "ai_count": srv.ai_count,
                "ai_difficulty": srv.ai_difficulty,
                "backend": srv.backend,
                "ai_mode": srv.ai_mode,
                "udp_plugin_port": srv.udp_plugin_port,
                "udp_telemetry": srv.udp_bridge.get_status() if srv.udp_bridge else None,
                "pid": pid,
                "status": "running" if alive else "stopped",
            })
        return result

    @staticmethod
    def _validate_car_list(car_ids: list[str], ac_content_cars: str) -> tuple[list[str], list[dict[str, str]]]:
        """Validate that car folders exist on disk and contain physics data."""
        validated: list[str] = []
        rejected: list[dict[str, str]] = []
        for car_id in car_ids:
            car_dir = os.path.join(ac_content_cars, car_id)
            if not os.path.isdir(car_dir):
                rejected.append({"id": car_id, "reason": "directory not found"})
                logger.warning("CAR REJECTED: '%s' — directory not found in %s", car_id, ac_content_cars)
            elif not os.path.isdir(os.path.join(car_dir, "data")) and not os.path.isfile(os.path.join(car_dir, "data.acd")):
                rejected.append({"id": car_id, "reason": "missing data/ folder and data.acd (car is incomplete)"})
                logger.warning("CAR REJECTED: '%s' — missing data/ and data.acd in %s (incomplete car)", car_id, car_dir)
            else:
                validated.append(car_id)
                logger.debug("CAR OK: '%s'", car_id)
        return validated, rejected

    @staticmethod
    def _parse_weather_id(weather: str) -> int:
        """Convert UI/group weather string into a numeric CSP WeatherFX type ID."""
        if not weather or weather == "None":
            return 15
        w_str = str(weather).strip()
        if w_str in _LEGACY_WEATHER_MAP:
            return _LEGACY_WEATHER_MAP[w_str]
        try:
            return int(w_str)
        except (ValueError, TypeError):
            return 15

    @staticmethod
    def _read_text_optional(path: str) -> str:
        """Read a UTF-8 file safely for diagnostics or previews."""
        if not os.path.isfile(path):
            return ""
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                return f.read()
        except OSError:
            return ""

    @staticmethod
    def _render_csp_extra_options(
        *,
        allow_wrong_way: bool = False,
        disable_rain_physics: bool = False,
        overtake_script_url: str | None = None,
        hide_label_car_ids: list[int] | None = None,
        director_script_url: str | None = None,
    ) -> str:
        """Render cfg/csp_extra_options.ini with optional rules, special cars, and CSP online scripts."""
        blocks: list[str] = []
        extra_rules: list[str] = []
        if allow_wrong_way:
            extra_rules.append("ALLOW_WRONG_WAY=1")
        if disable_rain_physics:
            extra_rules.append("DISABLE_RAIN_PHYSICS=1")
        if extra_rules:
            blocks.append("[EXTRA_RULES]\n" + "\n".join(extra_rules))
        if hide_label_car_ids:
            clean_ids = sorted({int(i) for i in hide_label_car_ids if int(i) >= 0})
            if clean_ids:
                blocks.append("[SPECIAL_CARS]\nHIDE_LABELS = " + ", ".join(str(i) for i in clean_ids))
        script_num = 1
        if overtake_script_url:
            blocks.append(f"[SCRIPT_{script_num}]\nSCRIPT = '{overtake_script_url}'\nREQUIRED = 0")
            script_num += 1
        if director_script_url:
            blocks.append(f"[SCRIPT_{script_num}]\nSCRIPT = '{director_script_url}'\nREQUIRED = 0")
        return ("\n\n".join(blocks) + "\n") if blocks else ""

    def start_server(
        self,
        group_id: str,
        group_name: str,
        track: str,
        cars: list[str],
        track_layout: str | None = None,
        race_laps: int = 10,
        practice_time: int = 0,
        qualy_time: int = 10,
        max_clients: int = 10,
        weather: str = "3_clear",
        ai_count: int = 0,
        ai_difficulty: int = 80,
        sun_angle: int = -16,
        time_mult: int = 1,
        ambient_temp: int | None = None,
        track_grip: int | None = None,
        ai_mode: str | None = None,
        traffic_density: int | None = None,
        traffic_max_speed_kph: int | None = None,
        traffic_aggression: float | None = None,
        traffic_two_way: bool | None = None,
        traffic_car_pool: list[str] | None = None,
        overtake_enabled: bool | None = None,
        overtake_leaderboard_enabled: bool | None = None,
        overtake_hud_style: str | None = None,
        rig_cars: dict[str, str] | None = None,
        weather_fx_enabled: bool | None = None,
        rain_grip_reduction: float | None = None,
        dynamic_weather: bool | None = None,
        weather_transition_sec: int | None = None,
        freeplay: bool | None = None,
    ) -> dict[str, object]:
        """Start a dedicated server (AssettoServer or acServer) for a group."""
        # Kill existing server for this group if running
        if group_id in self._servers:
            self.stop_server(group_id)

        server_exe, is_assettoserver = self._resolve_server_exe()
        if not server_exe or not os.path.exists(server_exe):
            backend_name = "AssettoServer" if is_assettoserver else "acServer.exe"
            return {
                "status": "error",
                "message": (
                    f"{backend_name} not found ({server_exe or 'not configured'}). "
                    "Install AssettoServer via Settings -> AssettoServer or set a valid executable path."
                ),
            }

        # Assign unique ports — find lowest available offset not already in use.
        # Note: stop_server (line above) already removed the old entry for this
        # group_id, so every remaining entry in _servers is an active reservation.
        used_offsets = {srv.port - BASE_UDP_PORT for srv in self._servers.values()}

        port_offset = 0
        while port_offset in used_offsets:
            port_offset += 1

        udp_port = BASE_UDP_PORT + port_offset
        tcp_port = BASE_TCP_PORT + port_offset
        http_port = BASE_HTTP_PORT + port_offset

        raw_plugin_base = getattr(self.state.settings, "udp_plugin_base_port", DEFAULT_UDP_PLUGIN_BASE_PORT)
        plugin_base = (
            int(raw_plugin_base)
            if isinstance(raw_plugin_base, (int, str)) and str(raw_plugin_base).isdigit()
            else DEFAULT_UDP_PLUGIN_BASE_PORT
        )
        udp_plugin_local_port = plugin_base + port_offset * 2
        udp_plugin_listen_port = plugin_base + port_offset * 2 + 1
        udp_plugin_address = f"127.0.0.1:{udp_plugin_listen_port}"

        logger.info(
            "Port allocation for '%s' (%s): offset=%d, UDP=%d, TCP=%d, HTTP=%d, Plugin=%d->%d",
            group_name,
            "AssettoServer" if is_assettoserver else "acServer",
            port_offset,
            udp_port,
            tcp_port,
            http_port,
            udp_plugin_local_port,
            udp_plugin_listen_port,
        )

        # Create config directory for this server
        config_dir = os.path.join(self._work_dir, group_id)
        os.makedirs(os.path.join(config_dir, "cfg"), exist_ok=True)

        group = self.state.get_group(group_id)
        rig_ids = group.rig_ids if group else []
        raw_tl = track_layout if track_layout is not None else (getattr(group, "track_layout", None) if group else None)
        raw_track_layout = raw_tl if isinstance(raw_tl, str) else None

        # Resolve effective AI & WeatherFX configuration from args or group settings
        eff_ai_mode = (ai_mode or (getattr(group, "ai_mode", "race") if group else "race") or "race").lower()
        if eff_ai_mode not in ("off", "race", "traffic"):
            eff_ai_mode = "race"
        if not is_assettoserver and eff_ai_mode == "traffic":
            logger.warning("Group '%s' requested AI traffic on acServer.exe; downgrading to race AI", group_name)
            eff_ai_mode = "race"

        eff_traffic_density = int(
            traffic_density
            if traffic_density is not None
            else (getattr(group, "traffic_density", 10) if group else 10)
        )
        eff_traffic_speed = int(
            traffic_max_speed_kph
            if traffic_max_speed_kph is not None
            else (getattr(group, "traffic_max_speed_kph", 100) if group else 100)
        )
        eff_traffic_aggr = float(
            traffic_aggression
            if traffic_aggression is not None
            else (getattr(group, "traffic_aggression", 0.5) if group else 0.5)
        )
        eff_traffic_two_way = bool(
            traffic_two_way
            if traffic_two_way is not None
            else (getattr(group, "traffic_two_way", False) if group else False)
        )
        eff_traffic_pool = (
            list(traffic_car_pool)
            if traffic_car_pool is not None
            else list(getattr(group, "traffic_car_pool", []) if group else [])
        )
        raw_overtake = (
            overtake_enabled
            if overtake_enabled is not None
            else (getattr(group, "overtake_enabled", False) if group else False)
        )
        eff_overtake = bool(raw_overtake) if isinstance(raw_overtake, (bool, int)) else False
        raw_overtake_lb = (
            overtake_leaderboard_enabled
            if overtake_leaderboard_enabled is not None
            else (getattr(group, "overtake_leaderboard_enabled", True) if group else True)
        )
        eff_overtake_lb = bool(raw_overtake_lb) if isinstance(raw_overtake_lb, (bool, int)) else True
        raw_hud_style = (
            overtake_hud_style
            if overtake_hud_style is not None
            else (getattr(group, "overtake_hud_style", "nohesi") if group else "nohesi")
        )
        eff_hud_style = normalize_hud_style(raw_hud_style if isinstance(raw_hud_style, str) else "nohesi")
        eff_weather_fx = bool(
            weather_fx_enabled
            if weather_fx_enabled is not None
            else (getattr(group, "weather_fx_enabled", True) if group else True)
        )
        eff_rain_grip = float(
            rain_grip_reduction
            if rain_grip_reduction is not None
            else (getattr(group, "rain_grip_reduction", 0.15) if group else 0.15)
        )
        eff_dynamic_weather = bool(
            dynamic_weather
            if dynamic_weather is not None
            else (getattr(group, "dynamic_weather", False) if group else False)
        )
        eff_weather_transition = int(
            weather_transition_sec
            if weather_transition_sec is not None
            else (getattr(group, "weather_transition_sec", 180) if group else 180)
        )

        if eff_ai_mode == "off":
            eff_ai_count = 0
        elif eff_ai_mode == "traffic":
            eff_ai_count = ai_count if ai_count > 0 else max(1, eff_traffic_density)
        else:
            eff_ai_count = max(0, ai_count)

        # Resolve effective track layout and validate track AI spline support before spawning AI/traffic
        ac_root = self._resolve_ac_root()
        effective_track_layout = resolve_track_layout(
            ac_root,
            track,
            raw_track_layout,
            prefer_ai=(eff_ai_mode in ("race", "traffic") and eff_ai_count > 0),
        )
        ac_content_cars = os.path.join(ac_root, "content", "cars")
        ai_warning: str | None = None
        if eff_ai_mode in ("race", "traffic") and eff_ai_count > 0:
            ai_support = check_track_ai_support(ac_root, track, effective_track_layout)
            if ai_support.get("tracks_dir_found") and not ai_support.get(
                "ai_spline_valid", ai_support.get("has_ai_spline")
            ):
                mismatch_track = ai_support.get("ai_spline_mismatch")
                if mismatch_track:
                    ai_warning = (
                        f"Mismatched AI spline on track '{track}'"
                        f"{'/' + effective_track_layout if effective_track_layout else ''}: "
                        f"AI spline is for '{mismatch_track}', not '{track}'; "
                        "AI was disabled for this launch so the server can start cleanly."
                    )
                else:
                    ai_warning = (
                        f"Track '{track}'{'/' + effective_track_layout if effective_track_layout else ''} has no AI spline "
                        "(fast_lane.ai / fast_lane.aip); AI was disabled for this launch."
                    )
                logger.warning(ai_warning)
                eff_ai_mode = "off"
                eff_ai_count = 0

        if (
            is_assettoserver
            and eff_ai_mode == "race"
            and eff_ai_count > 0
            and not (getattr(group, "practice_enabled", False) if group else False)
        ):
            practice_note = (
                "AssettoServer AI runs in Practice/Trackday mode (ambient spline AI); "
                "Practice session was auto-enabled."
            )
            ai_warning = f"{ai_warning} {practice_note}" if ai_warning else practice_note

        # If no cars were provided (empty car_pool), auto-discover from disk
        if not cars:
            logger.info("No cars specified — scanning %s for available cars", ac_content_cars)
            try:
                cars = [
                    d for d in sorted(os.listdir(ac_content_cars))
                    if os.path.isdir(os.path.join(ac_content_cars, d))
                ]
                logger.info("Auto-discovered %d cars from disk", len(cars))
            except OSError as e:
                logger.error("Failed to scan cars directory: %s", e)
                return {"status": "error", "message": f"No cars specified and could not scan {ac_content_cars}: {e}"}

        validated_cars, rejected_cars = self._validate_car_list(cars, ac_content_cars)
        if rejected_cars:
            names = [f"{c['id']} ({c['reason']})" for c in rejected_cars]
            logger.warning("Rejected %d cars: %s", len(rejected_cars), names)

        if not validated_cars:
            return {
                "status": "error",
                "message": f"No valid cars found! All {len(rejected_cars)} cars were rejected.",
                "rejected_cars": rejected_cars,
            }

        validated_traffic_cars: list[str] = []
        if eff_traffic_pool:
            validated_traffic_cars, rejected_traffic = self._validate_car_list(eff_traffic_pool, ac_content_cars)
            if rejected_traffic:
                logger.warning("Rejected %d traffic cars: %s", len(rejected_traffic), [c["id"] for c in rejected_traffic])

        # Collect all unique validated cars (pool + traffic cars + rig overrides + rig selections)
        all_cars_set = set(validated_cars) | set(validated_traffic_cars)
        validated_rig_cars: dict[str, str] = {}
        if rig_cars:
            for rid, raw_rc in rig_cars.items():
                rc = str(raw_rc or "").strip()
                if rc and rc != "None":
                    rc_valid, rc_rejected = self._validate_car_list([rc], ac_content_cars)
                    if rc_valid:
                        all_cars_set.add(rc)
                        validated_rig_cars[str(rid)] = rc
                    else:
                        reason = rc_rejected[0]["reason"] if rc_rejected else "invalid car"
                        logger.warning(
                            "Rig '%s' override car '%s' rejected (%s) — using fallback",
                            rid, rc, reason,
                        )
        for rid in rig_ids:
            if rid in validated_rig_cars:
                continue
            r = self.state.get_rig(rid)
            if r:
                rc = str(r.get("selected_car", ""))
                if rc and rc != "None":
                    rc_valid, rc_rejected = self._validate_car_list([rc], ac_content_cars)
                    if rc_valid:
                        all_cars_set.add(rc)
                    else:
                        reason = rc_rejected[0]["reason"] if rc_rejected else "invalid car"
                        logger.warning(
                            "Rig '%s' selected car '%s' rejected (%s) — using default",
                            rid, rc, reason,
                        )

        all_cars_list = sorted(all_cars_set)
        logger.info("Validated cars for server: %s", all_cars_list)

        # Always keep spare human (AI=none) slots beyond assigned rigs + AI cars
        # to absorb transient reconnects, ghost connections, and spectator joins.
        spare_human_slots = max(4, min(6, len(rig_ids))) if rig_ids else 4
        total_slots = max(len(rig_ids) + spare_human_slots + eff_ai_count, 10, max_clients)
        logger.info(
            "Slot calculation: %d rigs + %d spare + %d AI (%s) = %d total slots",
            len(rig_ids), spare_human_slots, eff_ai_count, eff_ai_mode, total_slots,
        )

        # Sample a capped number of unique AI/traffic car models so large presets (e.g. 178 cars)
        # do not overload SRP/rig VRAM or AssettoServer startup hashing.
        if eff_ai_mode == "traffic" and eff_ai_count > 0:
            raw_traffic_candidates = validated_traffic_cars if validated_traffic_cars else validated_cars
            sampled_traffic_cars = self._select_ai_car_pool(raw_traffic_candidates, eff_ai_count)
            sampled_ai_cars = validated_cars
        elif eff_ai_mode == "race" and eff_ai_count > 0:
            sampled_traffic_cars = []
            sampled_ai_cars = self._select_ai_car_pool(validated_cars, eff_ai_count)
        else:
            sampled_traffic_cars = []
            sampled_ai_cars = []

        enable_csp = bool(getattr(self.state.settings, "enable_csp", False))
        # Use CSP path traversal hack only on legacy Kunos acServer.exe
        use_csp_track_hack = enable_csp and not is_assettoserver

        # Render & write entry_list.ini BEFORE server_cfg.ini so CARS= and server content sync
        # include only cars actually assigned to rig, AI, or spare slots.
        entry_list_text, ai_car_ids = self._render_entry_list(
            rig_ids,
            all_cars_list,
            eff_ai_count,
            ai_difficulty,
            total_slots,
            is_assettoserver=is_assettoserver,
            ai_mode=eff_ai_mode,
            traffic_cars=sampled_traffic_cars or None,
            ai_cars=sampled_ai_cars or validated_cars,
            rig_cars=validated_rig_cars or None,
        )
        entry_path = os.path.join(config_dir, "cfg", "entry_list.ini")
        os.makedirs(os.path.dirname(entry_path), exist_ok=True)
        with open(entry_path, "w", encoding="utf-8") as f:
            f.write(entry_list_text)
        logger.info(
            "Wrote entry_list.ini: %d rig slots + %d AI (%s)",
            len(rig_ids), len(ai_car_ids), eff_ai_mode,
        )

        active_cars_list = self._extract_entry_list_models(entry_list_text) or all_cars_list[:1]
        logger.info(
            "Active cars for server (%d of %d validated): %s",
            len(active_cars_list), len(all_cars_list), active_cars_list,
        )

        eff_freeplay = bool(
            freeplay
            if freeplay is not None
            else (getattr(group, "freeplay", False) if group else False)
        )
        eff_ambient_temp = int(
            ambient_temp
            if ambient_temp is not None
            else (getattr(group, "ambient_temp", 26) if group else 26)
        )
        eff_track_grip = int(
            track_grip
            if track_grip is not None
            else (getattr(group, "track_grip", 100) if group else 100)
        )
        self._write_server_cfg(
            config_dir, group_name, track, active_cars_list, udp_port, tcp_port, http_port,
            race_laps, practice_time, qualy_time, total_slots, weather,
            sun_angle, time_mult, enable_csp=enable_csp, track_layout=effective_track_layout or "",
            practice_enabled=getattr(group, "practice_enabled", False) if group else False,
            qualy_enabled=getattr(group, "qualy_enabled", False) if group else False,
            race_enabled=getattr(group, "race_enabled", True) if group else True,
            penalties_enabled=getattr(group, "penalties_enabled", False) if group else False,
            unlimited_fuel=getattr(group, "unlimited_fuel", False) if group else False,
            damage_enabled=getattr(group, "damage_enabled", True) if group else True,
            udp_plugin_local_port=udp_plugin_local_port,
            udp_plugin_address=udp_plugin_address,
            ai_mode=eff_ai_mode,
            is_assettoserver=is_assettoserver,
            ai_count=eff_ai_count,
            freeplay=eff_freeplay,
            ambient_temp=eff_ambient_temp,
            track_grip=eff_track_grip,
        )

        extra_cfg_path = os.path.join(config_dir, "cfg", "extra_cfg.yml")
        rw_cfg_path = os.path.join(config_dir, "cfg", "plugin_random_weather_cfg.yml")
        if is_assettoserver:
            self._write_extra_cfg_yml(
                config_dir,
                ai_mode=eff_ai_mode,
                ai_count=eff_ai_count,
                ai_difficulty=ai_difficulty,
                traffic_density=eff_traffic_density,
                traffic_max_speed_kph=eff_traffic_speed,
                traffic_aggression=eff_traffic_aggr,
                traffic_two_way=eff_traffic_two_way,
                weather_fx_enabled=eff_weather_fx,
                rain_grip_reduction=eff_rain_grip,
                dynamic_weather=eff_dynamic_weather,
                weather_transition_sec=eff_weather_transition,
                max_clients=total_slots,
                enable_csp=enable_csp,
                overtake_enabled=eff_overtake,
                write_to_disk=True,
            )
        else:
            for stale_cfg in (extra_cfg_path, rw_cfg_path):
                if os.path.isfile(stale_cfg):
                    try:
                        os.remove(stale_cfg)
                    except OSError:
                        pass

        csp_ext_path = os.path.join(config_dir, "cfg", "csp_extra_options.ini")
        try:
            raw_ww = getattr(group, "allow_wrong_way", False) if group else False
            allow_ww = bool(raw_ww) if isinstance(raw_ww, (bool, int)) else False
            disable_rain = is_assettoserver and eff_weather_fx and eff_rain_grip <= 0
            overtake_url = None
            director_url = None
            if is_assettoserver:
                from shared.utils import get_local_ip

                host_ip = get_local_ip()
                director_url = f"http://{host_ip}:{UI_PORT}/api/server/scripts/director_auto_mix.lua"
                if eff_overtake:
                    raw_pen = getattr(group, "penalties_enabled", False) if group else False
                    eff_penalties = bool(raw_pen) if isinstance(raw_pen, (bool, int)) else False
                    overtake_session_id = secrets.token_hex(4)
                    overtake_url = (
                        f"http://{host_ip}:{UI_PORT}/api/server/scripts/"
                        f"overtake_{eff_hud_style}_lb{1 if eff_overtake_lb else 0}_p{1 if eff_penalties else 0}_s{overtake_session_id}.lua"
                    )
            csp_ext_content = self._render_csp_extra_options(
                allow_wrong_way=allow_ww,
                disable_rain_physics=disable_rain,
                overtake_script_url=overtake_url,
                hide_label_car_ids=(
                    ai_car_ids if (is_assettoserver and eff_ai_mode == "traffic" and ai_car_ids) else None
                ),
                director_script_url=director_url,
            )
            if csp_ext_content:
                with open(csp_ext_path, "w", encoding="utf-8") as f:
                    f.write(csp_ext_content)
            elif os.path.exists(csp_ext_path):
                os.remove(csp_ext_path)
        except Exception as e:
            logger.warning("Could not manage csp_extra_options.ini: %s", e)

        # Each server instance needs its own isolated directory to avoid
        # config collisions when running parallel servers.
        ac_server_dir = os.path.dirname(server_exe)
        ac_server_name = os.path.basename(server_exe)
        local_exe = os.path.join(config_dir, ac_server_name)

        # Copy the server executable into the isolated dir
        try:
            shutil.copy2(server_exe, local_exe)
            if not IS_WINDOWS:
                os.chmod(local_exe, os.stat(local_exe).st_mode | 0o111)
        except Exception as e:
            logger.error("Failed to copy server exe %s to %s: %s", server_exe, config_dir, e)
            return {"status": "error", "message": f"Could not copy server exe: {e}"}

        # Sync car/track content from main AC install to this server's content dir
        # AssettoServer uses plain TRACK=<track> (MinimumCSPVersion in extra_cfg.yml handles CSP gating),
        # so CSP track placement and surfaces.ini patching are legacy Kunos acServer.exe only.
        self._sync_server_content(
            config_dir,
            active_cars_list,
            track,
            enable_csp=use_csp_track_hack,
            patch_surfaces=use_csp_track_hack,
            track_layout=effective_track_layout,
        )

        # Copy/link companion DLLs/plugins required by the selected server binary
        for extra in os.listdir(ac_server_dir):
            if extra in (ac_server_name, "cfg", "content", "logs", "server_output.log"):
                continue
            if is_assettoserver and extra.lower() in KUNOS_STEAM_DLLS:
                continue  # Never load Kunos Steam DLLs inside AssettoServer
            src_path = os.path.join(ac_server_dir, extra)
            dst_path = os.path.join(config_dir, extra)
            try:
                if os.path.isfile(src_path):
                    needs_copy = not os.path.exists(dst_path)
                    if not needs_copy:
                        src_stat = os.stat(src_path)
                        dst_stat = os.stat(dst_path)
                        needs_copy = (
                            src_stat.st_size != dst_stat.st_size
                            or int(src_stat.st_mtime) != int(dst_stat.st_mtime)
                        )
                    if needs_copy:
                        shutil.copy2(src_path, dst_path)
                elif os.path.isdir(src_path):
                    if os.path.exists(dst_path):
                        continue
                    if IS_WINDOWS:
                        subprocess.run(
                            ["cmd", "/c", "mklink", "/J", dst_path, src_path],
                            check=False, capture_output=True,
                        )
                    else:
                        os.symlink(src_path, dst_path)
            except Exception:
                pass  # Non-critical

        if hasattr(self.state, "clear_live_overtakes"):
            self.state.clear_live_overtakes(group_id=group_id)
        if hasattr(self.state, "clear_live_positions"):
            self.state.clear_live_positions(group_id=group_id)

        active_group_sid = ""
        if hasattr(self.state, "get_all_sessions"):
            for _s in self.state.get_all_sessions():
                if _s.get("status") == "racing" and str(_s.get("group_id") or "") == str(group_id):
                    active_group_sid = str(_s.get("session_id") or "")
                    break
        if not active_group_sid:
            active_group_sid = str(self.state.get_latest_session_id() or group_id)

        # Start bidirectional ACSP UDP bridge before server boot so startup handshakes are captured
        udp_bridge = ACServerUDPBridge(
            group_id=group_id,
            group_name=group_name,
            track=track,
            track_layout=effective_track_layout or "",
            weather=weather,
            server_plugin_port=udp_plugin_local_port,
            listen_port=udp_plugin_listen_port,
            state=self.state,
            ai_car_ids=set(ai_car_ids),
            overtake_enabled=eff_overtake,
            session_id=active_group_sid,
            mode=str(getattr(group, "mode", "racing") if group else "racing"),
        )
        if not udp_bridge.start():
            logger.warning("Could not start UDP plugin bridge for '%s' on port %d", group_name, udp_plugin_listen_port)
            udp_bridge = None

        # Launch server from the isolated per-group directory
        try:
            self._cleanup_server_logs(config_dir, remove_output_log=False)
            log_path = os.path.join(config_dir, "server_output.log")
            logger.info("%s log -> %s", "AssettoServer" if is_assettoserver else "AC server", log_path)
            log_file = open(log_path, "w")
            try:
                proc = subprocess.Popen(
                    [local_exe],
                    cwd=config_dir,
                    stdin=subprocess.DEVNULL,
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0,  # type: ignore[attr-defined]
                )
            finally:
                log_file.close()

            # ── Health check: wait up to 3s to see if server stays alive ──
            for _ in range(6):
                time.sleep(0.5)
                polled = proc.poll()
                current_log = self._read_text_optional(log_path) if is_assettoserver else ""
                fatal_detected = is_assettoserver and self._has_fatal_startup_log(current_log)
                if polled is not None or fatal_detected:
                    if polled is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                    if udp_bridge is not None:
                        udp_bridge.stop()
                    crash_log = (current_log or self._read_text_optional(log_path))[-3000:] or "(could not read log)"
                    exit_code = proc.returncode if proc.returncode is not None else -1

                    problem_cars: list[str] = []
                    for line in crash_log.splitlines():
                        ll = line.lower()
                        if ("error" in ll or "cannot" in ll or "could not" in ll or "not found" in ll) and "car" in ll:
                            for car_id in active_cars_list:
                                if car_id in line:
                                    problem_cars.append(car_id)

                    if problem_cars:
                        logger.error("Server CRASHED — these cars likely caused it: %s", problem_cars)
                    logger.error(
                        "Server CRASHED on startup (exit code %d) for '%s':\n%s",
                        exit_code, group_name, crash_log,
                    )
                    crash_reason = self._extract_startup_error_reason(crash_log)
                    crash_msg = (
                        f"Dedicated server crashed on startup (exit code {exit_code}): {crash_reason}"
                        if crash_reason
                        else f"Dedicated server crashed on startup (exit code {exit_code})"
                    )
                    return {
                        "status": "error",
                        "message": crash_msg,
                        "server_log": crash_log,
                        "problem_cars": problem_cars,
                        "rejected_cars": list(rejected_cars) if rejected_cars else [],
                        "validated_cars": active_cars_list,
                    }

            backend_label = "assettoserver" if is_assettoserver else "acserver"
            server = ACServerInstance(
                group_id=group_id,
                group_name=group_name,
                port=udp_port,
                http_port=http_port,
                process=proc,
                config_dir=config_dir,
                track=track,
                track_layout=effective_track_layout or "",
                cars=active_cars_list,
                max_clients=total_slots,
                ai_count=eff_ai_count,
                ai_difficulty=ai_difficulty,
                backend=backend_label,
                ai_mode=eff_ai_mode,
                udp_plugin_port=udp_plugin_local_port,
                udp_plugin_listen_port=udp_plugin_listen_port,
                udp_bridge=udp_bridge,
                weather_fx_enabled=eff_weather_fx,
            )
            self._servers[group_id] = server
            if udp_bridge is not None:
                udp_bridge.request_realtime_pos(200)
            logger.info(
                "%s started for '%s' on port %d (PID: %d, AI: %s/%d)",
                backend_label, group_name, udp_port, proc.pid, eff_ai_mode, eff_ai_count,
            )

            # Log generated configs at DEBUG to avoid polluting normal log files
            if logger.isEnabledFor(logging.DEBUG):
                logger.debug("=== server_cfg.ini (%s) ===\n%s", group_name, self._read_text_optional(os.path.join(config_dir, "cfg", "server_cfg.ini")))
                logger.debug("=== entry_list.ini (%s) ===\n%s", group_name, self._read_text_optional(os.path.join(config_dir, "cfg", "entry_list.ini")))
                if is_assettoserver:
                    logger.debug("=== extra_cfg.yml (%s) ===\n%s", group_name, self._read_text_optional(extra_cfg_path))

            result: dict[str, object] = {
                "status": "success",
                "group_id": group_id,
                "port": udp_port,
                "http_port": http_port,
                "pid": proc.pid,
                "log_path": log_path,
                "backend": backend_label,
                "ai_mode": eff_ai_mode,
                "ai_count": eff_ai_count,
                "udp_plugin_port": udp_plugin_local_port,
                "rejected_cars": list(rejected_cars) if rejected_cars else [],
                "validated_cars": active_cars_list,
            }
            if ai_warning:
                result["ai_warning"] = ai_warning
            return result
        except Exception as e:
            if udp_bridge is not None:
                udp_bridge.stop()
            logger.error("Failed to start server: %s", e)
            return {"status": "error", "message": str(e)}

    def stop_server(self, group_id: str) -> dict[str, str]:
        """Stop the dedicated server and UDP plugin bridge for a group."""
        server = self._servers.pop(group_id, None)
        if not server:
            return {"status": "error", "message": "No server found for this group"}

        if server.udp_bridge is not None:
            try:
                server.udp_bridge.stop()
            except Exception as exc:
                logger.debug("Ignoring UDP bridge stop error for '%s': %s", group_id, exc)

        if server.process and server.process.poll() is None:
            server.process.terminate()
            try:
                server.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.process.kill()

        # Delete completed session server logs so verbose AssettoServer logs don't accumulate
        self._cleanup_server_logs(server.config_dir, remove_output_log=True)

        logger.info("Dedicated server (%s) stopped for '%s'", server.backend, server.group_name)
        return {"status": "success"}

    @staticmethod
    def _extract_startup_error_reason(log_text: str) -> str:
        """Extract a concise, human-readable AssettoServer startup failure reason."""
        if not log_text:
            return ""
        for raw_line in log_text.splitlines():
            cleaned = raw_line.replace("\ufffd", "").strip()
            if not cleaned:
                continue
            if "Mismatched AI spline" in cleaned or "No ai folder found" in cleaned:
                return cleaned
        for raw_line in log_text.splitlines():
            cleaned = raw_line.replace("\ufffd", "").strip()
            if "ConfigurationException:" in cleaned:
                after = cleaned.split("ConfigurationException:", 1)[1].strip()
                if after:
                    return after
        return ""

    @staticmethod
    def _has_fatal_startup_log(log_text: str) -> bool:
        """Detect fatal AssettoServer startup errors even if the process blocks on a keypress."""
        if not log_text:
            return False
        return any(
            marker in log_text
            for marker in (
                "AssettoServer has failed to start",
                "Error starting server",
                "Press any other key to exit",
                " [FTL] ",
            )
        )

    @staticmethod
    def _cleanup_server_logs(config_dir: str, *, remove_output_log: bool = True) -> None:
        """Remove accumulated AssettoServer/acServer log files to keep disk usage small."""
        if not config_dir:
            return
        logs_dir = os.path.join(config_dir, "logs")
        if os.path.isdir(logs_dir):
            shutil.rmtree(logs_dir, ignore_errors=True)
        if remove_output_log:
            output_log = os.path.join(config_dir, "server_output.log")
            if os.path.isfile(output_log):
                try:
                    os.remove(output_log)
                except OSError:
                    pass

    def stop_all(self) -> None:
        """Stop all running servers."""
        for gid in list(self._servers.keys()):
            self.stop_server(gid)

    def get_server_ip_port(self, group_id: str) -> tuple[str, int, int] | None:
        """Get the IP:port:http_port for a group's server (for rig connection)."""
        server = self._servers.get(group_id)
        if server and server.process and server.process.poll() is None:
            # Return the actual LAN IP so rigs on other machines can connect
            from shared.utils import get_local_ip
            lan_ip = get_local_ip()
            return (lan_ip, server.port, server.http_port)
        return None

    _DEFAULT_ASSETTOSERVER_FEATURES: tuple[str, ...] = (
        "SPECTATING_AWARE",
        "LOWER_CLIENTS_SENDING_RATE",
        "EMOJI",
    )

    @staticmethod
    def _extract_csp_features(payload: object) -> list[str]:
        """Extract deduplicated CSP feature tokens from server /INFO or /api/details JSON."""
        if not isinstance(payload, dict):
            return []
        result: list[str] = []
        seen: set[str] = set()
        for key in ("features", "extraFeatures", "cfeature"):
            raw = payload.get(key)
            if isinstance(raw, (list, tuple)):
                items = [str(item).strip() for item in raw]
            elif isinstance(raw, str):
                items = [part.strip() for part in raw.split(",")]
            else:
                continue
            for token in items:
                if token and token not in seen:
                    seen.add(token)
                    result.append(token)
        return result

    @classmethod
    def _fetch_server_csp_features(
        cls,
        http_port: int,
        *,
        weather_fx_enabled: bool = True,
        timeout: float = 0.5,
    ) -> list[str]:
        """Query local AssettoServer HTTP metadata for advertised CSP feature flags."""
        for path in ("/INFO", "/api/details"):
            url = f"http://127.0.0.1:{http_port}{path}"
            try:
                with urllib.request.urlopen(url, timeout=timeout) as resp:
                    payload = json.loads(resp.read().decode("utf-8", errors="replace"))
                features = cls._extract_csp_features(payload)
                if features:
                    return features
            except Exception:
                continue
        fallback: list[str] = ["WEATHERFX_V1"] if weather_fx_enabled else []
        fallback.extend(cls._DEFAULT_ASSETTOSERVER_FEATURES)
        return fallback

    def get_server_connection_info(self, group_id: str) -> dict[str, object] | None:
        """Get full connection metadata for a group's running server."""
        server = self._servers.get(group_id)
        if server and server.process and server.process.poll() is None:
            from shared.utils import get_local_ip
            lan_ip = get_local_ip()
            if server.backend == "assettoserver" and not server.csp_features:
                server.csp_features = self._fetch_server_csp_features(
                    server.http_port,
                    weather_fx_enabled=server.weather_fx_enabled,
                )
            return {
                "ip": lan_ip,
                "port": server.port,
                "http_port": server.http_port,
                "server_name": f"Ridge - {server.group_name}",
                "backend": server.backend,
                "is_assettoserver": server.backend == "assettoserver",
                "track_layout": server.track_layout,
                "csp_features": list(server.csp_features) if server.backend == "assettoserver" else [],
            }
        return None

    def set_live_weather(self, group_id: str, weather: str, transition_sec: int = 0) -> dict[str, object]:
        """Push live CSP WeatherFX change to a running server via the UDP bridge."""
        server = self._servers.get(group_id)
        if not server or not server.process or server.process.poll() is not None:
            return {"status": "error", "message": "Server is not running for this group"}
        if not server.udp_bridge:
            return {"status": "error", "message": "UDP plugin bridge is not active for this server"}
        ok = server.udp_bridge.set_weather(weather, transition_sec=transition_sec)
        return {
            "status": "success" if ok else "error",
            "weather": weather,
            "transition_sec": transition_sec,
            "message": "" if ok else "Failed to send /setcspweather command",
        }

    def broadcast_chat(self, group_id: str, message: str) -> dict[str, object]:
        """Broadcast a server chat message to all connected drivers."""
        server = self._servers.get(group_id)
        if not server or not server.process or server.process.poll() is not None:
            return {"status": "error", "message": "Server is not running for this group"}
        if not server.udp_bridge:
            return {"status": "error", "message": "UDP plugin bridge is not active for this server"}
        ok = server.udp_bridge.broadcast_chat(message)
        return {"status": "success" if ok else "error", "message": "" if ok else "Broadcast failed"}

    def send_admin_command(self, group_id: str, command: str) -> dict[str, object]:
        """Send an ACSP admin command (e.g. /setcspweather, /next_session) to a server."""
        server = self._servers.get(group_id)
        if not server or not server.process or server.process.poll() is not None:
            return {"status": "error", "message": "Server is not running for this group"}
        if not server.udp_bridge:
            return {"status": "error", "message": "UDP plugin bridge is not active for this server"}
        ok = server.udp_bridge.send_admin_command(command)
        return {"status": "success" if ok else "error", "command": command}

    def get_group_telemetry(self, group_id: str) -> dict[str, object]:
        """Return live ACSP UDP bridge telemetry and active car/lap state for a group."""
        server = self._servers.get(group_id)
        if not server:
            return {"status": "error", "message": "No server found for this group", "active": False}
        if not server.udp_bridge:
            return {"status": "success", "active": False, "backend": server.backend}
        return {"status": "success", "active": True, "backend": server.backend, **server.udp_bridge.get_status()}

    def preview_group_configs(self, group_id: str) -> dict[str, object]:
        """Return server_cfg.ini, extra_cfg.yml, and entry_list.ini contents for a group."""
        group = self.state.get_group(group_id)
        if not group:
            return {"status": "error", "message": "Group not found"}

        config_dir = os.path.join(self._work_dir, group_id)
        cfg_dir = os.path.join(config_dir, "cfg")
        server_cfg = self._read_text_optional(os.path.join(cfg_dir, "server_cfg.ini"))
        extra_cfg = self._read_text_optional(os.path.join(cfg_dir, "extra_cfg.yml"))
        entry_list = self._read_text_optional(os.path.join(cfg_dir, "entry_list.ini"))
        csp_extra_options = self._read_text_optional(os.path.join(cfg_dir, "csp_extra_options.ini"))

        _, is_assettoserver = self._resolve_server_exe()
        cars = list(getattr(group, "car_pool", []) or []) or ["ks_ferrari_488_gt3"]
        traffic_pool = list(getattr(group, "traffic_car_pool", []) or [])
        all_preview_cars = sorted(set(cars) | set(traffic_pool))
        ai_mode = (getattr(group, "ai_mode", "race") or "race").lower()
        traffic_density = int(getattr(group, "traffic_density", 10))
        raw_ai_count = int(getattr(group, "ai_count", 0))
        eff_ai_count = (
            0
            if ai_mode == "off"
            else (raw_ai_count if raw_ai_count > 0 else (traffic_density if ai_mode == "traffic" else 0))
        )
        total_slots = max(len(group.rig_ids) + eff_ai_count, 10)
        enable_csp = bool(getattr(self.state.settings, "enable_csp", False))
        raw_base = getattr(self.state.settings, "udp_plugin_base_port", DEFAULT_UDP_PLUGIN_BASE_PORT)
        plugin_base = int(raw_base) if isinstance(raw_base, (int, str)) and str(raw_base).isdigit() else DEFAULT_UDP_PLUGIN_BASE_PORT

        raw_group_tl = getattr(group, "track_layout", None)
        effective_track_layout = resolve_track_layout(
            self._resolve_ac_root(),
            group.track,
            raw_group_tl if isinstance(raw_group_tl, str) else None,
            prefer_ai=(ai_mode in ("race", "traffic") and eff_ai_count > 0),
        )

        # Generate in-memory previews dynamically when configs haven't been created on disk yet
        preview_ai_car_ids: list[int] = []
        if not entry_list:
            preview_cap = min(eff_ai_count, self.MAX_UNIQUE_AI_CAR_MODELS) if eff_ai_count > 0 else 0
            preview_traffic_pool = (
                traffic_pool[:preview_cap] if (traffic_pool and preview_cap > 0) else (traffic_pool or None)
            )
            preview_ai_pool = cars[:preview_cap] if (cars and preview_cap > 0) else cars
            entry_list, preview_ai_car_ids = self._render_entry_list(
                group.rig_ids,
                all_preview_cars,
                eff_ai_count,
                group.ai_difficulty,
                total_slots,
                is_assettoserver=is_assettoserver,
                ai_mode=ai_mode,
                traffic_cars=preview_traffic_pool,
                ai_cars=preview_ai_pool,
            )

        preview_active_cars = self._extract_entry_list_models(entry_list) or all_preview_cars[:1]

        if not server_cfg:
            server_cfg = self._write_server_cfg(
                config_dir,
                group.name,
                group.track,
                preview_active_cars,
                BASE_UDP_PORT,
                BASE_TCP_PORT,
                BASE_HTTP_PORT,
                group.race_laps,
                group.practice_time,
                group.qualy_time,
                total_slots,
                group.weather,
                group.sun_angle,
                group.time_mult,
                enable_csp=enable_csp,
                write_to_disk=False,
                track_layout=effective_track_layout or "",
                practice_enabled=group.practice_enabled,
                qualy_enabled=group.qualy_enabled,
                race_enabled=group.race_enabled,
                unlimited_fuel=group.unlimited_fuel,
                damage_enabled=group.damage_enabled,
                penalties_enabled=group.penalties_enabled,
                udp_plugin_local_port=plugin_base,
                udp_plugin_address=f"127.0.0.1:{plugin_base + 1}",
                ai_mode=ai_mode,
                is_assettoserver=is_assettoserver,
                ai_count=eff_ai_count,
                freeplay=bool(getattr(group, "freeplay", False)),
                ambient_temp=int(getattr(group, "ambient_temp", 26)),
                track_grip=int(getattr(group, "track_grip", 100)),
            ) or ""

        raw_overtake = getattr(group, "overtake_enabled", False)
        eff_overtake = bool(raw_overtake) if isinstance(raw_overtake, (bool, int)) else False

        if not extra_cfg:
            extra_cfg = self._write_extra_cfg_yml(
                config_dir,
                ai_mode=ai_mode,
                ai_count=eff_ai_count,
                ai_difficulty=group.ai_difficulty,
                traffic_density=traffic_density,
                traffic_max_speed_kph=int(getattr(group, "traffic_max_speed_kph", 100)),
                traffic_aggression=float(getattr(group, "traffic_aggression", 0.5)),
                traffic_two_way=bool(getattr(group, "traffic_two_way", False)),
                weather_fx_enabled=bool(getattr(group, "weather_fx_enabled", True)),
                rain_grip_reduction=float(getattr(group, "rain_grip_reduction", 0.15)),
                dynamic_weather=bool(getattr(group, "dynamic_weather", False)),
                weather_transition_sec=int(getattr(group, "weather_transition_sec", 180)),
                max_clients=total_slots,
                enable_csp=enable_csp,
                overtake_enabled=eff_overtake,
                write_to_disk=False,
            )

        if not csp_extra_options:
            raw_ww = getattr(group, "allow_wrong_way", False)
            allow_ww = bool(raw_ww) if isinstance(raw_ww, (bool, int)) else False
            eff_wfx = bool(getattr(group, "weather_fx_enabled", True))
            eff_rain = float(getattr(group, "rain_grip_reduction", 0.15))
            disable_rain = is_assettoserver and eff_wfx and eff_rain <= 0
            raw_ov_lb = getattr(group, "overtake_leaderboard_enabled", True)
            eff_ov_lb = bool(raw_ov_lb) if isinstance(raw_ov_lb, (bool, int)) else True
            raw_style = getattr(group, "overtake_hud_style", "nohesi")
            eff_style = normalize_hud_style(raw_style if isinstance(raw_style, str) else "nohesi")
            overtake_url = None
            if is_assettoserver and eff_overtake:
                from shared.utils import get_local_ip

                raw_pen = getattr(group, "penalties_enabled", False)
                eff_penalties = bool(raw_pen) if isinstance(raw_pen, (bool, int)) else False
                overtake_url = (
                    f"http://{get_local_ip()}:{UI_PORT}/api/server/scripts/"
                    f"overtake_{eff_style}_lb{1 if eff_ov_lb else 0}_p{1 if eff_penalties else 0}.lua"
                )
            csp_extra_options = self._render_csp_extra_options(
                allow_wrong_way=allow_ww,
                disable_rain_physics=disable_rain,
                overtake_script_url=overtake_url,
                hide_label_car_ids=(
                    preview_ai_car_ids
                    if (is_assettoserver and ai_mode == "traffic" and preview_ai_car_ids)
                    else None
                ),
            )

        return {
            "status": "success",
            "config": server_cfg,
            "extra_cfg": extra_cfg,
            "entry_list": entry_list,
            "csp_extra_options": csp_extra_options,
        }

    # ------------------------------------------------------------------
    # Content sync  — ensure server/content/ mirrors main AC content/
    # ------------------------------------------------------------------

    _CLIENT_ONLY_TRACK_DIRS: frozenset[str] = frozenset({
        "ui",
        "skins",
        "sfx",
        "extension",
        "textures",
        "texture",
    })

    @staticmethod
    def _link_or_copy_file(src_path: str, dst_path: str, *, allow_hardlink: bool = False) -> bool:
        """Ensure dst_path mirrors src_path; returns True if dst_path was created or updated."""
        os.makedirs(os.path.dirname(dst_path), exist_ok=True)
        try:
            src_stat = os.stat(src_path)
            if os.path.exists(dst_path):
                dst_stat = os.stat(dst_path)
                if allow_hardlink:
                    if src_stat.st_size == dst_stat.st_size:
                        return False
                elif src_stat.st_size == dst_stat.st_size and int(src_stat.st_mtime) == int(dst_stat.st_mtime):
                    return False
        except OSError:
            pass

        if allow_hardlink:
            if os.path.exists(dst_path):
                try:
                    os.remove(dst_path)
                except OSError:
                    pass
            try:
                os.link(src_path, dst_path)
                return True
            except OSError:
                pass

        shutil.copy2(src_path, dst_path)
        return True

    @staticmethod
    def _prune_stale_ai_files(src_ai_dir: str, dst_ai_dir: str, ac_server_dir: str) -> bool:
        """Delete stale spline files in dst_ai_dir absent from src_ai_dir and clear .aic1 cache."""
        if not os.path.isdir(dst_ai_dir):
            return False
        src_names: set[str] = set()
        if os.path.isdir(src_ai_dir):
            try:
                src_names = {
                    fname
                    for fname in os.listdir(src_ai_dir)
                    if os.path.isfile(os.path.join(src_ai_dir, fname))
                }
            except OSError:
                return False

        removed = False
        try:
            for fname in list(os.listdir(dst_ai_dir)):
                low = fname.lower()
                is_spline_related = (
                    low.endswith((".ai", ".aip", ".ai.gz"))
                    or low in ("payload.bin", "payloads.bin", "config.yml")
                )
                if not is_spline_related or fname in src_names:
                    continue
                target = os.path.join(dst_ai_dir, fname)
                if os.path.isfile(target):
                    try:
                        os.remove(target)
                        removed = True
                    except OSError:
                        pass
        except OSError:
            return False

        if removed:
            cache_dir = os.path.join(ac_server_dir, "cache")
            if os.path.isdir(cache_dir):
                for cname in os.listdir(cache_dir):
                    if cname.lower().endswith(".aic1"):
                        try:
                            os.remove(os.path.join(cache_dir, cname))
                        except OSError:
                            pass
            logger.info("Pruned stale AI spline file(s) from %s", dst_ai_dir)
        return removed

    @staticmethod
    def _select_ai_car_pool(
        candidate_pool: list[str],
        ai_count: int,
        max_unique: int = MAX_UNIQUE_AI_CAR_MODELS,
    ) -> list[str]:
        """Deduplicate candidate cars and randomly sample up to min(ai_count, max_unique)."""
        unique_pool = list(dict.fromkeys(c for c in candidate_pool if c))
        if ai_count <= 0 or not unique_pool:
            return []
        cap = min(ai_count, max_unique)
        if len(unique_pool) > cap:
            return random.sample(unique_pool, cap)
        return unique_pool

    @staticmethod
    def _extract_entry_list_models(entry_list_text: str) -> list[str]:
        """Extract sorted unique car model IDs actually used in entry_list.ini."""
        models: set[str] = set()
        for line in entry_list_text.splitlines():
            stripped = line.strip()
            if stripped.startswith("MODEL="):
                model = stripped.split("=", 1)[1].strip()
                if model:
                    models.add(model)
        return sorted(models)

    @classmethod
    def _sync_car_dir(cls, src_car: str, dst_car: str) -> int:
        """Sync only server-required car files (data.acd, data/, collider.kn5, ui/ui_car.json)."""
        os.makedirs(dst_car, exist_ok=True)
        updated = 0

        data_acd = os.path.join(src_car, "data.acd")
        if os.path.isfile(data_acd):
            if cls._link_or_copy_file(data_acd, os.path.join(dst_car, "data.acd"), allow_hardlink=False):
                updated += 1

        collider = os.path.join(src_car, "collider.kn5")
        if os.path.isfile(collider):
            if cls._link_or_copy_file(collider, os.path.join(dst_car, "collider.kn5"), allow_hardlink=True):
                updated += 1

        ui_json = os.path.join(src_car, "ui", "ui_car.json")
        if os.path.isfile(ui_json):
            if cls._link_or_copy_file(ui_json, os.path.join(dst_car, "ui", "ui_car.json"), allow_hardlink=False):
                updated += 1

        src_data_dir = os.path.join(src_car, "data")
        if os.path.isdir(src_data_dir):
            for walk_root, _dirnames, filenames in os.walk(src_data_dir):
                rel_root = os.path.relpath(walk_root, src_data_dir)
                for fname in filenames:
                    src_file = os.path.join(walk_root, fname)
                    rel_file = os.path.join("data", fname) if rel_root == "." else os.path.join("data", rel_root, fname)
                    dst_file = os.path.join(dst_car, rel_file)
                    if cls._link_or_copy_file(src_file, dst_file, allow_hardlink=False):
                        updated += 1

        return updated

    def _sync_server_content(
        self,
        ac_server_dir: str,
        cars: list[str],
        track: str,
        enable_csp: bool = False,
        *,
        patch_surfaces: bool | None = None,
        track_layout: str | None = None,
    ) -> None:
        """Sync car/track data from main AC install into the server's content dir."""
        main_content = self._resolve_ac_content_dir()
        server_content = os.path.join(ac_server_dir, "content")
        should_patch_surfaces = enable_csp if patch_surfaces is None else patch_surfaces

        if not os.path.isdir(main_content):
            logger.warning("Main AC content dir not found: %s", main_content)
            return

        # --- Sync cars (slim server-only files: data.acd, data/, collider.kn5, ui/ui_car.json) ---
        synced_cars = 0
        updated_files = 0
        for car_id in cars:
            src = os.path.join(main_content, "cars", car_id)
            dst = os.path.join(server_content, "cars", car_id)
            if not os.path.isdir(src):
                logger.warning("Car '%s' not found in main AC content: %s", car_id, src)
                continue
            try:
                changed = self._sync_car_dir(src, dst)
                if changed > 0:
                    synced_cars += 1
                    updated_files += changed
            except Exception as e:
                logger.warning("Failed to sync car '%s': %s", car_id, e)
        if synced_cars > 0:
            logger.info(
                "Synced %d/%d car(s) to server content (%d server-only files updated)",
                synced_cars, len(cars), updated_files,
            )
        # Prune stale car folders no longer in this server's active car list
        cars_root_dst = os.path.join(server_content, "cars")
        active_car_set = set(cars)
        if os.path.isdir(cars_root_dst) and active_car_set:
            try:
                for existing_car in list(os.listdir(cars_root_dst)):
                    if existing_car not in active_car_set:
                        stale_car_dir = os.path.join(cars_root_dst, existing_car)
                        if os.path.isdir(stale_car_dir):
                            shutil.rmtree(stale_car_dir, ignore_errors=True)
            except OSError:
                pass

        # --- Sync track (self-healing walk, skipping client-only dirs, hardlinking .kn5) ---
        track_parts = track.split("/", 1)
        track_base = track_parts[0]
        src = os.path.join(main_content, "tracks", track_base)

        if enable_csp:
            dst = os.path.join(server_content, "tracks", "csp", track_base)
        else:
            dst = os.path.join(server_content, "tracks", track_base)

        if os.path.isdir(src):
            existed_before = os.path.isdir(dst)
            os.makedirs(dst, exist_ok=True)
            root_surfaces_rel = os.path.normpath(os.path.join("data", "surfaces.ini"))
            copied_count = 0
            try:
                for walk_root, dirnames, filenames in os.walk(src):
                    rel_root = os.path.relpath(walk_root, src)
                    if rel_root == ".":
                        rel_root = ""
                        dirnames[:] = [
                            d for d in dirnames if d.lower() not in self._CLIENT_ONLY_TRACK_DIRS
                        ]
                    for fname in filenames:
                        src_file = os.path.join(walk_root, fname)
                        rel_file = os.path.join(rel_root, fname) if rel_root else fname
                        dst_file = os.path.join(dst, rel_file)

                        is_kn5 = fname.lower().endswith(".kn5")
                        is_surfaces = fname.lower() == "surfaces.ini" and os.path.basename(walk_root).lower() == "data"
                        if is_surfaces and should_patch_surfaces and os.path.normpath(rel_file) == root_surfaces_rel:
                            if not os.path.isfile(dst_file):
                                os.makedirs(os.path.dirname(dst_file), exist_ok=True)
                                with open(src_file, "r", encoding="utf-8", errors="ignore") as f:
                                    content = f.read()
                                new_content = content.replace("[SURFACE_0]", "[CSPFACE_0]", 1)
                                with open(dst_file, "w", encoding="utf-8") as f:
                                    f.write(new_content)
                                if new_content != content:
                                    logger.info("Patched surfaces.ini for CSP track %s", track_base)
                                copied_count += 1
                            continue

                        if is_surfaces and not should_patch_surfaces:
                            needs_restore = not os.path.isfile(dst_file)
                            if not needs_restore:
                                with open(src_file, "rb") as sf, open(dst_file, "rb") as df:
                                    needs_restore = sf.read() != df.read()
                            if needs_restore:
                                os.makedirs(os.path.dirname(dst_file), exist_ok=True)
                                shutil.copy2(src_file, dst_file)
                                if existed_before:
                                    logger.info("Restored unmodified surfaces.ini for %s/%s", track_base, rel_file)
                                copied_count += 1
                            continue

                        if self._link_or_copy_file(src_file, dst_file, allow_hardlink=is_kn5):
                            copied_count += 1
                if not existed_before:
                    logger.info("Synced track to server content: %s (CSP path: %s, %d files)", track_base, enable_csp, copied_count)
                elif copied_count > 0:
                    logger.info("Repaired/updated %d file(s) in server track content: %s", copied_count, track_base)
            except Exception as e:
                logger.warning("Failed to sync track '%s': %s", track_base, e)

            # Bidirectional AI spline bridge for multi-layout tracks on AssettoServer
            if track_layout:
                src_layout_dir = os.path.join(src, track_layout)
                src_layout_ai = os.path.join(src_layout_dir, "ai")
                src_root_ai = os.path.join(src, "ai")
                dst_layout_dir = os.path.join(dst, track_layout)
                dst_layout_ai = os.path.join(dst_layout_dir, "ai")
                dst_root_ai = os.path.join(dst, "ai")

                if os.path.isdir(src_layout_ai) and _has_spline_in_dir(src_layout_dir):
                    # Layout -> Root: mirror active layout's ai/ into dst/ai/ so AssettoServer finds it at either path
                    try:
                        os.makedirs(dst_layout_ai, exist_ok=True)
                        os.makedirs(dst_root_ai, exist_ok=True)
                        self._prune_stale_ai_files(src_layout_ai, dst_layout_ai, ac_server_dir)
                        src_entries: dict[str, bytes] = {}
                        for fname in sorted(os.listdir(src_layout_ai)):
                            sf = os.path.join(src_layout_ai, fname)
                            if os.path.isfile(sf):
                                with open(sf, "rb") as f:
                                    src_entries[fname] = f.read()
                                self._link_or_copy_file(sf, os.path.join(dst_layout_ai, fname), allow_hardlink=False)

                        dst_entries: dict[str, bytes] = {}
                        for fname in sorted(os.listdir(dst_root_ai)):
                            df = os.path.join(dst_root_ai, fname)
                            if os.path.isfile(df):
                                with open(df, "rb") as f:
                                    dst_entries[fname] = f.read()

                        spline_changed = dst_entries != src_entries
                        if spline_changed:
                            for fname in list(dst_entries.keys()):
                                low = fname.lower()
                                if (
                                    low.endswith((".ai", ".aip", ".ai.gz"))
                                    or low in ("payload.bin", "payloads.bin", "config.yml")
                                ):
                                    try:
                                        os.remove(os.path.join(dst_root_ai, fname))
                                    except OSError:
                                        pass
                            for fname, _ in src_entries.items():
                                shutil.copy2(os.path.join(src_layout_ai, fname), os.path.join(dst_root_ai, fname))
                            cache_dir = os.path.join(ac_server_dir, "cache")
                            if os.path.isdir(cache_dir):
                                for cname in os.listdir(cache_dir):
                                    if cname.lower().endswith(".aic1"):
                                        try:
                                            os.remove(os.path.join(cache_dir, cname))
                                        except OSError:
                                            pass
                            logger.info("Bridged layout AI spline into root dir: %s/%s/ai -> %s/ai", track_base, track_layout, track_base)
                    except Exception as e:
                        logger.warning("Failed to bridge layout AI spline into %s/ai: %s", track_base, e)
                elif os.path.isdir(src_root_ai) and _has_spline_in_dir(src) and not _has_spline_in_dir(dst_layout_dir):
                    # Root -> Layout: copy shared root ai/ into dst/<layout>/ai/
                    try:
                        os.makedirs(dst_layout_ai, exist_ok=True)
                        os.makedirs(dst_root_ai, exist_ok=True)
                        self._prune_stale_ai_files(src_root_ai, dst_layout_ai, ac_server_dir)
                        self._prune_stale_ai_files(src_root_ai, dst_root_ai, ac_server_dir)
                        shutil.copytree(src_root_ai, dst_layout_ai, dirs_exist_ok=True)
                        shutil.copytree(src_root_ai, dst_root_ai, dirs_exist_ok=True)
                        logger.info("Copied root AI spline into layout dir: %s/%s/ai", track_base, track_layout)
                    except Exception as e:
                        logger.warning("Failed to bridge root AI spline into %s/%s/ai: %s", track_base, track_layout, e)
                else:
                    self._prune_stale_ai_files(src_root_ai, dst_root_ai, ac_server_dir)
                    self._prune_stale_ai_files(src_layout_ai, dst_layout_ai, ac_server_dir)
            else:
                self._prune_stale_ai_files(os.path.join(src, "ai"), os.path.join(dst, "ai"), ac_server_dir)
        else:
            logger.warning("Track '%s' not found in main AC content: %s", track_base, src)

        # Prune stale track folders so each server keeps only the active track on disk
        for tracks_parent in (
            os.path.join(server_content, "tracks"),
            os.path.join(server_content, "tracks", "csp"),
        ):
            if not os.path.isdir(tracks_parent):
                continue
            try:
                for existing_track in list(os.listdir(tracks_parent)):
                    if existing_track == track_base:
                        continue
                    if os.path.basename(tracks_parent) == "tracks" and existing_track == "csp":
                        continue
                    stale_track_dir = os.path.join(tracks_parent, existing_track)
                    if os.path.isdir(stale_track_dir):
                        shutil.rmtree(stale_track_dir, ignore_errors=True)
            except OSError:
                pass

    # ------------------------------------------------------------------
    # Config generation
    # ------------------------------------------------------------------

    def _write_extra_cfg_yml(
        self,
        config_dir: str,
        *,
        ai_mode: str = "race",
        ai_count: int = 0,
        ai_difficulty: int = 80,
        traffic_density: int = 10,
        traffic_max_speed_kph: int = 100,
        traffic_aggression: float = 0.5,
        traffic_two_way: bool = False,
        weather_fx_enabled: bool = True,
        rain_grip_reduction: float = 0.15,
        dynamic_weather: bool = False,
        weather_transition_sec: int = 180,
        max_clients: int = 10,
        enable_csp: bool = False,
        overtake_enabled: bool = False,
        write_to_disk: bool = True,
    ) -> str:
        """Generate AssettoServer extra_cfg.yml using pure Python (no PyYAML dependency)."""
        mode = (ai_mode or "race").lower()
        enable_ai = mode in ("race", "traffic") and (ai_count > 0 or mode == "traffic")

        lines: list[str] = [
            "# Auto-generated by CorsaConnect Orchestrator for AssettoServer",
            f"EnableAi: {'true' if enable_ai else 'false'}",
        ]

        if not enable_ai:
            lines.append("AiParams: {}")
        elif mode == "traffic":
            target_count = max(ai_count, traffic_density, 1)
            per_player = max(1, traffic_density)
            aggr = max(0.0, min(1.0, float(traffic_aggression)))
            lines.extend([
                "AiParams:",
                f"  MaxAiTargetCount: {target_count}",
                f"  AiPerPlayerTargetCount: {per_player}",
                "  PlayerRadiusMeters: 500",
                "  PlayerPositionOffsetMeters: 100",
                "  PlayerAfkTimeoutSeconds: 10",
                "  MaxPlayerDistanceToAiSplineMeters: 20",
                "  MinSpawnDistancePoints: 120",
                "  MaxSpawnDistancePoints: 400",
                f"  MinAiSafetyDistanceMeters: {round(20 - 12 * aggr)}",
                f"  MaxAiSafetyDistanceMeters: {round(55 - 30 * aggr)}",
                f"  MaxSpeedKph: {max(30, int(traffic_max_speed_kph))}",
                f"  RightLaneOffsetKph: {round(10 + 15 * aggr)}",
                f"  MaxSpeedVariationPercent: {round(0.10 + 0.15 * aggr, 2)}",
                f"  DefaultAcceleration: {round(2.0 + 3.0 * aggr, 2)}",
                f"  DefaultDeceleration: {round(7.5 + 4.5 * aggr, 2)}",
                f"  CorneringSpeedFactor: {round(0.75 + 0.30 * aggr, 2)}",
                f"  CorneringBrakeDistanceFactor: {round(2.8 - 1.2 * aggr, 2)}",
                f"  CorneringBrakeForceFactor: {round(0.55 + 0.35 * aggr, 2)}",
                "  SplineHeightOffsetMeters: 0.0",
                f"  TwoWayTraffic: {'true' if traffic_two_way else 'false'}",
            ])
        else:
            race_ai_count = max(0, ai_count)
            t = max(0.0, min(1.0, float(ai_difficulty) / 100.0))
            lines.extend([
                "AiParams:",
                f"  MaxAiTargetCount: {race_ai_count}",
                f"  AiPerPlayerTargetCount: {race_ai_count}",
                "  PlayerRadiusMeters: 2000",
                "  MaxPlayerDistanceToAiSplineMeters: 50",
                "  MinSpawnDistancePoints: 50",
                "  MaxSpawnDistancePoints: 200",
                f"  MinAiSafetyDistanceMeters: {round(12 - 8 * t)}",
                f"  MaxAiSafetyDistanceMeters: {round(35 - 23 * t)}",
                f"  MaxSpeedKph: {round(110 + 210 * t)}",
                f"  MaxSpeedVariationPercent: {round(0.15 - 0.10 * t, 2)}",
                f"  DefaultAcceleration: {round(2.5 + 7.5 * t, 2)}",
                f"  DefaultDeceleration: {round(6.0 + 12.0 * t, 2)}",
                f"  CorneringSpeedFactor: {round(0.65 + 0.70 * t, 2)}",
                f"  CorneringBrakeDistanceFactor: {round(3.0 - 1.9 * t, 2)}",
                f"  CorneringBrakeForceFactor: {round(0.55 + 0.45 * t, 2)}",
                "  SplineHeightOffsetMeters: 0.0",
                "  TwoWayTraffic: false",
            ])

        lines.append(f"EnableWeatherFx: {'true' if weather_fx_enabled else 'false'}")
        if weather_fx_enabled or enable_csp or enable_ai or overtake_enabled:
            lines.append("MinimumCSPVersion: 1937")
        if overtake_enabled:
            lines.append("EnableClientMessages: true")
        lines.extend([
            "IgnoreConfigurationErrors:",
            "  MissingCarChecksums: true",
            "  MissingTrackParams: true",
            "  WrongServerDetails: true",
            "  UnsafeAdminWhitelist: true",
        ])

        if dynamic_weather:
            lines.extend([
                "EnablePlugins:",
                "  - RandomWeatherPlugin",
            ])

        yml_str = "\n".join(lines) + "\n"
        if write_to_disk:
            cfg_dir = os.path.join(config_dir, "cfg")
            os.makedirs(cfg_dir, exist_ok=True)
            yml_path = os.path.join(cfg_dir, "extra_cfg.yml")
            with open(yml_path, "w", encoding="utf-8") as f:
                f.write(yml_str)

            rw_path = os.path.join(cfg_dir, "plugin_random_weather_cfg.yml")
            if dynamic_weather:
                t_sec = max(10, int(weather_transition_sec))
                rw_yml = (
                    "# Auto-generated by CorsaConnect Orchestrator for AssettoServer RandomWeatherPlugin\n"
                    "MinWeatherDurationMinutes: 15\n"
                    "MaxWeatherDurationMinutes: 45\n"
                    f"MinTransitionDurationSeconds: {t_sec}\n"
                    f"MaxTransitionDurationSeconds: {max(t_sec, t_sec * 2)}\n"
                )
                with open(rw_path, "w", encoding="utf-8") as f:
                    f.write(rw_yml)
            elif os.path.isfile(rw_path):
                try:
                    os.remove(rw_path)
                except OSError:
                    pass

            logger.info("Wrote extra_cfg.yml: ai_mode=%s enable_ai=%s weather_fx=%s", mode, enable_ai, weather_fx_enabled)
        return yml_str

    def _write_server_cfg(
        self,
        config_dir: str,
        name: str,
        track: str,
        cars: list[str],
        udp_port: int,
        tcp_port: int,
        http_port: int,
        race_laps: int,
        practice_time: int,
        qualy_time: int,
        max_clients: int,
        weather: str,
        sun_angle: int = -16,
        time_mult: int = 1,
        enable_csp: bool = False,
        write_to_disk: bool = True,
        track_layout: str | None = None,
        practice_enabled: bool = False,
        qualy_enabled: bool = False,
        race_enabled: bool = True,
        unlimited_fuel: bool = False,
        damage_enabled: bool = True,
        penalties_enabled: bool = False,
        udp_plugin_local_port: int | None = None,
        udp_plugin_address: str = "",
        ai_mode: str = "race",
        is_assettoserver: bool = False,
        ai_count: int = 0,
        freeplay: bool = False,
        ambient_temp: int = 26,
        track_grip: int = 100,
    ) -> str | None:
        """Write server_cfg.ini for an AC dedicated server."""
        if not cars:
            return None  # Cannot write server config without any cars
        car_str = ";".join(cars)

        use_kunos_csp_plugin = enable_csp and not is_assettoserver
        if use_kunos_csp_plugin:
            base_track = f"csp/2000/../D/../{track}"
        else:
            base_track = track

        config_track = DEFAULT_TRACK_LAYOUTS.get(track, "") if track_layout is None else track_layout

        # AssettoServer traffic/AI requires Practice open; Freeplay / all-off defaults to 120 min (2h)
        ai_mode_norm = (ai_mode or "race").lower()
        is_traffic = ai_mode_norm == "traffic"
        needs_ai_practice = is_traffic or (is_assettoserver and ai_mode_norm == "race" and ai_count > 0)
        no_session_selected = not practice_enabled and not qualy_enabled and not race_enabled
        if freeplay or no_session_selected:
            effective_practice = True
            effective_qualy = False
            effective_race = False
            force_two_hour_practice = True
        else:
            effective_practice = practice_enabled or needs_ai_practice
            effective_qualy = qualy_enabled
            effective_race = race_enabled and not (is_assettoserver and is_traffic)
            force_two_hour_practice = False
        plugin_local_port_str = str(udp_plugin_local_port) if udp_plugin_local_port else ""

        cfg = (
            f"[SERVER]\n"
            f"NAME=Ridge - {name}\n"
            f"CARS={car_str}\n"
            f"CONFIG_TRACK={config_track}\n"
            f"TRACK={base_track}\n"
            f"USE_EXTENDED_PHYSICS=1\n"
            f"SUN_ANGLE={sun_angle}\n"
            f"PASSWORD=\n"
            f"ADMIN_PASSWORD=ridgeadmin\n"
            f"UDP_PORT={udp_port}\n"
            f"TCP_PORT={tcp_port}\n"
            f"HTTP_PORT={http_port}\n"
            f"MAX_BALLAST_KG=0\n"
            f"QUALIFY_MAX_WAIT_PERC=120\n"
            f"PICKUP_MODE_ENABLED=1\n"
            f"LOOP_MODE=1\n"
            f"SLEEP_TIME=1\n"
            f"CLIENT_SEND_INTERVAL_HZ=18\n"
            f"SEND_BUFFER_SIZE=0\n"
            f"RECV_BUFFER_SIZE=0\n"
            f"RACE_OVER_TIME=180\n"
            f"KICK_QUORUM=85\n"
            f"VOTING_QUORUM=80\n"
            f"VOTE_DURATION=20\n"
            f"BLACKLIST_MODE=1\n"
            f"FUEL_RATE={0 if unlimited_fuel else 100}\n"
            f"DAMAGE_MULTIPLIER={100 if damage_enabled else 0}\n"
            f"TYRE_WEAR_RATE=100\n"
            f"ALLOWED_TYRES_OUT={2 if penalties_enabled else -1}\n"
            f"ABS_ALLOWED=1\n"
            f"TC_ALLOWED=1\n"
            f"START_RULE=0\n"
            f"STABILITY_ALLOWED=0\n"
            f"AUTOCLUTCH_ALLOWED=0\n"
            f"TYRE_BLANKETS_ALLOWED=0\n"
            f"FORCE_VIRTUAL_MIRROR=1\n"
            f"REGISTER_TO_LOBBY=0\n"
            f"CAN_JOIN=1\n"
            f"MAX_CLIENTS={max_clients}\n"
            f"NUM_THREADS=2\n"
            f"UDP_PLUGIN_LOCAL_PORT={plugin_local_port_str}\n"
            f"UDP_PLUGIN_ADDRESS={udp_plugin_address}\n"
            f"AUTH_PLUGIN_ADDRESS=\n"
            f"RACE_GAS_PENALTY_DISABLED=0\n"
            f"RACE_EXTRA_LAP=0\n"
            f"REVERSED_GRID_RACE_POSITIONS=0\n"
            f"RESULT_SCREEN_TIME=60\n"
            f"__CM_RACE_PIT_WINDOW_START_OFF=0\n"
            f"__CM_RACE_PIT_WINDOW_END_OFF=0\n"
            f"LOCKED_ENTRY_LIST=0\n"
            f"TIME_OF_DAY_MULT={time_mult}\n"
            f"MAX_CONTACTS_PER_KM=-1\n"
            f"\n"
            f"[FTP]\n"
            f"HOST=\n"
            f"LOGIN=\n"
            f"PASSWORD=\n"
            f"FOLDER=\n"
            f"LINUX=0\n"
            f"__CM_CLEAR_BEFORE_UPLOAD=0\n"
            f"__CM_DATA_ONLY=1\n"
            f"\n"
        )

        # Practice session — use __CM_PRACTICE_OFF to disable
        if effective_practice:
            if force_two_hour_practice:
                eff_practice_time = 120
                infinite_line = "INFINITE=1\n" if is_assettoserver else ""
            else:
                eff_practice_time = practice_time if practice_time > 0 else 90
                infinite_line = "INFINITE=1\n" if (needs_ai_practice and practice_time <= 0) else ""
            cfg += (
                f"[PRACTICE]\n"
                f"NAME=Practice\n"
                f"TIME={eff_practice_time}\n"
                f"IS_OPEN=1\n"
                f"{infinite_line}"
                f"\n"
            )
        else:
            cfg += (
                "[__CM_PRACTICE_OFF]\n"
                "NAME=Practice\n"
                "TIME=90\n"
                "IS_OPEN=1\n"
                "\n"
            )

        # Qualifying — use __CM_QUALIFY_OFF prefix to disable (CM convention)
        if effective_qualy:
            cfg += (
                f"[QUALIFY]\n"
                f"NAME=Qualify\n"
                f"TIME={qualy_time}\n"
                f"IS_OPEN=1\n"
                "\n"
            )
        else:
            cfg += (
                "[__CM_QUALIFY_OFF]\n"
                "NAME=Qualification\n"
                "TIME=10\n"
                "IS_OPEN=1\n"
                "\n"
            )

        # Race session — use __CM_RACE_OFF prefix when disabled
        if effective_race:
            cfg += (
                f"[RACE]\n"
                f"NAME=Race\n"
                f"TIME=0\n"
                f"IS_OPEN=1\n"
                f"WAIT_TIME=60\n"
                f"LAPS={race_laps}\n"
                f"__CM_TIME_OFF=10\n"
                f"\n"
            )
        else:
            cfg += (
                "[__CM_RACE_OFF]\n"
                "NAME=Race\n"
                "TIME=0\n"
                "IS_OPEN=2\n"
                "WAIT_TIME=13\n"
                "LAPS=1\n"
                "__CM_TIME_OFF=10\n"
                "\n"
            )

        dyn_track_header = "[__CM_DYNAMIC_TRACK_OFF]" if use_kunos_csp_plugin else "[DYNAMIC_TRACK]"
        
        # Fallback if sun_angle is None
        if sun_angle is None:
            sun_angle = -16
        if time_mult is None:
            time_mult = 1

        # Map AC SUN_ANGLE (16 * (hour - 13)) to exact seconds past midnight (0..86399)
        fx_time = sun_angle_to_seconds(sun_angle)
        
        # Map weather ID string to integer
        w_id = self._parse_weather_id(weather)

        if is_assettoserver:
            weather_block = (
                f"[WEATHER_0]\n"
                f"GRAPHICS=sol_42_thunderstorm_type={w_id}\n"
                f"__CM_GRAPHICS=sol_42_thunderstorm\n"
                f"__CM_WFX_USE_CUSTOM_TIME=0\n"
                f"__CM_WFX_TYPE={w_id}\n"
                f"__CM_WFX_USE_CUSTOM_WEATHER=1\n"
                f"__CM_WFX_USE_CUSTOM_DATE=0\n"
            )
        else:
            weather_block = (
                f"[WEATHER_0]\n"
                f"GRAPHICS=sol_42_thunderstorm_type={w_id}_time={fx_time}\n"
                f"__CM_GRAPHICS=sol_42_thunderstorm\n"
                f"__CM_WFX_USE_CUSTOM_TIME=1\n"
                f"__CM_WFX_TIME={fx_time}\n"
                f"__CM_WFX_TIME_MULT={time_mult}\n"
                f"__CM_WFX_TYPE={w_id}\n"
                f"__CM_WFX_USE_CUSTOM_WEATHER=1\n"
                f"__CM_WFX_USE_CUSTOM_DATE=0\n"
            )

        eff_ambient = max(5, min(45, int(ambient_temp)))
        eff_road = max(0, eff_ambient - 3)
        eff_grip = max(50, min(100, int(track_grip)))

        cfg += (
            f"{dyn_track_header}\n"
            f"SESSION_START={eff_grip}\n"
            f"RANDOMNESS=2\n"
            f"SESSION_TRANSFER=90\n"
            f"LAP_GAIN=10\n"
            f"\n"
            f"{weather_block}"
            f"BASE_TEMPERATURE_AMBIENT={eff_ambient}\n"
            f"BASE_TEMPERATURE_ROAD={eff_road}\n"
            f"VARIATION_AMBIENT=1\n"
            f"VARIATION_ROAD=1\n"
            f"WIND_BASE_SPEED_MIN=0\n"
            f"WIND_BASE_SPEED_MAX=0\n"
            f"WIND_BASE_DIRECTION=0\n"
            f"WIND_VARIATION_DIRECTION=0\n"
            f"\n"
            f"[DATA]\n"
            f"DESCRIPTION=\n"
            f"EXSERVEREXE=\n"
            f"EXSERVERBAT=\n"
            f"EXSERVERHIDEWIN=0\n"
            f"WEBLINK=\n"
            f"WELCOME_PATH=cfg/welcome.txt\n"
            f"\n"
            f"[__CM_BOOK_OFF]\n"
            f"NAME=Booking\n"
            f"TIME=10\n"
            f"IS_OPEN=1\n"
            f"\n"
            f"[__CM_SERVER]\n"
            f"DISABLE_CHECKSUMS=0\n"
            f"REGISTER_TO_CM_LOBBY=1\n"
            f"\n"
            f"[__CM_PLUGIN]\n"
            f"ACTIVE={1 if use_kunos_csp_plugin else 0}\n"
            f"REAL_CONDITIONS=0\n"
        )
        if use_kunos_csp_plugin:
            import json, base64
                
            # Generate the real conditions JSON and encode it dynamically to ensure time is forced
            rc_dict = {
                "useRealConditions": False,
                "timeOffset": "00:00:00",
                "useFixedStartingTime": True,
                "fixedStartingTime": fx_time,
                "timeMultiplier": float(time_mult),
                "temperatureOffset": 0.0,
                "useFixedAirTemperature": True,
                "fixedAirTemperature": float(eff_ambient),
                "weatherTypeChangePeriod": "00:05:00",
                "weatherTypeChangeToNeighboursOnly": True,
                "weatherRainChance": 0.05,
                "weatherThunderChance": 0.005,
                "startingTrackGrip": float(eff_grip),
                "trackGripIncreasePerLap": 0.05,
                "trackGripTransfer": 80.0,
                "rainTimeMultiplier": 1.0,
                "rainWetnessIncreaseTime": "00:03:00",
                "rainWetnessDecreaseTime": "00:15:00",
                "rainWaterIncreaseTime": "00:30:00",
                "rainWaterDecreaseTime": "02:00:00"
            }
            real_conditions_params = base64.b64encode(json.dumps(rc_dict).encode('utf-8')).decode('ascii')
            cfg += f"REAL_CONDITIONS_PARAMS={real_conditions_params}\n"

        if write_to_disk:
            cfg_path = os.path.join(config_dir, "cfg", "server_cfg.ini")
            welcome_path = os.path.join(config_dir, "cfg", "welcome.txt")
            os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
            
            with open(cfg_path, "w") as f:
                f.write(cfg)
                
            # Write clean welcome message
            with open(welcome_path, "w", encoding="utf-8") as f:
                f.write(f"Welcome to Ridge - {name}!")
                
            logger.info("Wrote server_cfg.ini and welcome.txt: track=%s cars=%s max_clients=%d port=%d",
                          track, car_str, max_clients, udp_port)
        return cfg

    def _render_entry_list(
        self,
        rig_ids: list[str],
        cars: list[str],
        ai_count: int = 0,
        ai_difficulty: int = 80,
        total_slots: int = 10,
        *,
        is_assettoserver: bool = False,
        ai_mode: str = "race",
        traffic_cars: list[str] | None = None,
        ai_cars: list[str] | None = None,
        rig_cars: dict[str, str] | None = None,
    ) -> tuple[str, list[int]]:
        """Render entry_list.ini text and return (ini_text, ai_car_ids)."""
        mode = (ai_mode or "race").lower()
        effective_ai_count = 0 if mode == "off" else max(0, ai_count)
        slot_target = max(len(rig_ids) + effective_ai_count, total_slots)
        entries: list[str] = []
        ai_car_ids: list[int] = []
        rig_selected_cars: list[str] = []
        idx = 0
        default_car = cars[0] if cars else "ks_ferrari_488_gt3"

        # ── Human rig slots (one per rig) ──
        for rig_id in rig_ids:
            rig = self.state.get_rig(rig_id)
            rig_car = default_car
            driver_name = rig_id
            override_car = str((rig_cars or {}).get(rig_id) or "").strip()
            if override_car and override_car != "None" and override_car in cars:
                rig_car = override_car
            elif rig:
                rc = str(rig.get("selected_car", ""))
                if rc and rc != "None" and rc in cars:
                    rig_car = rc
                else:
                    rig_car = default_car
                    logger.info("Rig '%s' has no car selected — auto-assigned '%s'", rig_id, rig_car)
            if rig:
                dn = rig.get("driver_name")
                if dn and str(dn).strip():
                    driver_name = str(dn).strip()

            if rig_car not in rig_selected_cars:
                rig_selected_cars.append(rig_car)

            logger.info("Rig Entry CAR_%d: rig=%s model=%s driver=%s", idx, rig_id, rig_car, driver_name)
            block = (
                f"[CAR_{idx}]\n"
                f"MODEL={rig_car}\n"
                f"SKIN=\n"
                f"DRIVERNAME=\n"
                f"TEAM=\n"
                f"GUID=\n"
                f"BALLAST=0\n"
                f"RESTRICTOR=0\n"
            )
            if is_assettoserver:
                block += "AI=none\n"
            entries.append(block)
            idx += 1

        # ── AI / traffic slots ──
        if mode == "traffic":
            ai_pool = traffic_cars if traffic_cars else (ai_cars if ai_cars else cars)
        else:
            ai_pool = ai_cars if ai_cars else (rig_selected_cars if rig_selected_cars else cars)
        ai_flag = "fixed" if is_assettoserver else "auto"
        driver_prefix = "Traffic Car" if mode == "traffic" else "AI Driver"
        team_name = "Traffic" if mode == "traffic" else "AI"
        for ai_idx in range(effective_ai_count):
            ai_car = ai_pool[ai_idx % len(ai_pool)] if ai_pool else default_car
            logger.debug("AI Entry CAR_%d: model=%s mode=%s difficulty=%d", idx, ai_car, mode, ai_difficulty)
            ai_car_ids.append(idx)
            entries.append(
                f"[CAR_{idx}]\n"
                f"MODEL={ai_car}\n"
                f"SKIN=\n"
                f"DRIVERNAME={driver_prefix} {ai_idx + 1}\n"
                f"TEAM={team_name}\n"
                f"GUID=\n"
                f"BALLAST=0\n"
                f"RESTRICTOR=0\n"
                f"AI={ai_flag}\n"
            )
            idx += 1

        # ── Placeholder hot-join / backup human slots ──
        placeholder_pool = rig_selected_cars if rig_selected_cars else cars
        spare_idx = 0
        while idx < slot_target:
            placeholder_car = placeholder_pool[spare_idx % len(placeholder_pool)] if placeholder_pool else default_car
            block = (
                f"[CAR_{idx}]\n"
                f"MODEL={placeholder_car}\n"
                f"SKIN=\n"
                f"DRIVERNAME=\n"
                f"TEAM=\n"
                f"GUID=\n"
                f"BALLAST=0\n"
                f"RESTRICTOR=0\n"
            )
            if is_assettoserver:
                block += "AI=none\n"
            entries.append(block)
            idx += 1
            spare_idx += 1

        return "\n".join(entries), ai_car_ids

    def _write_entry_list(
        self,
        config_dir: str,
        rig_ids: list[str],
        cars: list[str],
        ai_count: int = 0,
        ai_difficulty: int = 80,
        total_slots: int = 10,
        *,
        is_assettoserver: bool = False,
        ai_mode: str = "race",
        traffic_cars: list[str] | None = None,
        ai_cars: list[str] | None = None,
        rig_cars: dict[str, str] | None = None,
        write_to_disk: bool = True,
    ) -> list[int]:
        """Write entry_list.ini and return slot indices allocated to AI cars."""
        content, ai_car_ids = self._render_entry_list(
            rig_ids,
            cars,
            ai_count,
            ai_difficulty,
            total_slots,
            is_assettoserver=is_assettoserver,
            ai_mode=ai_mode,
            traffic_cars=traffic_cars,
            ai_cars=ai_cars,
            rig_cars=rig_cars,
        )
        if write_to_disk:
            entry_path = os.path.join(config_dir, "cfg", "entry_list.ini")
            os.makedirs(os.path.dirname(entry_path), exist_ok=True)
            with open(entry_path, "w", encoding="utf-8") as f:
                f.write(content)
            logger.info(
                "Wrote entry_list.ini: %d rig slots + %d AI (%s)",
                len(rig_ids), len(ai_car_ids), ai_mode,
            )
        return ai_car_ids
