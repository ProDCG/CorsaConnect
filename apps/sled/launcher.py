"""Race INI generation and Assetto Corsa process launcher."""

from __future__ import annotations

import logging
import os
import random
import subprocess

from apps.sled.config import SledConfig
from shared.constants import DEFAULT_PP_FILTER, FALLBACK_PP_FILTER
from shared.utils import resolve_pp_filter

logger = logging.getLogger("ridge.launcher")

IS_WINDOWS = os.name == "nt"

# Default track geotag — used by Content Manager for sun position calculation.
# Using Monza (central European) coords; difference between tracks is negligible.
_DEFAULT_GEOTAG = (45.6156, 9.2811)

# Default CSP feature flags matching Content Manager's AssettoServer [REMOTE] __FEATURES.
_DEFAULT_CSP_FEATURES: tuple[str, ...] = (
    "WEATHERFX_V1",
    "SPECTATING_AWARE",
    "LOWER_CLIENTS_SENDING_RATE",
    "EMOJI",
)


def _normalize_csp_features(raw: object) -> list[str]:
    """Normalize CSP feature flags from a list/tuple or comma-separated string."""
    if isinstance(raw, (list, tuple)):
        items = [str(item).strip() for item in raw]
    elif isinstance(raw, str):
        items = [part.strip() for part in raw.split(",")]
    else:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for token in items:
        if token and token not in seen:
            seen.add(token)
            result.append(token)
    return result


def _ensure_weather_fx_ini(ext_dir: str) -> str:
    """Ensure WeatherFX is enabled in weather_fx.ini without wiping Pure LCS settings."""
    os.makedirs(ext_dir, exist_ok=True)
    weather_fx_path = os.path.join(ext_dir, "weather_fx.ini")
    if not os.path.isfile(weather_fx_path):
        with open(weather_fx_path, "w", encoding="utf-8") as wf:
            wf.write(
                "[BASIC]\n"
                "ENABLED=1\n\n"
                "[CONTROLLER]\n"
                "ACTIVE=1\n"
                "IMPLEMENTATION=pure\n"
            )
        return weather_fx_path

    with open(weather_fx_path, "r", encoding="utf-8", errors="replace") as wf:
        raw_lines = wf.readlines()

    new_lines: list[str] = []
    current_section = ""
    seen_sections: set[str] = set()
    basic_enabled_written = False
    ctrl_active_written = False
    ctrl_impl_seen = False

    def _ensure_newline_before_append() -> None:
        if new_lines and not new_lines[-1].endswith("\n"):
            new_lines[-1] += "\n"

    def _flush_section_defaults(section: str) -> None:
        nonlocal basic_enabled_written, ctrl_active_written, ctrl_impl_seen
        if section == "BASIC" and not basic_enabled_written:
            new_lines.append("ENABLED=1\n")
            basic_enabled_written = True
        elif section == "CONTROLLER":
            if not ctrl_active_written:
                new_lines.append("ACTIVE=1\n")
                ctrl_active_written = True
            if not ctrl_impl_seen:
                new_lines.append("IMPLEMENTATION=pure\n")
                ctrl_impl_seen = True

    for line in raw_lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if current_section:
                trailing_blanks: list[str] = []
                while new_lines and not new_lines[-1].strip():
                    trailing_blanks.append(new_lines.pop())
                _ensure_newline_before_append()
                _flush_section_defaults(current_section)
                new_lines.extend(reversed(trailing_blanks))
            current_section = stripped[1:-1].strip().upper()
            seen_sections.add(current_section)
            new_lines.append(line)
            continue

        if "=" in stripped and not stripped.startswith((";", "#")):
            key = stripped.split("=", 1)[0].strip().upper()
            if current_section == "BASIC" and key == "ENABLED":
                if not basic_enabled_written:
                    new_lines.append("ENABLED=1\n")
                    basic_enabled_written = True
                continue
            if current_section == "CONTROLLER" and key == "ACTIVE":
                if not ctrl_active_written:
                    new_lines.append("ACTIVE=1\n")
                    ctrl_active_written = True
                continue
            if current_section == "CONTROLLER" and key == "IMPLEMENTATION":
                ctrl_impl_seen = True

        new_lines.append(line)

    if current_section:
        _ensure_newline_before_append()
        _flush_section_defaults(current_section)

    if "BASIC" not in seen_sections:
        if new_lines:
            _ensure_newline_before_append()
            if new_lines[-1].strip():
                new_lines.append("\n")
        new_lines.extend(["[BASIC]\n", "ENABLED=1\n"])
    if "CONTROLLER" not in seen_sections:
        if new_lines:
            _ensure_newline_before_append()
            if new_lines[-1].strip():
                new_lines.append("\n")
        new_lines.extend(["[CONTROLLER]\n", "ACTIVE=1\n", "IMPLEMENTATION=pure\n"])

    with open(weather_fx_path, "w", encoding="utf-8") as wf:
        wf.writelines(new_lines)
    return weather_fx_path


