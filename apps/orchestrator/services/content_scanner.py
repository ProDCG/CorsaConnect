"""Scan admin master content folder for installed cars and tracks.

Reads the ui_car.json metadata files to build a rich catalog with
display names, brands, and classes — replacing the hardcoded CAR_CATALOG.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field

from shared.constants import DEFAULT_TRACK_LAYOUTS

logger = logging.getLogger("ridge.content_scanner")


@dataclass
class ScannedCar:
    """A car discovered by scanning the content folder."""

    id: str
    name: str
    brand: str
    car_class: str


@dataclass
class ScannedTrack:
    """A track discovered by scanning the content folder."""

    id: str
    name: str
    layouts: list[dict[str, object]] = field(default_factory=list)
    has_ai_spline: bool = False
    ai_files: list[str] = field(default_factory=list)


_DEFAULT_AI_TRACKS: frozenset[str] = frozenset({
    "monza",
    "spa",
    "nurburgring",
    "ks_nordschleife",
    "silverstone",
    "imola",
    "mugello",
    "brands_hatch",
})


def _resolve_tracks_dir(content_folder: str) -> str | None:
    """Resolve the AC tracks directory from a configured content folder."""
    candidates = [
        os.path.join(content_folder, "Client", "content", "tracks"),
        os.path.join(content_folder, "content", "tracks"),
        os.path.join(content_folder, "tracks"),
    ]
    for path in candidates:
        if os.path.isdir(path):
            return path
    return None


def _inspect_dir_ai_files(base_dir: str) -> list[str]:
    """Return recognized AI/traffic filenames present under base_dir/{ai,data}."""
    target_names = {"fast_lane.ai", "fast_lane.aip", "pit_lane.ai", "traffic.json"}
    found: list[str] = []
    for sub in ("ai", "data"):
        subdir = os.path.join(base_dir, sub)
        if not os.path.isdir(subdir):
            continue
        try:
            for fname in sorted(os.listdir(subdir)):
                low = fname.lower()
                if low in target_names and os.path.isfile(os.path.join(subdir, fname)):
                    rel = f"{sub}/{fname}"
                    if rel not in found:
                        found.append(rel)
        except OSError:
            pass
    return found


def check_track_ai_support(
    content_folder: str, track_id: str, layout_id: str | None = None
) -> dict[str, object]:
    """Check whether a track (and optional layout) contains AI spline files."""
    effective_layout = layout_id or DEFAULT_TRACK_LAYOUTS.get(track_id)
    tracks_dir = _resolve_tracks_dir(content_folder)
    if not tracks_dir:
        fallback_ai = track_id in _DEFAULT_AI_TRACKS
        return {
            "track_id": track_id,
            "layout_id": effective_layout,
            "has_ai_spline": fallback_ai,
            "has_pit_lane": fallback_ai,
            "ai_files": ["ai/fast_lane.ai"] if fallback_ai else [],
            "tracks_dir_found": False,
        }

    track_dir = os.path.join(tracks_dir, track_id)
    if not os.path.isdir(track_dir):
        return {
            "track_id": track_id,
            "layout_id": effective_layout,
            "has_ai_spline": False,
            "has_pit_lane": False,
            "ai_files": [],
            "tracks_dir_found": True,
        }

    inspect_dirs: list[str] = []
    if effective_layout:
        layout_dir = os.path.join(track_dir, effective_layout)
        if os.path.isdir(layout_dir):
            inspect_dirs.append(layout_dir)
        if layout_id is None and (not os.path.isdir(layout_dir) or not _inspect_dir_ai_files(layout_dir)):
            inspect_dirs.append(track_dir)
        elif not inspect_dirs and layout_id is not None:
            inspect_dirs.append(track_dir)
    else:
        inspect_dirs.append(track_dir)

    ai_files: list[str] = []
    for d in inspect_dirs:
        for rel in _inspect_dir_ai_files(d):
            if rel not in ai_files:
                ai_files.append(rel)

    basenames = {os.path.basename(f).lower() for f in ai_files}
    has_ai_spline = "fast_lane.ai" in basenames or "fast_lane.aip" in basenames
    has_pit_lane = "pit_lane.ai" in basenames

    return {
        "track_id": track_id,
        "layout_id": effective_layout,
        "has_ai_spline": has_ai_spline,
        "has_pit_lane": has_pit_lane,
        "ai_files": ai_files,
        "tracks_dir_found": True,
    }


def scan_cars(content_folder: str) -> list[ScannedCar]:
    """Scan the admin master content folder for installed cars.

    Looks in: {content_folder}/Client/content/cars/*/ui/ui_car.json
    Falls back to {content_folder}/content/cars/ if Client/ doesn't exist.
    """
    candidates = [
        os.path.join(content_folder, "Client", "content", "cars"),
        os.path.join(content_folder, "content", "cars"),
        # Direct cars folder (if content_folder points to AC install)
        os.path.join(content_folder, "cars"),
    ]

    cars_dir = None
    for path in candidates:
        if os.path.isdir(path):
            cars_dir = path
            break

    if not cars_dir:
        logger.warning("No cars directory found in content folder: %s — falling back to default catalog", content_folder)
        from shared.constants import CAR_CATALOG
        return [ScannedCar(id=c.id, name=c.name, brand=c.brand, car_class=c.car_class) for c in CAR_CATALOG]

    cars: list[ScannedCar] = []
    try:
        for entry in sorted(os.listdir(cars_dir)):
            car_path = os.path.join(cars_dir, entry)
            if not os.path.isdir(car_path):
                continue

            # Try to read ui_car.json for metadata
            ui_json = os.path.join(car_path, "ui", "ui_car.json")
            name = entry
            brand = ""
            car_class = ""

            if os.path.isfile(ui_json):
                try:
                    with open(ui_json, encoding="utf-8", errors="replace") as f:
                        raw = f.read()
                    # Handle BOM and other encoding quirks
                    raw = raw.lstrip("\ufeff")
                    data = json.loads(raw)
                    name = data.get("name", entry)
                    brand = data.get("brand", "")
                    car_class = data.get("class", data.get("tags", [""])[0] if data.get("tags") else "")
                except (json.JSONDecodeError, KeyError, IndexError) as e:
                    logger.debug("Could not parse ui_car.json for %s: %s", entry, e)

            cars.append(ScannedCar(
                id=entry,
                name=name,
                brand=brand.strip().title() if brand else "",
                car_class=car_class.strip().title() if car_class else "",
            ))
    except OSError as e:
        logger.error("Failed to scan cars directory %s: %s", cars_dir, e)

    logger.info("Scanned %d cars from %s", len(cars), cars_dir)
    return cars


def scan_tracks(content_folder: str) -> list[ScannedTrack]:
    """Scan the admin master content folder for installed tracks."""
    tracks_dir = _resolve_tracks_dir(content_folder)

    if not tracks_dir:
        logger.warning("No tracks directory found in content folder: %s — falling back to default tracks", content_folder)
        return [
            ScannedTrack(id="monza", name="Monza", has_ai_spline=True),
            ScannedTrack(id="spa", name="Spa Francorchamps", has_ai_spline=True),
            ScannedTrack(id="nurburgring", name="Nürburgring", has_ai_spline=True),
            ScannedTrack(id="silverstone", name="Silverstone", has_ai_spline=True),
            ScannedTrack(id="imola", name="Imola", has_ai_spline=True),
            ScannedTrack(id="mugello", name="Mugello", has_ai_spline=True),
            ScannedTrack(id="brands_hatch", name="Brands Hatch", has_ai_spline=True),
        ]

    tracks: list[ScannedTrack] = []
    try:
        for entry in sorted(os.listdir(tracks_dir)):
            track_path = os.path.join(tracks_dir, entry)
            if not os.path.isdir(track_path):
                continue

            # Try to read ui_track.json for display name
            ui_json = os.path.join(track_path, "ui", "ui_track.json")
            name = entry
            layouts: list[dict[str, object]] = []

            if os.path.isfile(ui_json):
                try:
                    with open(ui_json, encoding="utf-8", errors="replace") as f:
                        raw = f.read().lstrip("\ufeff")
                    data = json.loads(raw)
                    name = data.get("name", entry)
                except (json.JSONDecodeError, KeyError):
                    pass

            base_ai_files = _inspect_dir_ai_files(track_path)
            base_basenames = {os.path.basename(f).lower() for f in base_ai_files}
            base_has_ai = "fast_lane.ai" in base_basenames or "fast_lane.aip" in base_basenames
            all_ai_files = list(base_ai_files)

            # Scan for track config variants inside the ui/ directory
            ui_dir = os.path.join(track_path, "ui")
            any_layout_has_ai = False
            if os.path.isdir(ui_dir):
                for sub in sorted(os.listdir(ui_dir)):
                    sub_ui_dir = os.path.join(ui_dir, sub)
                    if not os.path.isdir(sub_ui_dir):
                        continue

                    sub_ui = os.path.join(sub_ui_dir, "ui_track.json")
                    if os.path.isfile(sub_ui):
                        layout_name = sub
                        try:
                            with open(sub_ui, encoding="utf-8", errors="replace") as f:
                                raw = f.read().lstrip("\ufeff")
                            data = json.loads(raw)
                            layout_name = data.get("name", layout_name)
                        except (json.JSONDecodeError, KeyError):
                            pass

                        layout_dir = os.path.join(track_path, sub)
                        if os.path.isdir(layout_dir):
                            layout_ai_files = _inspect_dir_ai_files(layout_dir)
                            layout_basenames = {os.path.basename(f).lower() for f in layout_ai_files}
                            layout_has_ai = (
                                "fast_lane.ai" in layout_basenames
                                or "fast_lane.aip" in layout_basenames
                            )
                            for rel in layout_ai_files:
                                prefixed = f"{sub}/{rel}"
                                if prefixed not in all_ai_files:
                                    all_ai_files.append(prefixed)
                        else:
                            layout_has_ai = base_has_ai

                        if layout_has_ai:
                            any_layout_has_ai = True
                        layouts.append({
                            "id": sub,
                            "name": layout_name,
                            "has_ai_spline": layout_has_ai,
                        })

            tracks.append(
                ScannedTrack(
                    id=entry,
                    name=name,
                    layouts=layouts,
                    has_ai_spline=base_has_ai or any_layout_has_ai,
                    ai_files=all_ai_files,
                )
            )
    except OSError as e:
        logger.error("Failed to scan tracks directory %s: %s", tracks_dir, e)

    logger.info("Scanned %d tracks from %s", len(tracks), tracks_dir)
    return tracks


def detect_csp_version(content_folder: str) -> dict[str, object]:
    """Detect Custom Shaders Patch installation and version from an AC folder."""
    cleaned = (content_folder or "").rstrip("/\\")
    candidates: list[str] = []
    if cleaned:
        candidates.append(cleaned)
        if os.path.basename(cleaned).lower() == "content":
            parent = os.path.dirname(cleaned)
            if parent:
                candidates.append(parent)
        client_dir = os.path.join(cleaned, "Client")
        if os.path.isdir(client_dir):
            candidates.append(client_dir)

    ac_root = cleaned
    for candidate in candidates:
        if os.path.isfile(os.path.join(candidate, "dwrite.dll")) or os.path.isdir(os.path.join(candidate, "extension")):
            ac_root = candidate
            break

    has_dwrite_dll = bool(ac_root and os.path.isfile(os.path.join(ac_root, "dwrite.dll")))
    has_extension_dir = bool(ac_root and os.path.isdir(os.path.join(ac_root, "extension")))

    version: str | None = None
    build: str | None = None
    manifest_candidates = [
        os.path.join(ac_root, "extension", "config", "data_manifest.ini"),
        os.path.join(ac_root, "extension", "internal", "data_manifest.ini"),
    ] if ac_root else []

    for manifest_path in manifest_candidates:
        if not os.path.isfile(manifest_path):
            continue
        try:
            with open(manifest_path, encoding="utf-8", errors="replace") as f:
                raw_lines = f.read().splitlines()
        except OSError:
            continue

        has_version_section = any(line.strip().upper() == "[VERSION]" for line in raw_lines)
        in_section = not has_version_section
        for line in raw_lines:
            stripped = line.strip()
            if not stripped or stripped.startswith(";") or stripped.startswith("#"):
                continue
            if stripped.startswith("[") and stripped.endswith("]"):
                in_section = stripped.upper() == "[VERSION]"
                continue
            if not in_section or "=" not in stripped:
                continue
            key, val = stripped.split("=", 1)
            key_up = key.strip().upper()
            val_clean = val.strip().strip('"').strip("'")
            if not val_clean:
                continue
            if version is None and key_up in ("SHADERS_PATCH", "VERSION", "NAME"):
                version = val_clean
            elif build is None and key_up in ("SHADERS_PATCH_BUILD", "BUILD", "VERSION_CODE"):
                build = val_clean
        if version is not None or build is not None:
            break

    return {
        "installed": bool(has_dwrite_dll and has_extension_dir),
        "version": version,
        "build": build,
        "has_dwrite_dll": has_dwrite_dll,
        "has_extension_dir": has_extension_dir,
        "ac_root": ac_root,
    }
