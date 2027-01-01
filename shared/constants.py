"""Shared constants for Ridge-Link system."""

from __future__ import annotations

from dataclasses import dataclass

# --- Network Configuration ---

HEARTBEAT_PORT: int = 5001
COMMAND_PORT: int = 5000
UI_PORT: int = 8000
HEARTBEAT_INTERVAL_SEC: float = 2.0
HEARTBEAT_TIMEOUT_SEC: float = 10.0
TELEMETRY_HZ: float = 10.0  # Telemetry polling rate

# --- Mumble Voice Chat ---

MUMBLE_PORT: int = 64738
MUMBLE_BOT_USER: str = "Ridge-Bot"
MUMBLE_ADMIN_USER: str = "Admin"
MUMBLE_ROOT_CHANNEL: str = "Ridge-Link"
MUMBLE_CHANNELS: list[str] = ["Room 1", "Room 2", "Room 3", "Room 4", "Room 5", "Room 6"]


# --- Default Paths (Windows) ---

DEFAULT_AC_PATH: str = r"C:\Program Files (x86)\Steam\steamapps\common\assettocorsa\acs.exe"
DEFAULT_AC_FOLDER: str = r"C:\Program Files (x86)\Steam\steamapps\common\assettocorsa"
DEFAULT_CM_PATH: str = r"C:\Program Files (x86)\Steam\steamapps\common\assettocorsa\Content Manager.exe"
DEFAULT_ADMIN_SHARE: str = r"\\ADMIN-PC\RidgeContent"
DEFAULT_CONTENT_FOLDER: str = r"C:\Program Files (x86)\Steam\steamapps\common\assettocorsa"

# --- Graphics / Pure Post-Processing ---

DEFAULT_PP_FILTER: str = "CDimagined"
FALLBACK_PP_FILTER: str = "pureHDR"

# --- Firewall Ports ---

FIREWALL_PORTS: list[dict[str, str]] = [
    {"name": "Ridge AC UDP", "protocol": "UDP", "port": "9600"},
    {"name": "Ridge AC TCP", "protocol": "TCP", "port": "9600"},
    {"name": "Ridge AC HTTP (8080)", "protocol": "TCP", "port": "8080"},
    {"name": "Ridge AC HTTP", "protocol": "TCP", "port": "8081"},
    {"name": "Ridge Link Heartbeat", "protocol": "UDP", "port": str(HEARTBEAT_PORT)},
    {"name": "Ridge Link Command", "protocol": "TCP", "port": str(COMMAND_PORT)},
    {"name": "Ridge Link UI", "protocol": "TCP", "port": str(UI_PORT)},
    {"name": "Ridge Mumble TCP", "protocol": "TCP", "port": str(MUMBLE_PORT)},
    {"name": "Ridge Mumble UDP", "protocol": "UDP", "port": str(MUMBLE_PORT)},
]


# --- Car Catalog ---


@dataclass(frozen=True)
class CarDef:
    """A car definition for the catalog."""

    id: str
    name: str
    brand: str
    car_class: str


CAR_CATALOG: list[CarDef] = [
    CarDef("ks_ferrari_488_gt3", "Ferrari 488 GT3", "Ferrari", "GT3"),
    CarDef("ks_lamborghini_huracan_gt3", "Lambo Huracán GT3", "Lamborghini", "GT3"),
    CarDef("ks_porsche_911_gt3_rs", "Porsche 911 GT3 RS", "Porsche", "GT3"),
    CarDef("ks_mclaren_650s_gt3", "McLaren 650S GT3", "McLaren", "GT3"),
    CarDef("ks_audi_r8_lms", "Audi R8 LMS", "Audi", "GT3"),
    CarDef("ks_mercedes_amg_gt3", "Mercedes AMG GT3", "Mercedes", "GT3"),
    CarDef("ks_bmw_m6_gt3", "BMW M6 GT3", "BMW", "GT3"),
    CarDef("ks_nissan_gt_r_gt3", "Nissan GT-R GT3", "Nissan", "GT3"),
    CarDef("ks_corvette_c7_r", "Corvette C7.R", "Chevrolet", "GTE"),
    CarDef("ks_ferrari_488_gte", "Ferrari 488 GTE", "Ferrari", "GTE"),
    CarDef("tatuusfa1", "Tatuus FA.01", "Tatuus", "FORMULA"),
]

DEFAULT_CAR_POOL: list[str] = [
    "ks_ferrari_488_gt3",
    "ks_lamborghini_huracan_gt3",
    "ks_porsche_911_gt3_rs",
]


# --- Track Catalog ---


@dataclass(frozen=True)
class TrackDef:
    """A track definition for the catalog."""

    id: str
    name: str


TRACK_CATALOG: list[TrackDef] = [
    TrackDef("monza", "Monza - Grand Prix"),
    TrackDef("spa", "Spa-Francorchamps"),
    TrackDef("nordschleife", "Nürburgring Nordschleife"),
]


