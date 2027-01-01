"""Shared Pydantic models for Ridge-Link orchestrator and sled communication."""

from __future__ import annotations

import time
import uuid

from pydantic import BaseModel, Field

# --- Rig Models ---


class RigStatusUpdate(BaseModel):
    """Payload sent by sleds/kiosks to update their status."""

    status: str | None = None
    selected_car: str | None = None
    cpu_temp: float | None = None
    telemetry: dict[str, object] | None = None
    ip: str | None = None
    simhub_connected: bool | None = None
    mumble_connected: bool | None = None
    steam_connected: bool | None = None
    moza_connected: bool | None = None
    simcube_connected: bool | None = None


class Rig(BaseModel):
    """Represents a single racing rig in the system."""

    rig_id: str
    ip: str
    status: str = "idle"  # idle, setup, ready, racing, error
    selected_car: str | None = None
    cpu_temp: float = 0.0
    mod_version: str = "unknown"
    last_seen: float = Field(default_factory=time.time)
    telemetry: dict[str, object] | None = None
    last_lap_count: int = 0
    group_id: str | None = None
    mumble_channel: str | None = None
    mumble_connected: bool | None = None


# --- Rig Group Models ---


class RigGroup(BaseModel):
    """A named group of rigs that can receive commands together."""

    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:8])
    name: str
    mode: str = "racing"  # racing | nohesi (legacy: multiplayer | solo)
    rig_ids: list[str] = Field(default_factory=list)
    # Per-group race settings
    track: str = "monza"
    track_layout: str | None = None
    weather: str = "15"
    car_pool: list[str] = Field(default_factory=list)
    ai_count: int = 0
    ai_difficulty: int = 80  # 0-100 (AC's AI strength)
    ai_mode: str = "race"  # "off" | "race" | "traffic"
    traffic_density: int = 10  # AiPerPlayerTargetCount when ai_mode == "traffic"
    traffic_max_speed_kph: int = 100
    traffic_aggression: float = 0.5
    traffic_two_way: bool = False
    traffic_car_pool: list[str] = Field(default_factory=list)
    overtake_enabled: bool = False
    overtake_leaderboard_enabled: bool = True
    overtake_hud_style: str = "nohesi"
    weather_fx_enabled: bool = True
    rain_grip_reduction: float = 0.15
    dynamic_weather: bool = False
    weather_transition_sec: int = 180
    practice_enabled: bool = False
    practice_time: int = 0
    qualy_enabled: bool = False
    qualy_time: int = 0
    race_enabled: bool = True
    race_laps: int = 10
    penalties_enabled: bool = False
    unlimited_fuel: bool = False
    damage_enabled: bool = True
    allow_wrong_way: bool = False
    sun_angle: int = -16  # AC SUN_ANGLE: 16 * (hour - 13); -16 = 12:00 Midday, 0 = 13:00, 88 = 18:30, 152 = 22:30
    time_mult: int = 1  # Time speed multiplier (1 = real-time)
    session_duration_min: int = 30  # Session countdown timer (minutes)
    ambient_temp: int = 26  # Ambient temperature °C
    track_grip: int = 100  # Track grip 0-100%
    freeplay: bool = False  # When true, session timer is disabled
    voice_channel: str | None = None


class RigGroupCreate(BaseModel):
    """Payload for creating a new rig group."""

    name: str
    mode: str = "racing"
    voice_channel: str | None = None


class RigGroupUpdate(BaseModel):
    """Payload for updating an existing rig group."""

    name: str | None = None
    mode: str | None = None
    track: str | None = None
    track_layout: str | None = None
    weather: str | None = None
    car_pool: list[str] | None = None
    ai_count: int | None = None
    ai_difficulty: int | None = None
    ai_mode: str | None = None
    traffic_density: int | None = None
    traffic_max_speed_kph: int | None = None
    traffic_aggression: float | None = None
    traffic_two_way: bool | None = None
    traffic_car_pool: list[str] | None = None
    overtake_enabled: bool | None = None
    overtake_leaderboard_enabled: bool | None = None
    overtake_hud_style: str | None = None
    weather_fx_enabled: bool | None = None
    rain_grip_reduction: float | None = None
    dynamic_weather: bool | None = None
    weather_transition_sec: int | None = None
    practice_enabled: bool | None = None
    practice_time: int | None = None
    qualy_enabled: bool | None = None
    qualy_time: int | None = None
    race_enabled: bool | None = None
    race_laps: int | None = None
    penalties_enabled: bool | None = None
    unlimited_fuel: bool | None = None
    damage_enabled: bool | None = None
    allow_wrong_way: bool | None = None
    sun_angle: int | None = None
    time_mult: int | None = None
    session_duration_min: int | None = None
    ambient_temp: int | None = None
    track_grip: int | None = None
    freeplay: bool | None = None
    voice_channel: str | None = None


class RigGroupAddRig(BaseModel):
    """Payload for adding a rig to a group."""

    rig_id: str


# --- Command Models ---


class Command(BaseModel):
    """Command to send to one or more rigs."""

    rig_id: str
    action: str  # SETUP_MODE, LAUNCH_RACE, KILL_RACE
    track: str | None = None
    car: str | None = None
    weather: str | None = None
    practice_time: int = 0
    qualy_time: int = 0
    race_laps: int = 10
    race_time: int = 0
    allow_drs: bool = True
    use_server: bool = False
    session_time: int | None = None  # Legacy support
    server_ip: str | None = None
    ai_count: int = 0
    ai_difficulty: int = 80
    car_pool: list[str] = Field(default_factory=list)
    sync_source_path: str | None = None
    sync_target_path: str | None = None
    sync_cars: bool = True
    sync_tracks: bool = True
    sync_csp: bool = False
    sync_weather: bool = False


