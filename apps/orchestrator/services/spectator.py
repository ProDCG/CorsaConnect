"""Spectator Sled Service — launches AC on Monitor 2 as a spectator.

Responsibilities:
  - Generates a dedicated spectator_race.ini (does NOT touch race.ini)
  - Generates a low-quality spectator_video.ini to minimise Admin PC GPU load
  - Launches acs.exe and moves the window to Monitor 2 (index 1)
  - Manages a global numpad key listener for camera / driver cycling
  - Exposes launch / kill / status methods called by the server router
"""

from __future__ import annotations

import logging
import os
import subprocess
import threading
import time

from shared.constants import DEFAULT_PP_FILTER, FALLBACK_PP_FILTER
from shared.utils import resolve_pp_filter

logger = logging.getLogger("ridge.spectator")

IS_WINDOWS = os.name == "nt"

# Default car used for the spectator slot (any valid car that exists on disk)
_SPECTATOR_CAR_FALLBACK = "ks_ferrari_488_gt3"

# Default CSP feature flags matching Content Manager's AssettoServer [REMOTE] __FEATURES.
_DEFAULT_CSP_FEATURES: tuple[str, ...] = (
    "WEATHERFX_V1",
    "SPECTATING_AWARE",
    "LOWER_CLIENTS_SENDING_RATE",
    "EMOJI",
)

# Monitor index (0 = primary, 1 = secondary)
SPECTATOR_MONITOR_INDEX = 1

# Numpad → AC keypress mapping
# Keys are sent to the AC window even when it is not the foreground window.
_NUMPAD_MAP: dict[str, str | list[str]] = {
    "num 4":     ["ctrl", "num 1"],  # Previous driver
    "num 6":     ["ctrl", "num 3"],  # Next driver
    "num enter": "f1",               # Cycle camera mode
    "num 8":     "f1",               # Cockpit / onboard cam
    "num 2":     "f2",               # Chase cam
    "num 5":     "f3",               # TV / track cam
    "num 7":     "f6",               # Alternate onboard cam
}