def _ensure_rain_fx_ini(ext_dir: str) -> str:
    """Ensure RainFX is enabled in rain_fx.ini without wiping existing user settings."""
    os.makedirs(ext_dir, exist_ok=True)
    rain_fx_path = os.path.join(ext_dir, "rain_fx.ini")
    if not os.path.isfile(rain_fx_path):
        with open(rain_fx_path, "w", encoding="utf-8") as rf:
            rf.write("[BASIC]\nENABLED=1\n")
        return rain_fx_path

    with open(rain_fx_path, "r", encoding="utf-8", errors="replace") as rf:
        raw_lines = rf.readlines()

    new_lines: list[str] = []
    current_section = ""
    seen_basic = False
    basic_enabled_written = False

    def _ensure_newline_before_append() -> None:
        if new_lines and not new_lines[-1].endswith("\n"):
            new_lines[-1] += "\n"

    for line in raw_lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if current_section == "BASIC" and not basic_enabled_written:
                trailing_blanks: list[str] = []
                while new_lines and not new_lines[-1].strip():
                    trailing_blanks.append(new_lines.pop())
                _ensure_newline_before_append()
                new_lines.append("ENABLED=1\n")
                basic_enabled_written = True
                new_lines.extend(reversed(trailing_blanks))
            current_section = stripped[1:-1].strip().upper()
            if current_section == "BASIC":
                seen_basic = True
            new_lines.append(line)
            continue

        if "=" in stripped and not stripped.startswith((";", "#")):
            key = stripped.split("=", 1)[0].strip().upper()
            if current_section == "BASIC" and key == "ENABLED":
                if not basic_enabled_written:
                    new_lines.append("ENABLED=1\n")
                    basic_enabled_written = True
                continue

        new_lines.append(line)

    if current_section == "BASIC" and not basic_enabled_written:
        _ensure_newline_before_append()
        new_lines.append("ENABLED=1\n")

    if not seen_basic:
        if new_lines:
            _ensure_newline_before_append()
            if new_lines[-1].strip():
                new_lines.append("\n")
        new_lines.extend(["[BASIC]\n", "ENABLED=1\n"])

    with open(rain_fx_path, "w", encoding="utf-8") as rf:
        rf.writelines(new_lines)
    return rain_fx_path

# Content Manager weather type IDs — maps AC weather preset to CM's internal type.
# Without the correct type, CM may override sun angle and weather settings.
_CM_WEATHER_TYPES: dict[str, int] = {
    "0_sun":           16,   # LightThunderstorm base -> CM Clear
    "1_nosun":         16,
    "2_clouds":        16,
    "3_clear":         16,
    "4_mid_clouds":    16,
    "5_light_clouds":  17,
    "6_heavy_clouds":  18,
}


def _sun_angle_to_seconds(angle: float) -> int:
    """Convert a sun angle to exact seconds from midnight 00:00 for CSP's [TIME] section.
    """
    time_map = {
        -16: 25200,  # Dawn (07:00)
        8: 28800,    # Sunrise (08:00)
        24: 32400,   # Morning (09:00)
        40: 37800,   # Late Morning (10:30)
        56: 43200,   # Midday (12:00)
        72: 48600,   # Early Afternoon (13:30)
        88: 54000,   # Afternoon (15:00)
        104: 59400,  # Late Afternoon (16:30)
        120: 64800,  # Sunset (18:00)
        136: 70200,  # Dusk (19:30)
        163: 79200   # Night (22:00)
    }
    
    # Use exact map if possible
    if angle in time_map:
        return time_map[angle]
        
    # Linear interpolation (0 = 07:30, 16 degrees = 1 hour)
    seconds = int(27000 + (angle / 16.0) * 3600)
    if seconds < 0:
        seconds += 86400
    return max(0, min(86399, seconds))


def _scale_offline_ai_level(ai_difficulty: int) -> int:
    """Map UI 0..100 AI difficulty steps onto Assetto Corsa's usable 70..100 AI_LEVEL range."""
    clamped = max(0, min(100, int(ai_difficulty)))
    return 70 + round(0.30 * clamped)


def _scale_offline_ai_aggression(ai_difficulty: int) -> int:
    """Map UI 0..100 AI difficulty steps onto offline AI_AGGRESSION (20..95)."""
    clamped = max(0, min(100, int(ai_difficulty)))
    return 20 + round(0.75 * clamped)