# --- Settings Models ---


class GlobalSettings(BaseModel):
    """Global race/session configuration."""

    practice_time: int = 0
    qualy_time: int = 0
    race_laps: int = 10
    race_time: int = 0
    allow_drs: bool = True
    selected_track: str = "monza"
    selected_weather: str = "15"
    content_folder: str = r"C:\Program Files (x86)\Steam\steamapps\common\assettocorsa"
    sync_source_path: str = r"\\ADMIN-PC\RidgeContent"
    sync_target_path: str = r"C:\Program Files (x86)\Steam\steamapps\common\assettocorsa"
    enable_csp: bool = False
    server_backend: str = "auto"  # "auto" | "assettoserver" | "acserver"
    assettoserver_path: str = ""
    udp_plugin_base_port: int = 11000
    discord_webhook_url: str | None = None
    discord_channel_name: str | None = "#track-records"
    discord_notify_records: bool = True
    discord_notify_podiums: bool = False

    # Discord Debug Webhook & Granular Filters
    discord_debug_webhook_url: str | None = None
    discord_debug_channel_name: str | None = "#debug-logs"
    discord_debug_race_start: bool = True
    discord_debug_race_stop: bool = True
    discord_debug_lap_complete: bool = True
    discord_debug_invalid_laps: bool = False
    discord_debug_checkin: bool = True
    discord_debug_api_sync: bool = True
    discord_debug_include_telemetry: bool = True
    discord_debug_include_driver: bool = True
    discord_debug_include_session: bool = True

    # Ridge Sim Racing API (https://theridge.fun/racing-api/)
    ridge_api_url: str = "https://theridge.fun/racing-api/"
    ridge_api_key: str | None = None
    ridge_test_mode: bool = False
    ridge_auto_sync: bool = True
    ridge_poll_interval_sec: int = 3
    ridge_qr_ttl_sec: int = 600
    ridge_show_qr_on_rigs: bool = False


class Branding(BaseModel):
    """Facility branding assets."""

    logo_url: str = "/assets/ridge_logo.png"
    video_url: str = "/assets/idle_race.mp4"


class CarPoolUpdate(BaseModel):
    """Payload to update the available car pool."""

    cars: list[str]


class MapPoolUpdate(BaseModel):
    """Payload to update the available map/track pool."""

    maps: list[str]


class MapCategoriesUpdate(BaseModel):
    """Categorized map lists for Racing and No Hesi sessions."""

    racing: list[str] = Field(default_factory=list)
    nohesi: list[str] = Field(default_factory=list)


class TelemetryConfig(BaseModel):
    """Configuration for which telemetry fields are active."""

    active_fields: list[str] = Field(
        default_factory=lambda: ["velocity", "gforce", "normalized_pos", "gear", "completed_laps", "gas"]
    )


# --- Preset Models ---


class Preset(BaseModel):
    """A saved configuration preset."""

    id: str
    name: str
    mode: str = "racing"
    track: str
    track_layout: str | None = None
    weather: str
    practice_time: int
    qualy_time: int
    race_laps: int
    race_time: int
    allow_drs: bool
    selected_car: str | None = None
    car_pool: list[str] = Field(default_factory=list)
    ai_mode: str | None = None
    ai_count: int | None = None
    ai_difficulty: int | None = None
    traffic_density: int | None = None
    traffic_max_speed_kph: int | None = None
    traffic_aggression: float | None = None
    traffic_two_way: bool | None = None
    overtake_enabled: bool | None = None
    freeplay: bool | None = None
    practice_enabled: bool | None = None
    qualy_enabled: bool | None = None
    race_enabled: bool | None = None


# --- Leaderboard Models ---


class LeaderboardEntry(BaseModel):
    """A single lap record on the leaderboard."""

    id: int | None = None
    rig_id: str
    driver_name: str | None = None
    driver_email: str | None = None
    driver_phone: str | None = None
    driver_uuid: str | None = None
    car: str | None = None
    track: str | None = None
    track_layout: str | None = None
    weather: str | None = None
    group_name: str | None = None
    session_type: str | None = None  # race, qualify, practice
    lap: int = 0
    lap_time_ms: int | None = None  # Per-lap time in milliseconds
    session_id: str | None = None
    source_lap_id: str | None = None
    timestamp: float = Field(default_factory=time.time)
    notification_pending: bool = False
    is_valid: bool = True
    synced_to_ridge: bool = False


class Driver(BaseModel):
    """A registered driver in the facility."""

    id: int | None = None
    driver_uuid: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    display_name: str
    email: str | None = None
    phone: str | None = None
    created_at: float = Field(default_factory=time.time)


# --- Heartbeat Models ---


class HeartbeatPayload(BaseModel):
    """UDP heartbeat broadcast from a sled."""

    rig_id: str
    status: str = "idle"
    cpu_temp: float = 0.0
    mod_version: str = "unknown"
    selected_car: str | None = None
    telemetry: dict[str, object] | None = None
    ip: str | None = None
    simhub_connected: bool | None = None
    mumble_connected: bool | None = None