# --- Weather Options ---


@dataclass(frozen=True)
class WeatherDef:
    """A weather preset."""

    id: str
    name: str


WEATHER_OPTIONS: list[WeatherDef] = [
    WeatherDef("15", "Clear"),
    WeatherDef("16", "Few Clouds"),
    WeatherDef("17", "Partly Cloudy"),
    WeatherDef("19", "Overcast"),
    WeatherDef("20", "Fog"),
    WeatherDef("6", "Light Rain"),
    WeatherDef("7", "Rain"),
    WeatherDef("8", "Heavy Rain"),
    WeatherDef("1", "Thunderstorm"),
]

# Maps legacy/extended weather IDs onto the consolidated WEATHER_OPTIONS IDs.
_WEATHER_CONSOLIDATION_MAP: dict[str, str] = {
    "0": "1",
    "1": "1",
    "2": "1",
    "3": "6",
    "4": "6",
    "5": "6",
    "6": "6",
    "7": "7",
    "8": "8",
    "9": "19",
    "10": "19",
    "11": "19",
    "12": "19",
    "13": "19",
    "14": "19",
    "15": "15",
    "16": "16",
    "17": "17",
    "18": "17",
    "19": "19",
    "20": "20",
    "21": "20",
    "22": "20",
    "23": "20",
    "24": "20",
    "25": "20",
    "26": "8",
    "27": "8",
    "28": "8",
    "29": "19",
    "30": "15",
    "31": "19",
    "32": "8",
    "None": "15",
    "none": "15",
    "": "15",
    "0_sun": "15",
    "1_nosun": "19",
    "1_light_fog": "20",
    "2_heavy_fog": "20",
    "2_clouds": "17",
    "3_clear": "15",
    "4_mid_clear": "16",
    "4_mid_clouds": "17",
    "5_light_clouds": "16",
    "6_heavy_clouds": "19",
}


def normalize_weather_id(weather: str | None) -> str:
    """Map any legacy or extended weather preset ID to a consolidated Pure WeatherFX ID."""
    if weather is None:
        return "15"
    raw = str(weather).strip()
    if raw in _WEATHER_CONSOLIDATION_MAP:
        return _WEATHER_CONSOLIDATION_MAP[raw]
    low = raw.lower()
    if low in _WEATHER_CONSOLIDATION_MAP:
        return _WEATHER_CONSOLIDATION_MAP[low]
    return "15"

# Maps numeric/string weather preset IDs to CSP WeatherFX names (AssettoServer /setcspweather)
CSP_WEATHER_FX_NAMES: dict[str, str] = {
    "0": "LightThunderstorm",
    "1": "Thunderstorm",
    "2": "HeavyThunderstorm",
    "3": "LightDrizzle",
    "4": "Drizzle",
    "5": "HeavyDrizzle",
    "6": "LightRain",
    "7": "Rain",
    "8": "HeavyRain",
    "9": "LightSnow",
    "10": "Snow",
    "11": "HeavySnow",
    "12": "LightSleet",
    "13": "Sleet",
    "14": "HeavySleet",
    "15": "Clear",
    "16": "FewClouds",
    "17": "ScatteredClouds",
    "18": "BrokenClouds",
    "19": "OvercastClouds",
    "20": "Fog",
    "21": "Mist",
    "22": "Smoke",
    "23": "Haze",
    "24": "Sand",
    "25": "Dust",
    "26": "Squalls",
    "27": "Tornado",
    "28": "Hurricane",
    "29": "Cold",
    "30": "Hot",
    "31": "Windy",
    "32": "Hail",
    "0_sun": "Clear",
    "1_nosun": "OvercastClouds",
    "2_clouds": "ScatteredClouds",
    "3_clear": "Clear",
    "4_mid_clouds": "BrokenClouds",
    "5_light_clouds": "FewClouds",
    "6_heavy_clouds": "OvercastClouds",
}


# --- Assetto Corsa Server Config ---

DEFAULT_TRACK_LAYOUTS: dict[str, str] = {
    "ks_nordschleife": "nordschleife",
    "ks_nurburgring": "layout_gp_a",
    "ks_silverstone": "gp",
    "ks_brands_hatch": "gp",
    "ks_red_bull_ring": "layout_gp",
    "ks_vallelunga": "extended_circuit",
    "ks_highlands": "layout_int",
    "ks_black_cat_county": "layout_int",
    "ks_monza66": "full",
    "ks_barcelona": "layout_gp",
}

AC_SERVER_NAME: str = "Ridge-Link Racing"
AC_SERVER_PASSWORD: str = "ridge"
AC_ADMIN_PASSWORD: str = "ridgeadmin"
AC_UDP_PORT: int = 9600
AC_TCP_PORT: int = 9600
AC_HTTP_PORT: int = 8081