def generate_race_ini(config: SledConfig, params: dict[str, object]) -> str | None:
    """Generate a race.ini for direct acs.exe launch.

    Format closely matches Content Manager's output for maximum compatibility.
    Returns the path to the generated INI, or None on failure.
    """
    try:
        # Resolve player car with clear fallback chain
        raw_car = params.get("car")
        car_pool_raw = params.get("car_pool", [])
        car_pool: list[str] = list(car_pool_raw) if isinstance(car_pool_raw, list) else []

        if raw_car and str(raw_car) not in ("", "None", "null"):
            car = str(raw_car)
            logger.info("Player car from command: %s", car)
        elif car_pool:
            car = random.choice(car_pool)
            logger.info("Player car randomly assigned from pool: %s", car)
        else:
            car = config.default_car
            logger.info("Player car fallback to config default: %s", car)

        track = str(params.get("track", "monza"))
        track_layout = params.get("track_layout") or ""
        weather = str(params.get("weather", "3_clear"))

        user_profile = os.environ.get("USERPROFILE") or os.path.expanduser("~")
        documents = os.path.join(user_profile, "Documents")

        # Handle OneDrive redirect
        onedrive_docs = os.path.join(user_profile, "OneDrive", "Documents")
        if not os.path.exists(os.path.join(documents, "Assetto Corsa")) and os.path.exists(onedrive_docs):
            documents = onedrive_docs

        cfg_path = os.path.join(documents, "Assetto Corsa", "cfg", "race.ini")
        os.makedirs(os.path.dirname(cfg_path), exist_ok=True)

        # ── Timing params ──
        _practice_time = int(str(params.get("practice_time", 0) or 0))
        _qualy_time = int(str(params.get("qualy_time", 0) or 0))
        race_laps = int(str(params.get("race_laps", 10) or 10))
        race_time = int(str(params.get("race_time", 0) or 0))

        # ── AI settings ──
        ai_count = int(str(params.get("ai_count", 0) or 0))
        raw_ai_difficulty = params.get("ai_difficulty")
        ai_difficulty = 100 if raw_ai_difficulty in (None, "") else int(str(raw_ai_difficulty))
        if not car_pool:
            car_pool = [car]

        # Validate car_pool: only keep cars that exist locally
        ac_cars_dir = os.path.join(config.local_ac_folder, "content", "cars")
        if os.path.isdir(ac_cars_dir):
            valid_pool = [c for c in car_pool if os.path.isdir(os.path.join(ac_cars_dir, c))]
            if not valid_pool:
                valid_pool = [car]
                logger.warning("No car_pool cars found locally — using player car: %s", car)
            elif len(valid_pool) < len(car_pool):
                removed = set(car_pool) - set(valid_pool)
                logger.warning("Filtered unavailable cars from AI pool: %s", removed)
            car_pool = valid_pool
        else:
            if car not in car_pool:
                car_pool.insert(0, car)

        # When connecting to a dedicated server, the CLIENT only has 1 car
        # (the player). AI opponents are handled by the server's entry_list.ini.
        use_server = bool(params.get("use_server", False))
        if use_server:
            # Client connects as single player — server manages AI
            client_ai_count = 0
            total_cars = 1
            logger.info("Server mode: client will connect with 1 car (AI handled by server)")
        else:
            client_ai_count = ai_count
            total_cars = 1 + ai_count

        server_ip = str(params.get("server_ip", config.orchestrator_ip))

        # ── Lighting / time-of-day ──
        sun_angle = float(str(params.get("sun_angle", -16) or -16))
        time_mult = float(str(params.get("time_mult", 1) or 1))
        ambient_temp = int(str(params.get("ambient_temp", 26) or 26))
        track_grip = int(str(params.get("track_grip", 100) or 100))

        # ── Build INI matching Content Manager format ──
        lines: list[str] = []

        penalties_val = 1 if params.get("penalties_enabled", False) else 0
        offline_ai_level = _scale_offline_ai_level(ai_difficulty)
        offline_ai_aggr = _scale_offline_ai_aggression(ai_difficulty)

        # [RACE] — main section
        lines.append(
            f"[RACE]\n"
            f"VERSION=1.1\n"
            f"MODEL={car}\n"
            f"TRACK={track}\n"
            f"CONFIG_TRACK={track_layout}\n"
            f"CARS={total_cars}\n"
            f"AI_LEVEL={offline_ai_level if client_ai_count > 0 else 100}\n"
            f"FIXED_SETUP=0\n"
            f"PENALTIES={penalties_val}\n"
            f"JUMP_START_PENALTY={penalties_val}\n"
            f"AUTO_START=0\n"
            f"OPEN_CONTROL_CONFIG=0\n"
            f"PIT_MODE=0\n"
            f"CONF_MODE=\n"
            f"MODEL_CONFIG=\n"
            f"SKIN=\n"
            f"DRIFT_MODE=0\n"
            f"RACE_LAPS={race_laps}"
        )

        # [CAR_0] — player car (matches CM format)
        lines.append(
            f"\n[CAR_0]\n"
            f"SETUP=\n"
            f"SKIN=\n"
            f"MODEL=-\n"
            f"MODEL_CONFIG=\n"
            f"BALLAST=0\n"
            f"RESTRICTOR=0\n"
            f"DRIVER_NAME={str(params.get('driver_name', '')).strip() or config.rig_id}\n"
            f"NATIONALITY=ITA\n"
            f"NATION_CODE=ITA"
        )

        # AI opponent entries — only for OFFLINE mode (server handles AI in multiplayer)
        for i in range(client_ai_count):
            ai_car = car_pool[i % len(car_pool)] if car_pool else car
            # Randomize aggression and skill tightly around the scaled offline difficulty
            aggression = max(10, min(100, offline_ai_aggr + random.randint(-10, 10)))
            level = max(70, min(100, offline_ai_level + random.randint(-3, 3)))
            lines.append(
                f"\n[CAR_{i + 1}]\n"
                f"MODEL={ai_car}\n"
                f"SKIN=\n"
                f"SETUP=\n"
                f"MODEL_CONFIG=\n"
                f"BALLAST=0\n"
                f"RESTRICTOR=0\n"
                f"DRIVER_NAME=AI Driver {i + 1}\n"
                f"NATIONALITY=ITA\n"
                f"NATION_CODE=ITA\n"
                f"AI=auto\n"
                f"AI_LEVEL={level}\n"
                f"AI_AGGRESSION={aggression}"
            )

        # [DYNAMIC_TRACK]
        lines.append(
            f"\n[DYNAMIC_TRACK]\n"
            f"SESSION_START={track_grip}\n"
            f"RANDOMNESS=2\n"
            f"LAP_GAIN=132\n"
            f"SESSION_TRANSFER=0"
        )

        # [WIND]
        lines.append(
            "\n[WIND]\n"
            "SPEED_KMH_MIN=0\n"
            "SPEED_KMH_MAX=0\n"
            "DIRECTION_DEG=90"
        )

        # [TEMPERATURE]
        road_temp = max(0, ambient_temp - 3)  # Road is typically a bit cooler
        lines.append(
            f"\n[TEMPERATURE]\n"
            f"AMBIENT={ambient_temp}\n"
            f"ROAD={road_temp}"
        )

        # Sessions — only for offline (non-server) mode
        if not use_server:
            is_freeplay = bool(params.get("freeplay", False))
            if is_freeplay or (race_laps <= 0 and race_time <= 0):
                # Open practice for 2 hours instead of AC's 5-minute default
                race_type = 1
                race_time = 120
                race_laps = 0
            else:
                # Single race session as SESSION_0 — matches CM's Quick Race format
                race_type = 3 if race_laps > 0 else 2
            lines.append(
                f"\n[SESSION_0]\n"
                f"NAME={'Freeplay' if race_type == 1 else 'Quick Race'}\n"
                f"DURATION_MINUTES={race_time}\n"
                f"SPAWN_SET={'PIT' if race_type == 1 else 'START'}\n"
                f"TYPE={race_type}\n"
                f"LAPS={race_laps}\n"
                f"STARTING_POSITION={total_cars}"
            )

        # [GROOVE]
        lines.append(
            "\n[GROOVE]\n"
            "VIRTUAL_LAPS=10\n"
            "MAX_LAPS=30\n"
            "STARTING_LAPS=0"
        )

        # [GHOST_CAR]
        lines.append(
            "\n[GHOST_CAR]\n"
            "RECORDING=0\n"
            "PLAYING=0\n"
            "LOAD=0\n"
            "FILE=\n"
            "ENABLED=0"
        )

        # [LAP_INVALIDATOR]
        lines.append(
            "\n[LAP_INVALIDATOR]\n"
            "ALLOWED_TYRES_OUT=-1"
        )

        # [HEADER]
        lines.append(
            "\n[HEADER]\n"
            "VERSION=2\n"
            "CM_FEATURE_SET=2"
        )

        # [REMOTE]
        server_port = int(str(params.get("server_port", 9600) or 9600))
        server_http_port = int(str(params.get("server_http_port", 8080) or 8080))
        server_name = str(params.get("server_name") or "").strip() or "Ridge-Link"
        use_csp_extended = bool(params.get("use_csp_extended", False))
        remote_block = (
            f"\n[REMOTE]\n"
            f"ACTIVE={'1' if use_server else '0'}\n"
            f"SERVER_IP={server_ip}\n"
            f"SERVER_PORT={server_port}\n"
            f"SERVER_HTTP_PORT={server_http_port}\n"
            f"REQUESTED_CAR={car}\n"
            f"NAME={str(params.get('driver_name', '')).strip() or config.rig_id}\n"
            f"TEAM=Ridge-Link\n"
            f"GUID=\n"
            f"PASSWORD=\n"
            f"SERVER_NAME={server_name}\n"
            f"__CM_EXTENDED={'1' if (use_server and use_csp_extended) else '0'}"
        )
        if use_server and use_csp_extended:
            csp_features = _normalize_csp_features(params.get("csp_features")) or list(_DEFAULT_CSP_FEATURES)
            remote_block += f"\n__FEATURES={','.join(csp_features)}"
        lines.append(remote_block)

        # [LIGHTING] — sun angle, time multiplier, and CM-specific weather fields
        try:
            w_id = int(weather) if weather != "None" else -1
        except (ValueError, TypeError):
            w_id = 15
            
        lines.append(
            f"\n[LIGHTING]\n"
            f"SPECULAR_MULT=1.0\n"
            f"CLOUD_SPEED=0.200\n"
            f"SUN_ANGLE={sun_angle:.2f}\n"
            f"TIME_MULT={time_mult:.1f}\n"
            f"__TRACK_GEOTAG_LAT={_DEFAULT_GEOTAG[0]}\n"
            f"__TRACK_GEOTAG_LONG={_DEFAULT_GEOTAG[1]}\n"
            f"__TRACK_TIMEZONE_BASE_OFFSET=3600\n"
            f"__TRACK_TIMEZONE_OFFSET=3600\n"
            f"__TRACK_TIMEZONE_DTS=0"
        )
        # NOTE: __CM_WEATHER_CONTROLLER and __CM_WEATHER_TYPE are intentionally
        # omitted — the reference Pure race.ini does not include them.  Pure
        # activates via CONTROLLER=pure in [WEATHER] + a Pure-compatible FILTER
        # (default CDimagined) in video.ini.
        
        # Calculate time_seconds for GRAPHICS string
        time_seconds = _sun_angle_to_seconds(sun_angle)

        # [WEATHER] — expanded for CSP Weather FX
        lines.append(
            f"\n[WEATHER]\n"
            f"NAME=sol_42_thunderstorm\n"
            f"GRAPHICS=sol_42_thunderstorm\n"
            f"CONTROLLER=pure\n"
            f"TYPE={w_id if w_id >= 0 else 15}"
        )

        # [TIME] — seconds from midnight for CSP
        lines.append(
            f"\n[TIME]\n"
            f"TIME={time_seconds}\n"
            f"DAYS=21\n"
            f"MONTHS=6\n"
            f"YEARS=2026"
        )

        # Trailing standard sections
        lines.append(
            "\n[BENCHMARK]\n"
            "ACTIVE=0"
        )
        lines.append(
            "\n[REPLAY]\n"
            "ACTIVE=0"
        )
        lines.append(
            "\n[RESTART]\n"
            "ACTIVE=0"
        )
        lines.append(
            "\n[__PREVIEW_GENERATION]\n"
            "ACTIVE=0"
        )
        lines.append(
            "\n[OPTIONS]\n"
            "USE_MPH=0"
        )

        content = "\n".join(lines)

        with open(cfg_path, "w") as f:
            f.write(content)

        # --- Ensure CSP weather_fx.ini and rain_fx.ini sidecars preserve existing settings ---
        ext_dir = os.path.join(os.path.dirname(cfg_path), "extension")
        weather_fx_path = _ensure_weather_fx_ini(ext_dir)
        logger.info("Wrote weather_fx.ini: %s", weather_fx_path)
        rain_fx_path = _ensure_rain_fx_ini(ext_dir)
        logger.info("Wrote rain_fx.ini: %s", rain_fx_path)

        # --- Write CSP Extra Options (Wrong Way) ---
        extra_options_path = os.path.join(ext_dir, "csp_extra_options.ini")
        if params.get("allow_wrong_way", False):
            with open(extra_options_path, "w") as f:
                f.write("[EXTRA_RULES]\nALLOW_WRONG_WAY=1\n")
            logger.info("Wrote csp_extra_options.ini for Wrong Way allowed")
        elif os.path.exists(extra_options_path):
            os.remove(extra_options_path)

        # --- Pre-pin in-game apps (track map, speedometer, etc.) ---
        # apps_visible.ini controls which apps are enabled in the sidebar
        apps_visible_path = os.path.join(documents, "Assetto Corsa", "cfg", "apps_visible.ini")
        try:
            # Read existing if present, merge our defaults
            existing_apps: dict[str, str] = {}
            if os.path.isfile(apps_visible_path):
                with open(apps_visible_path, encoding="utf-8", errors="replace") as f:
                    for line in f:
                        line = line.strip()
                        if "=" in line and not line.startswith("["):
                            key, val = line.split("=", 1)
                            existing_apps[key.strip()] = val.strip()

            # Ensure these core apps are enabled
            default_apps = {
                "Track Map Display": "1",
                "Speedometer": "1",
                "Tyres": "1",
                "Leaderboard": "1",
            }
            for app_name, enabled in default_apps.items():
                if app_name not in existing_apps:
                    existing_apps[app_name] = enabled

            with open(apps_visible_path, "w") as f:
                f.write("[APPS]\n")
                for app_name, enabled in sorted(existing_apps.items()):
                    f.write(f"{app_name}={enabled}\n")
            logger.info("Wrote apps_visible.ini with %d apps", len(existing_apps))
        except Exception as e:
            logger.warning("Could not write apps_visible.ini: %s", e)

        # --- Delete last_race.ini to prevent CSP caching ---
        last_race = os.path.join(os.path.dirname(cfg_path), "last_race.ini")
        if os.path.exists(last_race):
            os.remove(last_race)
            logger.info("Deleted stale last_race.ini")

        # --- DIAGNOSTIC: dump full race.ini content at debug level ---
        logger.debug("=" * 60)
        logger.debug("RACE.INI WRITTEN TO: %s", cfg_path)
        logger.debug("=" * 60)
        try:
            with open(cfg_path) as f:
                written_content = f.read()
            for line in written_content.splitlines():
                logger.debug("  %s", line)
            logger.debug("=" * 60)

            # Verify critical values
            for check_key in ["SUN_ANGLE", "__CM_WEATHER_TYPE", "NAME=", "TRACK="]:
                matches = [line for line in written_content.splitlines() if check_key in line]
                for m in matches:
                    logger.debug("VERIFY %s: %s", check_key, m.strip())

            # Explicitly log the [REMOTE] section for multiplayer debugging
            remote_lines = []
            in_remote = False
            for line in written_content.splitlines():
                if line.strip() == "[REMOTE]":
                    in_remote = True
                elif line.strip().startswith("[") and in_remote:
                    break
                if in_remote:
                    remote_lines.append(line)
            if remote_lines:
                logger.debug("=== [REMOTE] SECTION ===")
                for rl in remote_lines:
                    logger.debug("  %s", rl)
                logger.debug("========================")
        except Exception as ve:
            logger.warning("Verification read failed: %s", ve)

        logger.info("Wrote race.ini: CAR=%s TRACK=%s AI=%d/%d%% SERVER=%s SERVER_IP=%s SERVER_PORT=%s SUN=%.1f TIME_MULT=%.1f",
                     car, track, ai_count, ai_difficulty, use_server, server_ip, server_port, sun_angle, time_mult)
        return cfg_path

    except Exception as e:
        logger.error("Failed to generate race.ini: %s", e)
        return None


