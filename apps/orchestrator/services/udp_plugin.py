"""Assetto Corsa / AssettoServer UDP Plugin Protocol (ACSP) Bridge.

Listens on the configured UDP_PLUGIN_ADDRESS port for real-time server events
(connections, lap completions, collisions, chat, session changes) and dispatches
live commands to UDP_PLUGIN_LOCAL_PORT (WeatherFX switching, admin commands,
chat broadcasts, kicks).
"""

from __future__ import annotations

from collections import deque
import logging
import math
import re
import socket
import struct
import threading
import time
from typing import TYPE_CHECKING

from shared.constants import CSP_WEATHER_FX_NAMES

if TYPE_CHECKING:
    from apps.orchestrator.state import AppState

logger = logging.getLogger("ridge.udp_plugin")

_BOT_OR_SPECTATOR_RE = re.compile(r"^(?:spectator|traffic|ai|bot)(?:$|[\s_\-\d])", re.IGNORECASE)


def _is_bot_or_spectator_name(name: object) -> bool:
    s = str(name or "").strip()
    return bool(s) and bool(_BOT_OR_SPECTATOR_RE.match(s))

# --- ACSP Incoming Packet IDs (Server -> Plugin) ---
ACSP_NEW_SESSION = 50
ACSP_NEW_CONNECTION = 51
ACSP_CONNECTION_CLOSED = 52
ACSP_CAR_UPDATE = 53
ACSP_CAR_INFO = 54
ACSP_END_SESSION = 55
ACSP_VERSION = 56
ACSP_CHAT = 57
ACSP_CLIENT_LOADED = 58
ACSP_SESSION_INFO = 59
ACSP_ERROR = 60
ACSP_LAP_COMPLETED = 73
ACSP_CLIENT_EVENT = 130

# --- ACSP Client Event Subtypes ---
ACSP_CE_COLLISION_WITH_CAR = 10
ACSP_CE_COLLISION_WITH_ENV = 11

# --- ACSP Outgoing Packet IDs (Plugin -> Server) ---
ACSP_REALTIMEPOS_INTERVAL = 200
ACSP_GET_CAR_INFO = 201
ACSP_SEND_CHAT = 202
ACSP_BROADCAST_CHAT = 203
ACSP_GET_SESSION_INFO = 204
ACSP_SET_SESSION_INFO = 205
ACSP_KICK_USER = 206
ACSP_NEXT_SESSION = 207
ACSP_RESTART_SESSION = 208
ACSP_ADMIN_COMMAND = 209

_SESSION_TYPE_NAMES: dict[int, str] = {
    1: "practice",
    2: "qualify",
    3: "race",
}


# ---------------------------------------------------------------------------
# Binary ACSP codec helpers
# ---------------------------------------------------------------------------

def read_uint8(buf: bytes, offset: int) -> tuple[int, int]:
    if offset + 1 > len(buf):
        raise ValueError("Buffer underflow reading uint8")
    return buf[offset], offset + 1


def read_int16(buf: bytes, offset: int) -> tuple[int, int]:
    if offset + 2 > len(buf):
        raise ValueError("Buffer underflow reading int16")
    return struct.unpack_from("<h", buf, offset)[0], offset + 2


def read_uint16(buf: bytes, offset: int) -> tuple[int, int]:
    if offset + 2 > len(buf):
        raise ValueError("Buffer underflow reading uint16")
    return struct.unpack_from("<H", buf, offset)[0], offset + 2


def read_uint32(buf: bytes, offset: int) -> tuple[int, int]:
    if offset + 4 > len(buf):
        raise ValueError("Buffer underflow reading uint32")
    return struct.unpack_from("<I", buf, offset)[0], offset + 4


def read_int32(buf: bytes, offset: int) -> tuple[int, int]:
    if offset + 4 > len(buf):
        raise ValueError("Buffer underflow reading int32")
    return struct.unpack_from("<i", buf, offset)[0], offset + 4


def read_float(buf: bytes, offset: int) -> tuple[float, int]:
    if offset + 4 > len(buf):
        raise ValueError("Buffer underflow reading float")
    return struct.unpack_from("<f", buf, offset)[0], offset + 4


def read_string(buf: bytes, offset: int) -> tuple[str, int]:
    """Read 1-byte length-prefixed UTF-8/ASCII string."""
    length, pos = read_uint8(buf, offset)
    end = pos + length
    if end > len(buf):
        raise ValueError("Buffer underflow reading ASCII string")
    return buf[pos:end].decode("utf-8", errors="replace").rstrip("\x00"), end


def read_utf32_string(buf: bytes, offset: int) -> tuple[str, int]:
    """Read 1-byte char-count-prefixed UTF-32LE wide string (Kunos ACSP format)."""
    char_count, pos = read_uint8(buf, offset)
    byte_len = char_count * 4
    end = pos + byte_len
    if end > len(buf):
        raise ValueError("Buffer underflow reading UTF-32 string")
    return buf[pos:end].decode("utf-32-le", errors="replace").rstrip("\x00"), end