def _generate_spectator_race_ini(
    server_ip: str,
    server_port: int,
    server_http_port: int,
    track: str,
    config_track: str,
    car: str,
    sun_angle: float,
    server_name: str = "",
    use_csp_extended: bool = False,
    csp_features: list[str] | None = None,
) -> str:
    """Write a spectator_race.ini and return its path.

    Uses a *separate* file from race.ini so it never conflicts with a sled session
    on the Admin PC.
    """
    user_profile = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    documents = os.path.join(user_profile, "Documents")
    onedrive_docs = os.path.join(user_profile, "OneDrive", "Documents")
    if not os.path.exists(os.path.join(documents, "Assetto Corsa")) and os.path.exists(onedrive_docs):
        documents = onedrive_docs

    cfg_dir = os.path.join(documents, "Assetto Corsa", "cfg")
    os.makedirs(cfg_dir, exist_ok=True)
    # acs.exe always loads race.ini regardless of the -race= argument filename,
    # so write directly there. Admin PC has no sled agent so there is no conflict.
    ini_path = os.path.join(cfg_dir, "race.ini")

    # Map sun_angle to seconds-from-midnight for the [TIME] section
    time_map = {
        -16: 25200, 8: 28800, 24: 32400, 40: 37800, 56: 43200,
        72: 48600, 88: 54000, 104: 59400, 120: 64800, 136: 70200, 163: 79200
    }
    time_seconds = time_map.get(int(sun_angle), 43200)

    features_line = ""
    if use_csp_extended:
        feats = [str(f).strip() for f in (csp_features or []) if str(f).strip()] or list(_DEFAULT_CSP_FEATURES)
        features_line = f"__FEATURES={','.join(feats)}\n"

    selected_car = (car or "").strip() or _SPECTATOR_CAR_FALLBACK

    content = (
        "[RACE]\n"
        "VERSION=1.1\n"
        f"MODEL={selected_car}\n"
        f"TRACK={track}\n"
        f"CONFIG_TRACK={config_track}\n"
        "CARS=1\n"
        "AI_LEVEL=100\n"
        "FIXED_SETUP=0\n"
        "PENALTIES=0\n"
        "JUMP_START_PENALTY=0\n"
        "AUTO_START=1\n"
        "OPEN_CONTROL_CONFIG=0\n"
        "PIT_MODE=0\n"
        "CONF_MODE=\n"
        "MODEL_CONFIG=\n"
        "SKIN=\n"
        "DRIFT_MODE=0\n"
        "RACE_LAPS=0\n"
        "\n[CAR_0]\n"
        "SETUP=\n"
        "SKIN=\n"
        "MODEL=-\n"
        "MODEL_CONFIG=\n"
        "BALLAST=0\n"
        "RESTRICTOR=0\n"
        "DRIVER_NAME=Spectator\n"
        "NATIONALITY=ITA\n"
        "NATION_CODE=ITA\n"
        "\n[REMOTE]\n"
        "ACTIVE=1\n"
        f"SERVER_IP={server_ip}\n"
        f"SERVER_PORT={server_port}\n"
        f"SERVER_HTTP_PORT={server_http_port}\n"
        f"REQUESTED_CAR={selected_car}\n"
        "NAME=Spectator\n"
        "TEAM=Spectator\n"
        "GUID=\n"
        "PASSWORD=\n"
        f"SERVER_NAME={server_name or 'Ridge-Link'}\n"
        f"__CM_EXTENDED={'1' if use_csp_extended else '0'}\n"
        f"{features_line}"
        "\n[LIGHTING]\n"
        "SPECULAR_MULT=1.0\n"
        "CLOUD_SPEED=0.200\n"
        f"SUN_ANGLE={sun_angle:.2f}\n"
        "TIME_MULT=1.0\n"
        "__TRACK_GEOTAG_LAT=45.6156\n"
        "__TRACK_GEOTAG_LONG=9.2811\n"
        "__TRACK_TIMEZONE_BASE_OFFSET=3600\n"
        "__TRACK_TIMEZONE_OFFSET=3600\n"
        "__TRACK_TIMEZONE_DTS=0\n"
        # NOTE: __CM_WEATHER_CONTROLLER / __CM_WEATHER_TYPE intentionally omitted.
        # Pure activates via CONTROLLER=pure in [WEATHER] + a Pure-compatible
        # FILTER (default CDimagined) in video.ini.
        "\n[WEATHER]\n"
        "NAME=sol_42_thunderstorm\n"
        "GRAPHICS=sol_42_thunderstorm\n"
        "CONTROLLER=pure\n"
        "TYPE=1\n"
        "\n[TIME]\n"
        f"TIME={time_seconds}\n"
        "DAYS=21\n"
        "MONTHS=6\n"
        "YEARS=2026\n"
        "\n[BENCHMARK]\n"
        "ACTIVE=0\n"
        "\n[REPLAY]\n"
        "ACTIVE=0\n"
        "\n[RESTART]\n"
        "ACTIVE=0\n"
        "\n[HEADER]\n"
        "VERSION=2\n"
        "CM_FEATURE_SET=2\n"
        "\n[OPTIONS]\n"
        "USE_MPH=0\n"
    )

    with open(ini_path, "w") as f:
        f.write(content)

    logger.info("Wrote spectator_race.ini: %s  (server=%s:%d)", ini_path, server_ip, server_port)
    return ini_path