# Pure requires this exact [POST_PROCESS] configuration to activate its HDR
# pipeline.  These values are merged section-by-section into the rig's own
# video.ini so the player's [VIDEO] resolution/refresh/fullscreen is preserved.
_PURE_POST_PROCESS_KEYS: dict[str, str] = {
    "DOF":          "5",
    "ENABLED":      "1",
    "FILTER":       DEFAULT_PP_FILTER,
    "FXAA":         "1",
    "GLARE":        "5",
    "HEAT_SHIMMER": "1",
    "QUALITY":      "5",
    "RAYS_OF_GOD":  "1",
}


def _ensure_pure_video_ini(
    ac_dir: str | None = None,
    pp_filter: str = DEFAULT_PP_FILTER,
) -> str | None:
    """Section-aware video.ini merge that forces Pure + PP filter on for rig launches.

    Strategy:
      [POST_PROCESS] — every key is set to the Pure reference values, with
                       FILTER resolved from system/cfg/ppfilters (preferring
                       CDimagined and falling back to pureHDR if missing).
      [VIDEO]        — only DISABLE_LEGACY_HDR=1 is forced; all other keys
                       (WIDTH, HEIGHT, FULLSCREEN, REFRESH …) are left alone
                       so the rig keeps its own display configuration.
      All other sections are written through unchanged.
    """
    preferred_filter = (pp_filter or DEFAULT_PP_FILTER).strip()
    active_filter = resolve_pp_filter(
        ac_dir,
        preferred=preferred_filter,
        fallback=FALLBACK_PP_FILTER,
    )
    if (
        ac_dir
        and active_filter.lower() != preferred_filter.lower()
        and not active_filter.lower().startswith(preferred_filter.lower())
    ):
        logger.warning(
            "PP filter '%s' not found in %s — falling back to '%s'",
            preferred_filter,
            os.path.join(ac_dir, "system", "cfg", "ppfilters"),
            active_filter,
        )

    pp_keys = {**_PURE_POST_PROCESS_KEYS, "FILTER": active_filter}

    user_profile = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    documents = os.path.join(user_profile, "Documents")
    onedrive_docs = os.path.join(user_profile, "OneDrive", "Documents")
    if not os.path.exists(os.path.join(documents, "Assetto Corsa")) and os.path.exists(onedrive_docs):
        documents = onedrive_docs

    video_ini = os.path.join(documents, "Assetto Corsa", "cfg", "video.ini")
    if not os.path.exists(video_ini):
        logger.warning("video.ini not found — skipping Pure + %s PP filter patch", active_filter)
        return None

    try:
        with open(video_ini, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()

        new_lines: list[str] = []
        current_section = ""
        pp_section_seen = False
        video_section_seen = False
        # Track which POST_PROCESS keys we've already written so we can append missing ones
        pp_written: set[str] = set()
        # DISABLE_LEGACY_HDR lives in [VIDEO]
        dlhdr_written = False

        def _ensure_trailing_newline() -> None:
            if new_lines and not new_lines[-1].endswith("\n"):
                new_lines[-1] += "\n"

        for line in lines:
            stripped = line.strip()

            # Detect section header
            if stripped.startswith("[") and stripped.endswith("]"):
                # Before leaving [POST_PROCESS], append any keys not already seen
                if current_section == "POST_PROCESS":
                    _ensure_trailing_newline()
                    for k, v in pp_keys.items():
                        if k not in pp_written:
                            new_lines.append(f"{k}={v}\n")
                # Before leaving [VIDEO], append DISABLE_LEGACY_HDR if not seen
                if current_section == "VIDEO" and not dlhdr_written:
                    _ensure_trailing_newline()
                    new_lines.append("DISABLE_LEGACY_HDR=1\n")
                    dlhdr_written = True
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
                    # Always use Pure's reference value for every POST_PROCESS key
                    val = pp_keys.get(key)
                    if val is not None:
                        new_lines.append(f"{key}={val}\n")
                        pp_written.add(key)
                        continue
                    # Unknown POST_PROCESS key — keep as-is

                if current_section == "VIDEO" and key == "DISABLE_LEGACY_HDR":
                    new_lines.append("DISABLE_LEGACY_HDR=1\n")
                    dlhdr_written = True
                    continue

            new_lines.append(line)

        # Handle files that end without a trailing section change
        if current_section == "POST_PROCESS":
            _ensure_trailing_newline()
            for k, v in pp_keys.items():
                if k not in pp_written:
                    new_lines.append(f"{k}={v}\n")
        if current_section == "VIDEO" and not dlhdr_written:
            _ensure_trailing_newline()
            new_lines.append("DISABLE_LEGACY_HDR=1\n")

        if not pp_section_seen:
            _ensure_trailing_newline()
            if new_lines and new_lines[-1].strip():
                new_lines.append("\n")
            new_lines.append("[POST_PROCESS]\n")
            for k, v in pp_keys.items():
                new_lines.append(f"{k}={v}\n")

        if not video_section_seen:
            _ensure_trailing_newline()
            if new_lines and new_lines[-1].strip():
                new_lines.append("\n")
            new_lines.append("[VIDEO]\n")
            new_lines.append("DISABLE_LEGACY_HDR=1\n")

        with open(video_ini, "w", encoding="utf-8") as f:
            f.writelines(new_lines)

        logger.info(
            "Patched video.ini for Pure + %s PP filter (POST_PROCESS=%s, DISABLE_LEGACY_HDR=1)",
            active_filter,
            pp_keys,
        )
        return active_filter
    except Exception as e:
        logger.warning("Could not patch video.ini for Pure + %s PP filter: %s", active_filter, e)
        return None


def launch_ac(config: SledConfig, params: dict[str, object]) -> subprocess.Popen[bytes] | None:
    """Launch Assetto Corsa directly into a race.

    Uses acs.exe which loads the race from Documents/Assetto Corsa/cfg/race.ini.
    CSP (Custom Shaders Patch) hooks into acs.exe via DLLs if installed,
    enabling night lighting, weather effects, etc.

    Returns the process handle, or None on failure.
    """
    import time

    ac_path = config.ac_path

    if not os.path.exists(ac_path):
        # Try Steam default
        probable = r"C:\Program Files (x86)\Steam\steamapps\common\assettocorsa\acs.exe"
        if os.path.exists(probable):
            ac_path = probable
        else:
            logger.error("acs.exe not found at %s", ac_path)
            return None

    ac_dir = os.path.dirname(ac_path)

    # Ensure Pure + configured PP filter is active in video.ini before launch (solo + MP)
    _ensure_pure_video_ini(ac_dir=ac_dir)

    ini_path = generate_race_ini(config, params)
    if not ini_path:
        return None

    try:
        # Pre-launch verification: re-read race.ini to ensure nothing overwrote it
        logger.debug("--- PRE-LAUNCH CHECK (500ms after write) ---")
        time.sleep(0.5)

        try:
            with open(ini_path) as f:
                pre_launch = f.read()
            sun_lines = [line for line in pre_launch.splitlines() if "SUN_ANGLE" in line]
            weather_lines = [line for line in pre_launch.splitlines() if line.startswith("NAME=")]
            logger.debug("PRE-LAUNCH SUN_ANGLE: %s", sun_lines)
            logger.debug("PRE-LAUNCH WEATHER: %s", weather_lines)
            logger.debug("PRE-LAUNCH file size: %d bytes", len(pre_launch))
        except Exception as e:
            logger.warning("PRE-LAUNCH check failed: %s", e)

        # Ensure steam_appid.txt exists — bypasses Steam's launch interception
        steam_appid_path = os.path.join(ac_dir, "steam_appid.txt")
        if not os.path.exists(steam_appid_path):
            try:
                with open(steam_appid_path, "w") as f:
                    f.write("244210")
                logger.info("Created steam_appid.txt at %s", steam_appid_path)
            except Exception as e:
                logger.warning("Could not create steam_appid.txt: %s", e)

        cmd = [ac_path, f"-race={ini_path}"]
        logger.info("Executing: %s (cwd=%s)", " ".join(cmd), ac_dir)
        logger.info("race.ini location: %s", ini_path)
        return subprocess.Popen(cmd, cwd=ac_dir)  # type: ignore[return-value]
    except Exception as e:
        logger.error("Engine launch failed: %s", e)
        return None


def _resolve_sync_ac_root(source: str) -> str:
    """Resolve the Assetto Corsa root directory from a sync source path."""
    cleaned = source.rstrip("/\\")
    candidates = [cleaned]
    if os.path.basename(cleaned).lower() == "content":
        parent = os.path.dirname(cleaned)
        if parent:
            candidates.append(parent)
    client_dir = os.path.join(cleaned, "Client")
    if os.path.isdir(client_dir):
        candidates.append(client_dir)
    for candidate in candidates:
        if os.path.isfile(os.path.join(candidate, "dwrite.dll")) or os.path.isdir(os.path.join(candidate, "extension")):
            return candidate
    return cleaned


def sync_mods(
    config: SledConfig,
    source_override: str | None = None,
    target_override: str | None = None,
    sync_cars: bool = True,
    sync_tracks: bool = True,
    sync_csp: bool = False,
    sync_weather: bool = False,
) -> bool:
    """Safely sync car/track/CSP/WeatherFX content from the admin share using Robocopy.
    
    Uses /E instead of /MIR to prevent accidental asset destruction if
    a folder is empty or unmounted. Validates source directories before copying.
    """
    if not IS_WINDOWS:
        logger.info("Skipping robocopy on non-Windows system")
        return True

    source = source_override or config.admin_shared_folder
    target = target_override or config.local_ac_folder

    if not source or not os.path.exists(source):
        logger.error("Robocopy source folder does not exist: %s", source)
        return False

    success = True
    ac_root_src = _resolve_sync_ac_root(source)

    if sync_cars:
        nested_cars = os.path.join(source, "content", "cars")
        car_source = nested_cars if os.path.isdir(nested_cars) else os.path.join(source, "cars")
        car_target = os.path.join(target, "content", "cars")
        if not os.path.isdir(car_source):
            logger.warning("CARS source directory does not exist: %s — skipping", car_source)
        elif not os.listdir(car_source):
            logger.warning("CARS source directory is empty: %s — skipping to prevent wiping target", car_source)
        else:
            try:
                logger.info("Syncing CARS from %s to %s", car_source, car_target)
                os.makedirs(car_target, exist_ok=True)
                # /E = copy subdirectories including empty ones (safe alternative to /MIR)
                # /MT:8 = 8 worker threads, /Z = restartable, /R:2 /W:2 = 2 retries waiting 2s
                res = subprocess.run(
                    ["robocopy", car_source, car_target, "/E", "/MT:8", "/Z", "/R:2", "/W:2"],
                    check=False,
                )
                if res.returncode >= 8:
                    logger.error("Robocopy CARS failed with code %d", res.returncode)
                    success = False
            except Exception as e:
                logger.error("Robocopy CARS failed: %s", e)
                success = False

    if sync_tracks:
        nested_tracks = os.path.join(source, "content", "tracks")
        track_source = nested_tracks if os.path.isdir(nested_tracks) else os.path.join(source, "tracks")
        track_target = os.path.join(target, "content", "tracks")
        if not os.path.isdir(track_source):
            logger.warning("TRACKS source directory does not exist: %s — skipping", track_source)
        elif not os.listdir(track_source):
            logger.warning("TRACKS source directory is empty: %s — skipping to prevent wiping target", track_source)
        else:
            try:
                logger.info("Syncing TRACKS from %s to %s", track_source, track_target)
                os.makedirs(track_target, exist_ok=True)
                res = subprocess.run(
                    ["robocopy", track_source, track_target, "/E", "/MT:8", "/Z", "/R:2", "/W:2"],
                    check=False,
                )
                if res.returncode >= 8:
                    logger.error("Robocopy TRACKS failed with code %d", res.returncode)
                    success = False
            except Exception as e:
                logger.error("Robocopy TRACKS failed: %s", e)
                success = False

    if sync_csp:
        dwrite_src = os.path.join(ac_root_src, "dwrite.dll")
        ext_src = os.path.join(ac_root_src, "extension")
        if not os.path.isfile(dwrite_src) or not os.path.isdir(ext_src) or not os.listdir(ext_src):
            logger.error(
                "CSP sync requires sync_source_path to point to the Admin PC's Assetto Corsa root "
                "folder containing dwrite.dll and a non-empty extension\\ folder (checked: %s)",
                ac_root_src,
            )
            success = False
        else:
            try:
                os.makedirs(target, exist_ok=True)
                logger.info("Syncing CSP dwrite.dll from %s to %s", ac_root_src, target)
                res_dll = subprocess.run(
                    ["robocopy", ac_root_src, target, "dwrite.dll", "/Z", "/R:3", "/W:2"],
                    check=False,
                )
                if res_dll.returncode >= 8:
                    logger.error("Robocopy CSP dwrite.dll failed with code %d", res_dll.returncode)
                    success = False

                ext_target = os.path.join(target, "extension")
                os.makedirs(ext_target, exist_ok=True)
                logger.info("Syncing CSP extension folder from %s to %s", ext_src, ext_target)
                res_ext = subprocess.run(
                    ["robocopy", ext_src, ext_target, "/E", "/MT:8", "/Z", "/R:2", "/W:2"],
                    check=False,
                )
                if res_ext.returncode >= 8:
                    logger.error("Robocopy CSP extension failed with code %d", res_ext.returncode)
                    success = False
            except Exception as e:
                logger.error("Robocopy CSP sync failed: %s", e)
                success = False

    if sync_weather:
        weather_dirs: list[tuple[str, ...]] = [
            ("content", "weather"),
            ("system", "cfg", "ppfilters"),
            ("apps", "lua"),
        ]
        if not sync_csp:
            weather_dirs.insert(1, ("extension", "weather"))

        for parts in weather_dirs:
            w_src = os.path.join(ac_root_src, *parts)
            w_dst = os.path.join(target, *parts)
            if not os.path.isdir(w_src) or not os.listdir(w_src):
                logger.warning("Weather/Pure source folder missing or empty: %s — skipping", w_src)
                continue
            try:
                logger.info("Syncing Weather/Pure %s from %s to %s", os.path.join(*parts), w_src, w_dst)
                os.makedirs(w_dst, exist_ok=True)
                res_w = subprocess.run(
                    ["robocopy", w_src, w_dst, "/E", "/MT:8", "/Z", "/R:2", "/W:2"],
                    check=False,
                )
                if res_w.returncode >= 8:
                    logger.error("Robocopy Weather/Pure (%s) failed with code %d", os.path.join(*parts), res_w.returncode)
                    success = False
            except Exception as e:
                logger.error("Robocopy Weather/Pure (%s) failed: %s", os.path.join(*parts), e)
                success = False

    return success