def read_utf16_string(buf: bytes, offset: int) -> tuple[str, int]:
    """Read 1-byte char-count-prefixed UTF-16LE string."""
    char_count, pos = read_uint8(buf, offset)
    byte_len = char_count * 2
    end = pos + byte_len
    if end > len(buf):
        raise ValueError("Buffer underflow reading UTF-16 string")
    return buf[pos:end].decode("utf-16-le", errors="replace").rstrip("\x00"), end


def encode_utf32_string(text: str) -> bytes:
    """Encode string with 1-byte char-count prefix + UTF-32LE payload."""
    truncated = text[:255]
    raw = truncated.encode("utf-32-le")
    char_count = min(255, len(raw) // 4)
    return bytes([char_count]) + raw[: char_count * 4]


def encode_admin_command(command: str) -> bytes:
    cmd = command.strip()
    if cmd and not cmd.startswith("/"):
        cmd = f"/{cmd}"
    return bytes([ACSP_ADMIN_COMMAND]) + encode_utf32_string(cmd)


def encode_broadcast_chat(message: str) -> bytes:
    return bytes([ACSP_BROADCAST_CHAT]) + encode_utf32_string(message)


def encode_send_chat(car_id: int, message: str) -> bytes:
    return bytes([ACSP_SEND_CHAT, car_id & 0xFF]) + encode_utf32_string(message)


def encode_kick_user(car_id: int) -> bytes:
    return bytes([ACSP_KICK_USER, car_id & 0xFF])


def encode_next_session() -> bytes:
    return bytes([ACSP_NEXT_SESSION])


def encode_restart_session() -> bytes:
    return bytes([ACSP_RESTART_SESSION])


def encode_get_session_info(session_index: int = -1) -> bytes:
    return struct.pack("<Bh", ACSP_GET_SESSION_INFO, session_index)


def encode_realtimepos_interval(interval_ms: int) -> bytes:
    return struct.pack("<BH", ACSP_REALTIMEPOS_INTERVAL, max(0, int(interval_ms)))


# ---------------------------------------------------------------------------
# Bridge Service
# ---------------------------------------------------------------------------

class ACServerUDPBridge:
    """Bidirectional UDP plugin bridge for a single running AC / AssettoServer instance."""

    def __init__(
        self,
        group_id: str,
        group_name: str,
        track: str,
        track_layout: str | None,
        weather: str,
        server_plugin_port: int,
        listen_port: int,
        state: AppState | None = None,
        ai_car_ids: set[int] | None = None,
        async_notifications: bool = True,
        overtake_enabled: bool = False,
        session_id: str | None = None,
        mode: str = "racing",
    ) -> None:
        self.group_id = group_id
        self.group_name = group_name
        self.track = track
        self.track_layout = track_layout
        self.weather = weather
        self.server_plugin_port = server_plugin_port
        self.listen_port = listen_port
        self.state = state
        self.ai_car_ids: set[int] = set(ai_car_ids) if ai_car_ids else set()
        self._async_notifications = async_notifications
        self.overtake_enabled = bool(overtake_enabled)
        self.session_id = session_id or ""
        self.mode = str(mode or "racing").strip().lower()

        self._lock = threading.Lock()
        self._running = False
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None

        self.protocol_version: int | None = None
        self.session_info: dict[str, object] = {}
        self.connected_cars: dict[int, dict[str, object]] = {}
        self.car_positions: dict[int, dict[str, object]] = {}
        self._overtake_state: dict[int, dict[str, object]] = {}
        self.recent_laps: deque[dict[str, object]] = deque(maxlen=50)
        self.recent_events: deque[dict[str, object]] = deque(maxlen=100)
        self.recent_chat: deque[dict[str, object]] = deque(maxlen=50)
        self.packets_received: int = 0
        self.packets_sent: int = 0
        self.last_packet_at: float | None = None
        self._lap_counters: dict[int, int] = {}

    def start(self) -> bool:
        """Bind UDP socket and start listener thread."""
        if self._running:
            return True
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", self.listen_port))
            sock.settimeout(0.5)
            self._sock = sock
            self._running = True
            self._thread = threading.Thread(
                target=self._listen_loop,
                name=f"udp-plugin-{self.group_id}",
                daemon=True,
            )
            self._thread.start()
            # Request 5 Hz live car position updates (ACSP_CAR_UPDATE)
            self._send_packet(encode_realtimepos_interval(200))
            logger.info(
                "UDP plugin bridge started for '%s' (listen=127.0.0.1:%d, server_port=%d)",
                self.group_name,
                self.listen_port,
                self.server_plugin_port,
            )
            return True
        except OSError as e:
            logger.warning(
                "Could not bind UDP plugin bridge on port %d for '%s': %s",
                self.listen_port,
                self.group_name,
                e,
            )
            self._running = False
            if self._sock:
                try:
                    self._sock.close()
                except OSError:
                    pass
                self._sock = None
            return False

    def stop(self) -> None:
        """Stop listener thread and close socket."""
        self._running = False
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None
        logger.info("UDP plugin bridge stopped for '%s'", self.group_name)

    def _listen_loop(self) -> None:
        last_retry_at = 0.0
        while self._running and self._sock:
            try:
                data, _ = self._sock.recvfrom(4096)
                if data:
                    self.handle_packet(data)
            except socket.timeout:
                now = time.time()
                if now - last_retry_at >= 5.0:
                    with self._lock:
                        has_cars = bool(self.connected_cars)
                        newest_pos = max(
                            (float(p.get("updated_at") or 0) for p in self.car_positions.values()),
                            default=0.0,
                        )
                    if has_cars and (now - newest_pos) >= 5.0:
                        self.request_realtime_pos(200)
                        last_retry_at = now
                continue
            except OSError:
                if self._running:
                    logger.debug("UDP plugin socket closed for '%s'", self.group_name)
                break
            except Exception as e:
                logger.warning("UDP plugin parse error for '%s': %s", self.group_name, e)

    def _send_packet(self, payload: bytes) -> bool:
        if not self._sock:
            try:
                temp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                temp_sock.sendto(payload, ("127.0.0.1", self.server_plugin_port))
                temp_sock.close()
                with self._lock:
                    self.packets_sent += 1
                return True
            except OSError as e:
                logger.warning("UDP plugin send failed for '%s': %s", self.group_name, e)
                return False
        try:
            self._sock.sendto(payload, ("127.0.0.1", self.server_plugin_port))
            with self._lock:
                self.packets_sent += 1
            return True
        except OSError as e:
            logger.warning("UDP plugin send failed for '%s': %s", self.group_name, e)
            return False

    # ------------------------------------------------------------------
    # Outgoing commands
    # ------------------------------------------------------------------

    def send_admin_command(self, command: str) -> bool:
        if not command.strip():
            return False
        ok = self._send_packet(encode_admin_command(command))
        if ok:
            logger.info("UDP plugin admin command -> '%s': %s", self.group_name, command.strip())
        return ok

    def set_weather(self, weather_id: str, transition_sec: int = 0) -> bool:
        """Switch weather live using AssettoServer /setcspweather (or /setweather)."""
        w_str = str(weather_id).strip()
        if not w_str or w_str == "None":
            w_str = "15"
        csp_name = CSP_WEATHER_FX_NAMES.get(w_str)
        duration = max(0, int(transition_sec))

        if csp_name:
            cmd = f"/setcspweather {csp_name} {duration}"
        elif w_str.isalpha():
            cmd = f"/setcspweather {w_str} {duration}"
        else:
            cmd = f"/setweather {w_str}"

        ok = self.send_admin_command(cmd)
        if ok:
            self.weather = w_str
        return ok

    def broadcast_chat(self, message: str) -> bool:
        if not message.strip():
            return False
        return self._send_packet(encode_broadcast_chat(message.strip()))

    def send_chat(self, car_id: int, message: str) -> bool:
        if not message.strip():
            return False
        return self._send_packet(encode_send_chat(car_id, message.strip()))

    def kick_car(self, car_id: int) -> bool:
        return self._send_packet(encode_kick_user(car_id))

    def next_session(self) -> bool:
        return self._send_packet(encode_next_session())

    def restart_session(self) -> bool:
        return self._send_packet(encode_restart_session())

    def request_realtime_pos(self, interval_ms: int = 200) -> bool:
        """Ask the server to stream ACSP_CAR_UPDATE packets at interval_ms."""
        return self._send_packet(encode_realtimepos_interval(interval_ms))

    # ------------------------------------------------------------------
    # Incoming packet parser
    # ------------------------------------------------------------------

    def handle_packet(self, data: bytes) -> dict[str, object] | None:
        """Decode an incoming ACSP datagram and update bridge state."""
        if not data:
            return None
        packet_id, offset = read_uint8(data, 0)
        now = time.time()

        with self._lock:
            self.packets_received += 1
            self.last_packet_at = now

        if packet_id == ACSP_VERSION:
            ver, _ = read_uint8(data, offset)
            with self._lock:
                self.protocol_version = ver
            self._send_packet(encode_realtimepos_interval(200))
            return {"type": "ACSP_VERSION", "version": ver}

        if packet_id in (ACSP_NEW_SESSION, ACSP_SESSION_INFO):
            ver, offset = read_uint8(data, offset)
            session_index, offset = read_uint8(data, offset)
            current_session_index, offset = read_uint8(data, offset)
            session_count, offset = read_uint8(data, offset)
            server_name, offset = read_utf32_string(data, offset)
            track, offset = read_string(data, offset)
            track_config, offset = read_string(data, offset)
            name, offset = read_string(data, offset)
            session_type, offset = read_uint8(data, offset)
            duration_min, offset = read_uint16(data, offset)
            laps, offset = read_uint16(data, offset)
            wait_time, offset = read_uint16(data, offset)
            ambient_temp, offset = read_uint8(data, offset)
            road_temp, offset = read_uint8(data, offset)
            weather_graphics, offset = read_string(data, offset)
            elapsed_ms, _ = read_int32(data, offset)

            info: dict[str, object] = {
                "type": "ACSP_NEW_SESSION" if packet_id == ACSP_NEW_SESSION else "ACSP_SESSION_INFO",
                "protocol_version": ver,
                "session_index": session_index,
                "current_session_index": current_session_index,
                "session_count": session_count,
                "server_name": server_name,
                "track": track,
                "track_config": track_config,
                "session_name": name,
                "session_type": _SESSION_TYPE_NAMES.get(session_type, str(session_type)),
                "duration_min": duration_min,
                "laps": laps,
                "wait_time": wait_time,
                "ambient_temp": ambient_temp,
                "road_temp": road_temp,
                "weather_graphics": weather_graphics,
                "elapsed_ms": elapsed_ms,
                "updated_at": now,
            }
            with self._lock:
                self.session_info = info
                if packet_id == ACSP_NEW_SESSION:
                    self._lap_counters.clear()
                    self._overtake_state.clear()
            if packet_id == ACSP_NEW_SESSION:
                self._send_packet(encode_realtimepos_interval(200))
            return info

        if packet_id == ACSP_CAR_UPDATE:
            car_id, offset = read_uint8(data, offset)
            pos_x, offset = read_float(data, offset)
            pos_y, offset = read_float(data, offset)
            pos_z, offset = read_float(data, offset)
            vel_x, offset = read_float(data, offset)
            vel_y, offset = read_float(data, offset)
            vel_z, offset = read_float(data, offset)
            gear_raw, offset = read_uint8(data, offset)
            rpm, offset = read_uint16(data, offset)
            norm_spline, _ = read_float(data, offset)
            speed_kph = math.sqrt(vel_x * vel_x + vel_y * vel_y + vel_z * vel_z) * 3.6
            pos_entry: dict[str, object] = {
                "car_id": car_id,
                "world_pos": [round(pos_x, 2), round(pos_y, 2), round(pos_z, 2)],
                "vel": [round(vel_x, 2), round(vel_y, 2), round(vel_z, 2)],
                "speed_kph": round(speed_kph, 1),
                "gear": gear_raw - 1,
                "rpm": rpm,
                "normalized_pos": round(max(0.0, min(1.0, norm_spline)), 4),
                "updated_at": now,
            }
            with self._lock:
                self.car_positions[car_id] = pos_entry
            if self.overtake_enabled:
                self._update_server_overtake(car_id, pos_entry, now)
            return {"type": "ACSP_CAR_UPDATE", **pos_entry}

        if packet_id == ACSP_NEW_CONNECTION:
            driver_name, offset = read_utf32_string(data, offset)
            driver_guid, offset = read_utf32_string(data, offset)
            car_id, offset = read_uint8(data, offset)
            car_model, offset = read_string(data, offset)
            car_skin, _ = read_string(data, offset)

            conn: dict[str, object] = {
                "car_id": car_id,
                "driver_name": driver_name,
                "driver_guid": driver_guid,
                "car_model": car_model,
                "car_skin": car_skin,
                "connected_at": now,
            }
            with self._lock:
                self.connected_cars[car_id] = conn
                self.recent_events.append({"event": "connect", **conn, "timestamp": now})
            self.request_realtime_pos(200)
            return {"type": "ACSP_NEW_CONNECTION", **conn}

        if packet_id == ACSP_CONNECTION_CLOSED:
            driver_name, offset = read_utf32_string(data, offset)
            driver_guid, offset = read_utf32_string(data, offset)
            car_id, offset = read_uint8(data, offset)
            car_model, offset = read_string(data, offset)
            car_skin, _ = read_string(data, offset)
            with self._lock:
                self.connected_cars.pop(car_id, None)
                self.car_positions.pop(car_id, None)
                self._overtake_state.pop(car_id, None)
                self.recent_events.append({
                    "event": "disconnect",
                    "car_id": car_id,
                    "driver_name": driver_name,
                    "car_model": car_model,
                    "timestamp": now,
                })
            return {"type": "ACSP_CONNECTION_CLOSED", "car_id": car_id, "driver_name": driver_name}

        if packet_id == ACSP_CHAT:
            car_id, offset = read_uint8(data, offset)
            message, _ = read_utf32_string(data, offset)
            with self._lock:
                car = self.connected_cars.get(car_id, {})
                chat_ev = {
                    "car_id": car_id,
                    "driver_name": car.get("driver_name", f"Car {car_id}"),
                    "message": message,
                    "timestamp": now,
                }
                self.recent_chat.append(chat_ev)
            return {"type": "ACSP_CHAT", **chat_ev}

        if packet_id == ACSP_CLIENT_LOADED:
            car_id, _ = read_uint8(data, offset)
            with self._lock:
                if car_id in self.connected_cars:
                    self.connected_cars[car_id]["loaded"] = True
            self.request_realtime_pos(200)
            return {"type": "ACSP_CLIENT_LOADED", "car_id": car_id}

        if packet_id == ACSP_LAP_COMPLETED:
            car_id, offset = read_uint8(data, offset)
            lap_time_ms, offset = read_uint32(data, offset)
            cuts, offset = read_uint8(data, offset)
            cars_count, offset = read_uint8(data, offset)

            leaderboard_rows: list[dict[str, int]] = []
            for _ in range(cars_count):
                if offset + 7 > len(data):
                    break
                rcar_id, offset = read_uint8(data, offset)
                rtime, offset = read_uint32(data, offset)
                rlaps, offset = read_uint16(data, offset)
                completed_flag = 0
                if offset + 1 <= len(data):
                    completed_flag, offset = read_uint8(data, offset)
                leaderboard_rows.append({
                    "car_id": rcar_id,
                    "time_ms": rtime,
                    "laps": rlaps,
                    "has_completed": completed_flag,
                })

            with self._lock:
                car_info = dict(self.connected_cars.get(car_id, {}))
                lap_num = self._lap_counters.get(car_id, 0) + 1
                self._lap_counters[car_id] = lap_num
                lap_ev: dict[str, object] = {
                    "car_id": car_id,
                    "driver_name": car_info.get("driver_name", f"Car {car_id}"),
                    "car_model": car_info.get("car_model", ""),
                    "lap": lap_num,
                    "lap_time_ms": lap_time_ms,
                    "cuts": cuts,
                    "is_valid": cuts == 0,
                    "timestamp": now,
                }
                self.recent_laps.append(lap_ev)

            self._maybe_record_lap(car_id, car_info, lap_num, lap_time_ms, cuts == 0, now)
            return {"type": "ACSP_LAP_COMPLETED", **lap_ev, "leaderboard": leaderboard_rows}

        if packet_id == ACSP_CLIENT_EVENT:
            ev_type, offset = read_uint8(data, offset)
            car_id, offset = read_uint8(data, offset)
            other_car_id: int | None = None
            if ev_type == ACSP_CE_COLLISION_WITH_CAR:
                other_car_id, offset = read_uint8(data, offset)
            impact_speed, _ = read_float(data, offset)

            with self._lock:
                driver_name = self.connected_cars.get(car_id, {}).get("driver_name", f"Car {car_id}")
                event_entry: dict[str, object] = {
                    "event": "collision_car" if ev_type == ACSP_CE_COLLISION_WITH_CAR else "collision_env",
                    "car_id": car_id,
                    "driver_name": driver_name,
                    "other_car_id": other_car_id,
                    "impact_speed": round(impact_speed, 2),
                    "timestamp": now,
                }
                self.recent_events.append(event_entry)
            if self.overtake_enabled and impact_speed > 20.0:
                self._reset_server_overtake(car_id, now)
            return {"type": "ACSP_CLIENT_EVENT", **event_entry}

        if packet_id == ACSP_END_SESSION:
            report_path, _ = read_utf32_string(data, offset)
            with self._lock:
                self.recent_events.append({
                    "event": "end_session",
                    "report_path": report_path,
                    "timestamp": now,
                })
            return {"type": "ACSP_END_SESSION", "report_path": report_path}

        if packet_id == ACSP_ERROR:
            err_msg, _ = read_utf32_string(data, offset)
            logger.warning("Server UDP error [%s]: %s", self.group_name, err_msg)
            return {"type": "ACSP_ERROR", "message": err_msg}

        return {"type": f"ACSP_{packet_id}"}

    def _dispatch_side_effect(self, fn: object, *args: object) -> None:
        """Run a side-effect callback in a background daemon thread (or inline when sync)."""
        if not callable(fn):
            return

        def _runner() -> None:
            try:
                fn(*args)
            except Exception as exc:
                logger.warning("UDP bridge side-effect failed: %s", exc)

        if not self._async_notifications:
            _runner()
            return

        threading.Thread(
            target=_runner,
            name=f"udp-notify-{self.group_id}",
            daemon=True,
        ).start()

    def _maybe_record_lap(
        self,
        car_id: int,
        car_info: dict[str, object],
        lap_num: int,
        lap_time_ms: int,
        is_valid: bool,
        timestamp: float,
    ) -> None:
        """Record a server-authoritative lap if not already recorded by rig telemetry."""
        if not self.state or lap_time_ms <= 0:
            return
        if self.mode == "nohesi" or self.overtake_enabled:
            return
        if car_id in self.ai_car_ids:
            return
        driver_name = str(car_info.get("driver_name") or "").strip()
        if _is_bot_or_spectator_name(driver_name):
            return

        # Match the car to a registered rig in this group
        matched_rig: dict[str, object] | None = None
        for rig in self.state.get_group_rigs(self.group_id):
            r_id = str(rig.get("rig_id", ""))
            r_driver = str(rig.get("driver_name") or "").strip()
            if driver_name and (driver_name == r_driver or driver_name == r_id):
                matched_rig = rig
                break

        if not matched_rig:
            return

        rig_id = str(matched_rig.get("rig_id", ""))
        resolved_driver = str(matched_rig.get("driver_name") or driver_name or rig_id)
        from apps.orchestrator.services.leaderboard_db import is_unregistered_rig_driver

        if is_unregistered_rig_driver(resolved_driver, rig_id):
            logger.debug(
                "UDP bridge skipping lap %d for unregistered rig %s (%s)",
                lap_num,
                rig_id,
                resolved_driver,
            )
            return
        session_id = (
            str(matched_rig.get("current_session_id") or "").strip()
            or self.session_id.strip()
        )
        if not session_id:
            latest_sid = self.state.get_latest_session_id()
            latest_sess = (
                self.state.get_session(latest_sid)
                if (latest_sid and hasattr(self.state, "get_session"))
                else None
            )
            if latest_sid and not (
                isinstance(latest_sess, dict) and latest_sess.get("status") == "finished"
            ):
                session_id = str(latest_sid)
            else:
                session_id = self.group_id
        session_obj = (
            self.state.get_session(session_id)
            if hasattr(self.state, "get_session")
            else None
        )
        if isinstance(session_obj, dict):
            if (
                session_obj.get("status") != "racing"
                or str(session_obj.get("mode") or "").strip().lower() == "nohesi"
            ):
                return

        from shared.models import LeaderboardEntry

        entry = LeaderboardEntry(
            rig_id=rig_id,
            driver_name=resolved_driver or None,
            driver_email=str(matched_rig.get("driver_email") or "") or None,
            driver_uuid=str(matched_rig.get("driver_uuid") or "") or None,
            car=str(car_info.get("car_model") or matched_rig.get("selected_car") or ""),
            track=self.track,
            track_layout=self.track_layout,
            weather=self.weather,
            group_name=self.group_name,
            session_type=str(self.session_info.get("session_type") or "race"),
            lap=lap_num,
            lap_time_ms=lap_time_ms,
            session_id=session_id,
            timestamp=timestamp,
            is_valid=is_valid,
        )
        res = self.state.record_lap_atomic(entry)
        if isinstance(res, tuple) and len(res) == 2:
            recorded, prev_best_ms = bool(res[0]), res[1]
        else:
            recorded, prev_best_ms = False, None

        if not recorded:
            return

        logger.info(
            "UDP bridge recorded lap for %s (%s): lap %d, %d ms (valid=%s)",
            rig_id,
            resolved_driver,
            lap_num,
            lap_time_ms,
            is_valid,
        )

        from apps.orchestrator.services.discord import (
            format_lap_time,
            notify_track_record,
            send_debug_notification,
        )

        settings = getattr(self.state, "settings", None)
        driver_display = resolved_driver or rig_id
        uuid_display = str(matched_rig.get("driver_uuid") or "N/A")

        if not is_valid:
            self._dispatch_side_effect(
                send_debug_notification,
                settings,
                "invalid_lap",
                f"⚠️ Invalid Lap Completed ({rig_id})",
                f"Lap #{lap_num} on **{rig_id}** was marked invalid (cut/out-lap).",
                {
                    "Lap": lap_num,
                    "Lap Time": format_lap_time(lap_time_ms),
                    "Car": entry.car or "N/A",
                    "Track": self.track or "N/A",
                    "Valid": "False",
                },
                {
                    "Rig": rig_id,
                    "Driver": driver_display,
                    "UUID": uuid_display,
                },
                {
                    "Session ID": session_id,
                    "Group": self.group_name,
                },
            )
            return

        self._dispatch_side_effect(
            send_debug_notification,
            settings,
            "lap_complete",
            f"⏱️ Lap #{lap_num} Completed — {rig_id}",
            f"**{driver_display}** completed lap #{lap_num} in **{format_lap_time(lap_time_ms)}**.",
            {
                "Lap Time": format_lap_time(lap_time_ms),
                "Lap #": lap_num,
                "Car": entry.car or "N/A",
                "Track": self.track or "N/A",
                "Valid": "True",
            },
            {
                "Rig": rig_id,
                "Driver": driver_display,
                "UUID": uuid_display,
            },
            {
                "Session ID": session_id,
                "Group": self.group_name,
            },
        )

        if settings and getattr(settings, "ridge_auto_sync", True) and getattr(settings, "ridge_api_key", None):
            ridge_svc = getattr(self.state, "ridge_service", None)
            if ridge_svc:
                self._dispatch_side_effect(ridge_svc.sync_session_laps, session_id, False)

        webhook_url = getattr(settings, "discord_webhook_url", None) if settings else None
        notify_records = getattr(settings, "discord_notify_records", True) if settings else True
        if webhook_url and notify_records and self.track:
            if prev_best_ms is None or lap_time_ms < prev_best_ms:
                self._dispatch_side_effect(
                    notify_track_record,
                    str(webhook_url),
                    entry.driver_name or "",
                    self.track,
                    entry.car or "",
                    lap_time_ms,
                    rig_id,
                    prev_best_ms,
                )

    def _resolve_rig_for_car(self, car_id: int) -> tuple[dict[str, object] | None, dict[str, object]]:
        with self._lock:
            car_info = dict(self.connected_cars.get(car_id, {}))
        driver_name = str(car_info.get("driver_name") or "").strip()
        if not self.state or car_id in self.ai_car_ids:
            return None, car_info
        if _is_bot_or_spectator_name(driver_name):
            return None, car_info
        d_low = driver_name.lower()
        for rig in self.state.get_group_rigs(self.group_id):
            r_id = str(rig.get("rig_id", ""))
            r_driver = str(rig.get("driver_name") or "").strip()
            if d_low and (d_low == r_driver.lower() or d_low == r_id.lower() or (r_id and d_low.endswith(r_id.lower()))):
                return rig, car_info
        return None, car_info

    def _reset_server_overtake(self, car_id: int, now: float) -> None:
        with self._lock:
            st = self._overtake_state.get(car_id)
            if not st:
                return
            st["score"] = 0.0
            st["combo"] = 1.0
            st["combo_timer"] = 0.0
            st["slow_timer"] = 0.0
            st["last_ts"] = now
            snapshot = dict(st)
        self._publish_server_overtake(car_id, snapshot, now)

    def _update_server_overtake(self, car_id: int, pos_entry: dict[str, object], now: float) -> None:
        """Lightweight server-side No Hesi fallback tracker driven by ACSP_CAR_UPDATE."""
        if car_id in self.ai_car_ids:
            return
        with self._lock:
            car_info = self.connected_cars.get(car_id, {})
            d_name = str(car_info.get("driver_name") or "").strip()
            if _is_bot_or_spectator_name(d_name):
                return
            st = self._overtake_state.get(car_id)
            if not st:
                st = {
                    "score": 0.0,
                    "best": 0,
                    "combo": 1.0,
                    "combo_timer": 0.0,
                    "slow_timer": 0.0,
                    "overtakes": 0,
                    "near_misses": 0,
                    "last_ts": now,
                    "last_publish": 0.0,
                    "passed_at": {},
                }
                self._overtake_state[car_id] = st
            dt = max(0.0, min(0.5, now - float(st["last_ts"])))
            st["last_ts"] = now
            speed = float(pos_entry["speed_kph"])  # type: ignore[arg-type]
            if speed >= 80.0:
                st["slow_timer"] = 0.0
                if float(st["combo_timer"]) > 0:
                    st["combo_timer"] = max(0.0, float(st["combo_timer"]) - dt)
                    if float(st["combo_timer"]) <= 0:
                        st["combo"] = 1.0
                if float(st["score"]) > 0 or speed >= 140.0:
                    pace = 35.0 if speed >= 230.0 else (18.0 if speed >= 160.0 else 6.0)
                    st["score"] = float(st["score"]) + pace * float(st["combo"]) * dt

                # Check close passes against nearby vehicles
                wp = pos_entry["world_pos"]
                px, py, pz = float(wp[0]), float(wp[1]), float(wp[2])  # type: ignore[index]
                vel = pos_entry["vel"]
                vx, vz = float(vel[0]), float(vel[2])  # type: ignore[index]
                v_len = math.sqrt(vx * vx + vz * vz)
                if v_len > 1.0:
                    fx, fz = vx / v_len, vz / v_len
                    passed_at: dict[int, float] = st["passed_at"]  # type: ignore[assignment]
                    for other_id, other_pos in self.car_positions.items():
                        if other_id == car_id or (now - float(other_pos.get("updated_at", 0))) > 2.0:
                            continue
                        if now - passed_at.get(other_id, -99.0) < 3.0:
                            continue
                        owp = other_pos["world_pos"]
                        ox, oy, oz = float(owp[0]), float(owp[1]), float(owp[2])  # type: ignore[index]
                        if abs(oy - py) > 4.0:
                            continue
                        dx, dz = ox - px, oz - pz
                        fwd = dx * fx + dz * fz
                        if -6.0 <= fwd <= -0.5:
                            dist_sq = dx * dx + dz * dz
                            lat = math.sqrt(max(0.0, dist_sq - fwd * fwd))
                            if lat < 5.0 and speed > float(other_pos.get("speed_kph", 0)) + 8.0:
                                mult = min(2.25, 1.0 + max(0.0, (speed - 120.0) / 160.0))
                                if lat < 2.6:
                                    base, cgain, is_nm = 300, 0.45, True
                                elif lat < 3.6:
                                    base, cgain, is_nm = 180, 0.30, True
                                else:
                                    base, cgain, is_nm = 90, 0.15, False
                                st["score"] = float(st["score"]) + int(base * mult * float(st["combo"]))
                                st["combo"] = min(25.0, float(st["combo"]) + cgain)
                                st["combo_timer"] = 8.0
                                st["overtakes"] = int(st["overtakes"]) + 1
                                if is_nm:
                                    st["near_misses"] = int(st["near_misses"]) + 1
                                passed_at[other_id] = now
            else:
                if float(st["score"]) > 0:
                    st["slow_timer"] = float(st["slow_timer"]) + dt
                    if float(st["slow_timer"]) >= 3.0:
                        st["score"] = 0.0
                        st["combo"] = 1.0
                        st["combo_timer"] = 0.0
                        st["slow_timer"] = 0.0

            cur_int = int(float(st["score"]))
            if cur_int > int(st["best"]):
                st["best"] = cur_int
            should_publish = (now - float(st["last_publish"])) >= 1.5 and (cur_int > 0 or int(st["best"]) > 0)
            if should_publish:
                st["last_publish"] = now
                snapshot = dict(st)
            else:
                snapshot = None
        if snapshot is not None:
            self._publish_server_overtake(car_id, snapshot, now)

    def _publish_server_overtake(self, car_id: int, snapshot: dict[str, object], now: float) -> None:
        if not self.state:
            return
        matched_rig, car_info = self._resolve_rig_for_car(car_id)
        if not matched_rig:
            return
        rig_id = str(matched_rig.get("rig_id", ""))
        existing = self.state.get_live_overtake(rig_id)
        # Prefer exact client Lua updates when they arrived within the last 5 seconds
        if existing and existing.get("source") == "lua" and (now - float(existing.get("updated_at", 0))) < 5.0:
            return
        driver_name = str(matched_rig.get("driver_name") or car_info.get("driver_name") or rig_id)
        active_group_sid = ""
        if hasattr(self.state, "get_all_sessions"):
            for s in self.state.get_all_sessions():
                if s.get("status") == "racing" and str(s.get("group_id") or "") == self.group_id:
                    active_group_sid = str(s.get("session_id") or "")
                    break
        session_id = str(
            matched_rig.get("current_session_id")
            or active_group_sid
            or self.state.get_latest_session_id()
            or self.session_id
            or self.group_id
        )
        score = int(float(snapshot.get("score", 0)))
        best = int(float(snapshot.get("best", score)))
        combo = float(snapshot.get("combo", 1.0))
        overtakes = int(snapshot.get("overtakes", 0))
        near_misses = int(snapshot.get("near_misses", 0))
        car_model = str(car_info.get("car_model") or matched_rig.get("selected_car") or "")
        self.state.update_live_overtake(
            rig_id,
            driver_name=driver_name,
            group_id=self.group_id,
            session_id=session_id,
            score=score,
            best_score=best,
            combo=combo,
            overtakes=overtakes,
            near_misses=near_misses,
            track=self.track,
            car=car_model,
            source="udp",
        )
        if best > 0:
            from apps.orchestrator.services.leaderboard_db import is_unregistered_rig_driver

            if not is_unregistered_rig_driver(driver_name, rig_id):
                self.state.leaderboard_db.upsert_overtake_score(
                    rig_id=rig_id,
                    session_id=session_id,
                    score=best,
                    driver_name=driver_name,
                    driver_uuid=str(matched_rig.get("driver_uuid") or "") or None,
                    car=car_model,
                    track=self.track,
                    group_name=self.group_name,
                    best_combo=combo,
                    overtakes=overtakes,
                    near_misses=near_misses,
                    timestamp=now,
                )

    def get_human_positions(self) -> list[dict[str, object]]:
        """Return latest live positions for connected human drivers (no AI/Spectator)."""
        now = time.time()
        with self._lock:
            out: list[dict[str, object]] = []
            for car_id, pos in self.car_positions.items():
                if car_id in self.ai_car_ids:
                    continue
                if now - float(pos.get("updated_at", 0)) > 15.0:
                    continue
                car_info = self.connected_cars.get(car_id, {})
                d_name = str(car_info.get("driver_name") or "").strip()
                if _is_bot_or_spectator_name(d_name):
                    continue
                out.append({
                    "car_id": car_id,
                    "driver_name": d_name,
                    "car_model": str(car_info.get("car_model") or ""),
                    "world_pos": pos.get("world_pos"),
                    "speed_kph": pos.get("speed_kph", 0.0),
                    "normalized_pos": pos.get("normalized_pos", 0.0),
                    "gear": pos.get("gear", 0),
                })
            return out

    def get_status(self) -> dict[str, object]:
        """Return live telemetry/plugin snapshot for this group's server."""
        with self._lock:
            return {
                "group_id": self.group_id,
                "running": self._running,
                "listen_port": self.listen_port,
                "server_plugin_port": self.server_plugin_port,
                "protocol_version": self.protocol_version,
                "packets_received": self.packets_received,
                "packets_sent": self.packets_sent,
                "last_packet_at": self.last_packet_at,
                "session_info": dict(self.session_info),
                "connected_cars": list(self.connected_cars.values()),
                "car_positions": dict(self.car_positions),
                "recent_laps": list(self.recent_laps)[-15:],
                "recent_events": list(self.recent_events)[-25:],
                "recent_chat": list(self.recent_chat)[-20:],
            }