def _write_low_quality_video_ini(ac_folder: str) -> str | None:
    """Write a spectator-optimised video.ini to reduce GPU load.

    Only writes if we can locate an existing video.ini to base off of.
    Returns path written or None.
    """
    user_profile = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    documents = os.path.join(user_profile, "Documents")
    onedrive_docs = os.path.join(user_profile, "OneDrive", "Documents")
    if not os.path.exists(os.path.join(documents, "Assetto Corsa")) and os.path.exists(onedrive_docs):
        documents = onedrive_docs

    cfg_dir = os.path.join(documents, "Assetto Corsa", "cfg")
    video_ini = os.path.join(cfg_dir, "video.ini")

    if not os.path.exists(video_ini):
        logger.warning("video.ini not found — skipping low-quality override")
        return None

    try:
        with open(video_ini, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()

        # Write a backup if not already done
        backup = video_ini + ".spectator_backup"
        if not os.path.exists(backup):
            with open(backup, "w", encoding="utf-8") as f:
                f.writelines(lines)
            logger.info("Backed up video.ini -> %s", backup)

        active_filter = resolve_pp_filter(
            ac_folder,
            preferred=DEFAULT_PP_FILTER,
            fallback=FALLBACK_PP_FILTER,
        )
        if (
            active_filter.lower() != DEFAULT_PP_FILTER.lower()
            and not active_filter.lower().startswith(DEFAULT_PP_FILTER.lower())
        ):
            logger.warning(
                "Spectator PP filter '%s' not found in %s — falling back to '%s'",
                DEFAULT_PP_FILTER,
                os.path.join(ac_folder, "system", "cfg", "ppfilters"),
                active_filter,
            )

        # Pure's required [POST_PROCESS] values — all keys are enforced wholesale
        # so the shader initialises correctly regardless of what was in the file.
        _pure_pp: dict[str, str] = {
            "DOF":          "5",
            "ENABLED":      "1",
            "FILTER":       active_filter,
            "FXAA":         "1",
            "GLARE":        "5",
            "HEAT_SHIMMER": "1",
            "QUALITY":      "5",
            "RAYS_OF_GOD":  "1",
        }
        # Keys to reduce in [VIDEO] for spectator performance
        _video_overrides: dict[str, str] = {
            "SHADOW_MAP_SIZE":      "512",
            "SHADOW_MAP_SIZE2":     "512",
            "SHADOW_MAP_SIZE3":     "256",
            "REFLECTION_RESOLUTION": "0",
            "REFLECTION_DISTANCE":  "0",
            "MOTION_BLUR":          "0",
            "DEPTH_OF_FIELD":       "0",
            "ANISOTROPIC":          "4",
            "WIDTH":                "1920",
            "HEIGHT":               "1080",
            "FULLSCREEN":           "0",   # Must be windowed for monitor 2 move
            "BORDERLESS":           "1",
            "DISABLE_LEGACY_HDR":   "1",   # Required for Pure's HDR pipeline
            "FPS_CAP_MS":           "16",  # Cap Monitor 2 spectator around ~60 FPS
        }

        new_lines: list[str] = []
        current_section = ""
        pp_section_seen = False
        video_section_seen = False
        pp_written: set[str] = set()
        video_written: set[str] = set()

        def _ensure_trailing_newline() -> None:
            if new_lines and not new_lines[-1].endswith("\n"):
                new_lines[-1] += "\n"

        for line in lines:
            stripped = line.strip()

            if stripped.startswith("[") and stripped.endswith("]"):
                # Flush any unwritten POST_PROCESS keys before leaving that section
                if current_section == "POST_PROCESS":
                    _ensure_trailing_newline()
                    for k, v in _pure_pp.items():
                        if k not in pp_written:
                            new_lines.append(f"{k}={v}\n")
                # Flush any unwritten VIDEO overrides before leaving that section
                if current_section == "VIDEO":
                    _ensure_trailing_newline()
                    for k, v in _video_overrides.items():
                        if k not in video_written:
                            new_lines.append(f"{k}={v}\n")
                current_section = stripped[1:-1].strip().upper()
                if current_section == "POST_PROCESS":
                    pp_section_seen = True
                elif current_section == "VIDEO":
                    video_section_seen = True
                new_lines.append(line)
                continue

            if "=" in stripped:
                key = stripped.split("=")[0].strip().upper()

                if current_section == "POST_PROCESS":
                    val = _pure_pp.get(key)
                    if val is not None:
                        new_lines.append(f"{key}={val}\n")
                        pp_written.add(key)
                        continue

                if current_section == "VIDEO":
                    val = _video_overrides.get(key)
                    if val is not None:
                        new_lines.append(f"{key}={val}\n")
                        video_written.add(key)
                        continue

            new_lines.append(line)

        # Handle files that end without a trailing section transition
        if current_section == "POST_PROCESS":
            _ensure_trailing_newline()
            for k, v in _pure_pp.items():
                if k not in pp_written:
                    new_lines.append(f"{k}={v}\n")
        if current_section == "VIDEO":
            _ensure_trailing_newline()
            for k, v in _video_overrides.items():
                if k not in video_written:
                    new_lines.append(f"{k}={v}\n")

        if not pp_section_seen:
            _ensure_trailing_newline()
            if new_lines and new_lines[-1].strip():
                new_lines.append("\n")
            new_lines.append("[POST_PROCESS]\n")
            for k, v in _pure_pp.items():
                new_lines.append(f"{k}={v}\n")

        if not video_section_seen:
            _ensure_trailing_newline()
            if new_lines and new_lines[-1].strip():
                new_lines.append("\n")
            new_lines.append("[VIDEO]\n")
            for k, v in _video_overrides.items():
                new_lines.append(f"{k}={v}\n")

        with open(video_ini, "w", encoding="utf-8") as f:
            f.writelines(new_lines)

        logger.info("Wrote low-quality spectator video.ini overrides (FILTER=%s)", active_filter)
        return video_ini

    except Exception as e:
        logger.warning("Could not write low-quality video.ini: %s", e)
        return None


def _restore_video_ini() -> None:
    """Restore the original video.ini from the backup after spectating."""
    user_profile = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    documents = os.path.join(user_profile, "Documents")
    onedrive_docs = os.path.join(user_profile, "OneDrive", "Documents")
    if not os.path.exists(os.path.join(documents, "Assetto Corsa")) and os.path.exists(onedrive_docs):
        documents = onedrive_docs

    video_ini = os.path.join(documents, "Assetto Corsa", "cfg", "video.ini")
    backup = video_ini + ".spectator_backup"

    if os.path.exists(backup):
        try:
            import shutil
            shutil.copy2(backup, video_ini)
            os.remove(backup)
            logger.info("Restored original video.ini from backup")
        except Exception as e:
            logger.warning("Could not restore video.ini: %s", e)


def _move_window_to_monitor(window_title_fragment: str, monitor_index: int = 1) -> None:
    """Move the AC window to the specified monitor using Win32 APIs via ctypes.

    Only works on Windows. Finds the first window whose title contains
    `window_title_fragment` and moves it to the target monitor.
    """
    if not IS_WINDOWS:
        return
    try:
        import ctypes
        import ctypes.wintypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]

        # Collect monitor rectangles
        monitors: list[tuple[int, int, int, int]] = []

        def _monitor_callback(hMonitor: int, hdcMonitor: int, lprcMonitor: ctypes.wintypes.LPRECT, dwData: int) -> bool:
            rc = lprcMonitor.contents
            monitors.append((rc.left, rc.top, rc.right, rc.bottom))
            return True

        MONITOR_ENUM_PROC = ctypes.WINFUNCTYPE(
            ctypes.c_bool,
            ctypes.c_ulong,
            ctypes.c_ulong,
            ctypes.POINTER(ctypes.wintypes.RECT),
            ctypes.c_double,
        )
        cb = MONITOR_ENUM_PROC(_monitor_callback)
        user32.EnumDisplayMonitors(None, None, cb, 0)

        if monitor_index >= len(monitors):
            logger.warning("Monitor %d not found (only %d monitors detected)", monitor_index, len(monitors))
            return

        left, top, right, bottom = monitors[monitor_index]
        width = right - left
        height = bottom - top

        # Find the AC window
        hwnd = user32.FindWindowW(None, None)
        found_hwnd = None
        while hwnd:
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                if window_title_fragment.lower() in buf.value.lower():
                    found_hwnd = hwnd
                    break
            hwnd = user32.GetWindow(hwnd, 2)  # GW_HWNDNEXT

        if not found_hwnd:
            logger.warning("Could not find AC window containing '%s'", window_title_fragment)
            return

        SWP_NOSIZE = 0x0001
        SWP_NOZORDER = 0x0004
        # Move to top-left of target monitor, keep size
        user32.SetWindowPos(found_hwnd, None, left, top, width, height, SWP_NOZORDER)
        logger.info("Moved AC spectator window to monitor %d (%dx%d @ %d,%d)",
                    monitor_index, width, height, left, top)
    except Exception as e:
        logger.warning("Could not move window to monitor %d: %s", monitor_index, e)


def _send_key_to_ac(key: str | list[str]) -> None:
    """Send a keypress to the AC window using pydirectinput."""
    try:
        import pydirectinput  # type: ignore[import]
        if isinstance(key, list):
            # Combo: e.g. ["ctrl", "1"]
            for k in key[:-1]:
                pydirectinput.keyDown(k)
            pydirectinput.press(key[-1])
            for k in reversed(key[:-1]):
                pydirectinput.keyUp(k)
        else:
            pydirectinput.press(key)
    except ImportError:
        logger.error("pydirectinput not installed — numpad input will not work")
    except Exception as e:
        logger.error("Key send failed: %s", e)


def _start_numpad_listener() -> threading.Thread | None:
    """Start the global numpad listener in a daemon thread.

    Uses the `keyboard` library to listen for numpad events globally.
    Returns the thread, or None if `keyboard` is not available.
    """
    try:
        import keyboard  # type: ignore[import]
    except ImportError:
        logger.warning("'keyboard' package not installed — numpad listener unavailable")
        return None

    def _listener() -> None:
        logger.info("Numpad listener active — waiting for numpad events")
        for numpad_key, ac_key in _NUMPAD_MAP.items():
            keyboard.add_hotkey(numpad_key, _send_key_to_ac, args=(ac_key,), suppress=True)
        keyboard.wait()  # Block forever (daemon thread, so exits with process)

    t = threading.Thread(target=_listener, name="numpad-listener", daemon=True)
    t.start()
    logger.info("Numpad listener thread started")
    return t


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

class SpectatorService:
    """Singleton service managing the spectator AC instance on Monitor 2."""

    def __init__(self) -> None:
        self._process: subprocess.Popen[bytes] | None = None
        self._active_group_id: str | None = None
        self._lock = threading.Lock()
        self._numpad_thread: threading.Thread | None = None
        self._director_mode: str = "auto"
        self._camera_mode: str = "mix"
        self._director_stop = threading.Event()
        self._director_thread: threading.Thread | None = None

    @property
    def is_active(self) -> bool:
        with self._lock:
            return self._process is not None and self._process.poll() is None

    @property
    def active_group_id(self) -> str | None:
        with self._lock:
            return self._active_group_id

    def set_director_mode(self, director_mode: str = "auto", camera_mode: str = "mix") -> dict[str, object]:
        mode = (director_mode or "auto").strip().lower()
        cam = (camera_mode or "mix").strip().lower()
        if mode not in ("auto", "leader", "action", "manual"):
            mode = "auto"
        if cam not in ("mix", "tv", "chase", "onboard"):
            cam = "mix"
        with self._lock:
            self._director_mode = mode
            self._camera_mode = cam
        if cam == "tv":
            _send_key_to_ac("f3")
        elif cam == "chase":
            _send_key_to_ac("f2")
        elif cam == "onboard":
            _send_key_to_ac("f6")
        return {"status": "success", "director_mode": mode, "camera_mode": cam}

    def launch(
        self,
        group_id: str,
        server_ip: str,
        server_port: int,
        server_http_port: int,
        track: str,
        config_track: str,
        car: str,
        sun_angle: float,
        ac_path: str,
        monitor_index: int = SPECTATOR_MONITOR_INDEX,
        server_name: str = "",
        use_csp_extended: bool = False,
        csp_features: list[str] | None = None,
        director_mode: str = "auto",
        camera_mode: str = "mix",
    ) -> dict[str, object]:
        """Launch a spectator AC instance for the given group's server."""
        d_mode = (director_mode or "auto").strip().lower()
        c_mode = (camera_mode or "mix").strip().lower()
        if d_mode not in ("auto", "leader", "action", "manual"):
            d_mode = "auto"
        if c_mode not in ("mix", "tv", "chase", "onboard"):
            c_mode = "mix"

        with self._lock:
            self._director_mode = d_mode
            self._camera_mode = c_mode
            self._director_stop.set()
            # Kill any existing spectator
            if self._process and self._process.poll() is None:
                logger.info("Killing existing spectator process before re-launch")
                self._kill_process()

            # Write the low-quality video settings
            _write_low_quality_video_ini(os.path.dirname(ac_path))

            # Generate the dedicated race.ini
            try:
                ini_path = _generate_spectator_race_ini(
                    server_ip, server_port, server_http_port,
                    track, config_track, car, sun_angle,
                    server_name=server_name,
                    use_csp_extended=use_csp_extended,
                    csp_features=csp_features,
                )
            except Exception as e:
                logger.error("Failed to generate spectator_race.ini: %s", e)
                return {"status": "error", "message": f"INI generation failed: {e}"}

            # Ensure steam_appid.txt exists
            ac_dir = os.path.dirname(ac_path)
            steam_appid = os.path.join(ac_dir, "steam_appid.txt")
            if not os.path.exists(steam_appid):
                try:
                    with open(steam_appid, "w") as f:
                        f.write("244210")
                except Exception:
                    pass

            # Launch acs.exe
            if not os.path.exists(ac_path):
                logger.error("acs.exe not found at %s", ac_path)
                return {"status": "error", "message": f"acs.exe not found: {ac_path}"}

            try:
                proc = subprocess.Popen(
                    [ac_path, f"-race={ini_path}"],
                    cwd=ac_dir,
                )
                self._process = proc
                self._active_group_id = group_id
                logger.info("Spectator AC launched (PID %d) joining %s:%d", proc.pid, server_ip, server_port)
            except Exception as e:
                logger.error("Failed to launch spectator AC: %s", e)
                _restore_video_ini()
                return {"status": "error", "message": str(e)}

        # Move window to secondary monitor after a short delay (AC needs time to open)
        self._director_stop.clear()

        def _move_after_delay() -> None:
            time.sleep(8)
            _move_window_to_monitor("Assetto Corsa", monitor_index)
            # Switch to TV cam (F3) automatically for the best spectator view
            time.sleep(2)
            _send_key_to_ac("f3")

        def _fallback_director_loop() -> None:
            # Fallback camera/driver rotation when CSP focusCar script is unavailable
            cam_keys = ["f3", "f2", "f6"]
            cam_idx = 0
            tick = 0
            while not self._director_stop.wait(timeout=15.0):
                if not self.is_active:
                    break
                with self._lock:
                    cur_mode = self._director_mode
                    cur_cam = self._camera_mode
                if cur_mode == "manual":
                    continue
                _send_key_to_ac(["ctrl", "num 3"])
                tick += 1
                if cur_cam == "mix" and tick % 2 == 0:
                    cam_idx = (cam_idx + 1) % len(cam_keys)
                    _send_key_to_ac(cam_keys[cam_idx])

        threading.Thread(target=_move_after_delay, daemon=True).start()
        self._director_thread = threading.Thread(
            target=_fallback_director_loop,
            name="spectator-director",
            daemon=True,
        )
        self._director_thread.start()

        # Start numpad listener (idempotent — only starts once)
        if self._numpad_thread is None or not self._numpad_thread.is_alive():
            self._numpad_thread = _start_numpad_listener()

        return {
            "status": "success",
            "pid": self._process.pid if self._process else None,
            "director_mode": d_mode,
            "camera_mode": c_mode,
        }

    def kill(self) -> dict[str, str]:
        """Terminate the spectator AC instance and restore video.ini."""
        self._director_stop.set()
        with self._lock:
            if not self._process or self._process.poll() is not None:
                self._active_group_id = None
                return {"status": "ok", "message": "No spectator running"}
            self._kill_process()
        _restore_video_ini()
        return {"status": "ok"}

    def _kill_process(self) -> None:
        """Internal — must be called with self._lock held."""
        if self._process:
            try:
                self._process.kill()
            except Exception:
                pass
            self._process = None
        self._active_group_id = None

        # Also force-kill by name on Windows
        if IS_WINDOWS:
            import subprocess as _sp
            for exe in ("acs.exe", "acs_x86.exe"):
                try:
                    _sp.run(["taskkill", "/F", "/T", "/IM", exe], capture_output=True, timeout=5)
                except Exception:
                    pass

        logger.info("Spectator process killed")

    def status(self) -> dict[str, object]:
        return {
            "active": self.is_active,
            "group_id": self.active_group_id,
            "pid": self._process.pid if self._process and self._process.poll() is None else None,
            "director_mode": self._director_mode,
            "camera_mode": self._camera_mode,
        }
