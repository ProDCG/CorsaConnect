"""Scan admin master content folder for installed cars and tracks.

Reads the ui_car.json metadata files to build a rich catalog with
display names, brands, and classes — replacing the hardcoded CAR_CATALOG.
"""

from __future__ import annotations

import json
import logging
import os
import re
import zipfile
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
    ai_spline_valid: bool = False
    ai_spline_mismatch: str | None = None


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


def _is_spline_filename(name: str) -> bool:
    """Return True if filename is an AssettoServer / AC AI fast-lane spline."""
    low = os.path.basename(name).lower()
    if low == "pit_lane.ai":
        return False
    return (
        low in ("fast_lane.ai", "fast_lane.aip")
        or low.endswith(".aip")
        or (low.startswith("fast_lane") and (low.endswith(".ai") or low.endswith(".ai.gz")))
    )


def _inspect_dir_ai_files(base_dir: str) -> list[str]:
    """Return recognized AI/traffic filenames present under base_dir/{ai,data}."""
    data_targets = {"fast_lane.ai", "fast_lane.aip", "traffic.json"}
    found: list[str] = []
    for sub in ("ai", "data"):
        subdir = os.path.join(base_dir, sub)
        if not os.path.isdir(subdir):
            continue
        try:
            for fname in sorted(os.listdir(subdir)):
                low = fname.lower()
                full = os.path.join(subdir, fname)
                if not os.path.isfile(full):
                    continue
                if sub == "ai":
                    matched = _is_spline_filename(low) or low in ("pit_lane.ai", "traffic.json")
                else:
                    matched = low in data_targets
                if matched:
                    rel = f"{sub}/{fname}"
                    if rel not in found:
                        found.append(rel)
        except OSError:
            pass
    return found


_NON_LAYOUT_DIRS: frozenset[str] = frozenset({
    "ai",
    "data",
    "ui",
    "skins",
    "sfx",
    "extension",
    "models",
})


def _has_spline_in_dir(base_dir: str) -> bool:
    """Return True if base_dir/{ai,data} contains a fast-lane AI spline (.ai / .aip / .ai.gz)."""
    return any(_is_spline_filename(f) for f in _inspect_dir_ai_files(base_dir))


def _read_aip_declared_track(aip_path: str) -> str | None:
    """Read top-level Track: from config.yml/config.yaml inside an .aip ZIP archive."""
    try:
        with zipfile.ZipFile(aip_path, "r") as zf:
            cfg_members = [
                name
                for name in zf.namelist()
                if not name.endswith("/")
                and os.path.basename(name).lower() in ("config.yml", "config.yaml")
            ]
            if not cfg_members:
                return None
            cfg_members.sort(key=lambda n: (n.count("/"), n.lower()))
            raw = zf.read(cfg_members[0]).decode("utf-8", errors="replace").lstrip("\ufeff")
    except (zipfile.BadZipFile, OSError, KeyError, ValueError):
        return None

    for line in raw.splitlines():
        if line.startswith((" ", "\t")):
            continue
        match = re.match(r"^track\s*:\s*(.*)$", line, re.IGNORECASE)
        if not match:
            continue
        val = match.group(1).strip()
        if not val:
            return None
        if val[0] in ('"', "'"):
            quote = val[0]
            end = val.find(quote, 1)
            val = val[1:end].strip() if end != -1 else val[1:].strip()
        else:
            val = val.split("#", 1)[0].strip()
        return val or None
    return None


def _inspect_dir_aip_mismatch(base_dir: str, track_id: str) -> tuple[str | None, str | None]:
    """Return (rel_aip_path, declared_track) if any .aip in base_dir targets another track."""
    for sub in ("ai", "data"):
        subdir = os.path.join(base_dir, sub)
        if not os.path.isdir(subdir):
            continue
        try:
            for fname in sorted(os.listdir(subdir)):
                if not fname.lower().endswith(".aip"):
                    continue
                full = os.path.join(subdir, fname)
                if not os.path.isfile(full):
                    continue
                declared = _read_aip_declared_track(full)
                if declared and declared.lower() != track_id.lower():
                    return (f"{sub}/{fname}", declared)
        except OSError:
            pass
    return (None, None)


def _has_valid_spline_in_dir(base_dir: str, track_id: str) -> bool:
    """Return True if base_dir has a fast-lane spline with no mismatched .aip Track declaration."""
    return _has_spline_in_dir(base_dir) and _inspect_dir_aip_mismatch(base_dir, track_id)[1] is None


def _is_non_race_layout(layout_name: str) -> bool:
    """Return True for drift, drag, or tourist layouts when auto-picking a race layout."""
    low = layout_name.lower()
    return any(token in low for token in ("drift", "drag", "touristenfahrten"))


def _discover_track_layouts(track_dir: str) -> list[str]:
    """Discover real layout subdirectory names inside a track directory."""
    layouts: list[str] = []
    ui_dir = os.path.join(track_dir, "ui")
    if os.path.isdir(ui_dir):
        try:
            for sub in sorted(os.listdir(ui_dir)):
                sub_ui_json = os.path.join(ui_dir, sub, "ui_track.json")
                sub_track_dir = os.path.join(track_dir, sub)
                if os.path.isfile(sub_ui_json) and os.path.isdir(sub_track_dir):
                    if sub not in layouts:
                        layouts.append(sub)
        except OSError:
            pass

    try:
        for sub in sorted(os.listdir(track_dir)):
            if sub in layouts or sub.lower() in _NON_LAYOUT_DIRS:
                continue
            sub_dir = os.path.join(track_dir, sub)
            if not os.path.isdir(sub_dir):
                continue
            if os.path.isdir(os.path.join(sub_dir, "ai")) or os.path.isdir(os.path.join(sub_dir, "data")):
                layouts.append(sub)
    except OSError:
        pass

    return layouts


def resolve_track_layout(
    content_folder: str,
    track_id: str,
    layout_id: str | None = None,
    *,
    prefer_ai: bool = False,
) -> str | None:
    """Resolve the effective track layout folder name for a track on disk."""
    cleaned_layout = (layout_id or "").strip() or None
    tracks_dir = _resolve_tracks_dir(content_folder)
    if not tracks_dir:
        return cleaned_layout or DEFAULT_TRACK_LAYOUTS.get(track_id)

    track_dir = os.path.join(tracks_dir, track_id)
    if not os.path.isdir(track_dir):
        return cleaned_layout or DEFAULT_TRACK_LAYOUTS.get(track_id)

    if cleaned_layout and os.path.isdir(os.path.join(track_dir, cleaned_layout)):
        return cleaned_layout

    layouts = _discover_track_layouts(track_dir)
    if not layouts:
        return None

    default_layout = DEFAULT_TRACK_LAYOUTS.get(track_id)
    if default_layout and (default_layout in layouts or os.path.isdir(os.path.join(track_dir, default_layout))):
        default_dir = os.path.join(track_dir, default_layout)
        if not prefer_ai or _has_valid_spline_in_dir(default_dir, track_id):
            return default_layout
        any_other_valid_ai = any(
            _has_valid_spline_in_dir(os.path.join(track_dir, lay), track_id) for lay in layouts
        )
        if not any_other_valid_ai:
            if _has_spline_in_dir(default_dir):
                return default_layout
            any_other_ai = any(_has_spline_in_dir(os.path.join(track_dir, lay)) for lay in layouts)
            if not any_other_ai:
                return default_layout

    if prefer_ai:
        for lay in layouts:
            if not _is_non_race_layout(lay) and _has_valid_spline_in_dir(os.path.join(track_dir, lay), track_id):
                return lay
        for lay in layouts:
            if _has_valid_spline_in_dir(os.path.join(track_dir, lay), track_id):
                return lay
        for lay in layouts:
            if not _is_non_race_layout(lay) and _has_spline_in_dir(os.path.join(track_dir, lay)):
                return lay
        for lay in layouts:
            if _has_spline_in_dir(os.path.join(track_dir, lay)):
                return lay

    for lay in layouts:
        if not _is_non_race_layout(lay):
            return lay
    return layouts[0]


def check_track_ai_support(
    content_folder: str, track_id: str, layout_id: str | None = None
) -> dict[str, object]:
    """Check whether a track (and optional layout) contains AI spline files."""
    explicit_layout = (layout_id or "").strip() or None
    effective_layout = resolve_track_layout(
        content_folder,
        track_id,
        explicit_layout,
        prefer_ai=(explicit_layout is None),
    )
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
            "ai_spline_valid": fallback_ai,
            "ai_spline_mismatch": None,
            "ai_spline_mismatch_file": None,
            "ai_spline_error": (
                None
                if fallback_ai
                else f"Track '{track_id}' has no AI spline (fast_lane.ai / fast_lane.aip)."
            ),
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
            "ai_spline_valid": False,
            "ai_spline_mismatch": None,
            "ai_spline_mismatch_file": None,
            "ai_spline_error": f"Track '{track_id}' directory not found.",
        }

    inspect_dirs: list[str] = []
    if effective_layout:
        layout_dir = os.path.join(track_dir, effective_layout)
        if os.path.isdir(layout_dir):
            inspect_dirs.append(layout_dir)
        if not _has_spline_in_dir(layout_dir) and _has_spline_in_dir(track_dir):
            inspect_dirs.append(track_dir)
    else:
        inspect_dirs.append(track_dir)

    ai_files: list[str] = []
    mismatch_file: str | None = None
    mismatch_track: str | None = None
    for d in inspect_dirs:
        for rel in _inspect_dir_ai_files(d):
            if rel not in ai_files:
                ai_files.append(rel)
        if mismatch_track is None:
            m_file, m_track = _inspect_dir_aip_mismatch(d, track_id)
            if m_track is not None:
                mismatch_file, mismatch_track = m_file, m_track

    has_ai_spline = any(_is_spline_filename(f) for f in ai_files)
    basenames = {os.path.basename(f).lower() for f in ai_files}
    has_pit_lane = "pit_lane.ai" in basenames
    ai_spline_valid = bool(has_ai_spline and mismatch_track is None)
    if mismatch_track is not None:
        ai_spline_error: str | None = (
            f"Mismatched AI spline ({mismatch_file}): spline is for track '{mismatch_track}', not '{track_id}'."
        )
    elif not has_ai_spline:
        ai_spline_error = (
            f"Track '{track_id}{'/' + effective_layout if effective_layout else ''}' has no AI spline "
            "(fast_lane.ai / fast_lane.aip)."
        )
    else:
        ai_spline_error = None

    return {
        "track_id": track_id,
        "layout_id": effective_layout,
        "has_ai_spline": has_ai_spline,
        "has_pit_lane": has_pit_lane,
        "ai_files": ai_files,
        "tracks_dir_found": True,
        "ai_spline_valid": ai_spline_valid,
        "ai_spline_mismatch": mismatch_track,
        "ai_spline_mismatch_file": mismatch_file,
        "ai_spline_error": ai_spline_error,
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
            ScannedTrack(id="monza", name="Monza", has_ai_spline=True, ai_spline_valid=True),
            ScannedTrack(id="spa", name="Spa Francorchamps", has_ai_spline=True, ai_spline_valid=True),
            ScannedTrack(id="nurburgring", name="Nürburgring", has_ai_spline=True, ai_spline_valid=True),
            ScannedTrack(id="silverstone", name="Silverstone", has_ai_spline=True, ai_spline_valid=True),
            ScannedTrack(id="imola", name="Imola", has_ai_spline=True, ai_spline_valid=True),
            ScannedTrack(id="mugello", name="Mugello", has_ai_spline=True, ai_spline_valid=True),
            ScannedTrack(id="brands_hatch", name="Brands Hatch", has_ai_spline=True, ai_spline_valid=True),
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
            base_has_ai = _has_spline_in_dir(track_path)
            _, base_mismatch = _inspect_dir_aip_mismatch(track_path, entry)
            base_ai_valid = base_has_ai and base_mismatch is None
            all_ai_files = list(base_ai_files)

            # Scan for track config variants inside the ui/ directory
            ui_dir = os.path.join(track_path, "ui")
            any_layout_has_ai = False
            any_layout_ai_valid = False
            first_layout_mismatch: str | None = None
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
                            layout_has_own_ai = _has_spline_in_dir(layout_dir)
                            layout_has_ai = layout_has_own_ai or base_has_ai
                            if layout_has_own_ai:
                                _, layout_mismatch = _inspect_dir_aip_mismatch(layout_dir, entry)
                                layout_ai_valid = layout_mismatch is None
                            else:
                                layout_mismatch = base_mismatch if base_has_ai else None
                                layout_ai_valid = base_ai_valid
                            for rel in layout_ai_files:
                                prefixed = f"{sub}/{rel}"
                                if prefixed not in all_ai_files:
                                    all_ai_files.append(prefixed)
                        else:
                            layout_has_ai = base_has_ai
                            layout_mismatch = base_mismatch if base_has_ai else None
                            layout_ai_valid = base_ai_valid

                        if layout_has_ai:
                            any_layout_has_ai = True
                        if layout_ai_valid:
                            any_layout_ai_valid = True
                        if layout_mismatch and first_layout_mismatch is None:
                            first_layout_mismatch = layout_mismatch
                        layouts.append({
                            "id": sub,
                            "name": layout_name,
                            "has_ai_spline": layout_has_ai,
                            "ai_spline_valid": layout_ai_valid,
                            "ai_spline_mismatch": layout_mismatch,
                        })

            track_ai_valid = base_ai_valid or any_layout_ai_valid
            track_mismatch = None if track_ai_valid else (base_mismatch or first_layout_mismatch)
            tracks.append(
                ScannedTrack(
                    id=entry,
                    name=name,
                    layouts=layouts,
                    has_ai_spline=base_has_ai or any_layout_has_ai,
                    ai_files=all_ai_files,
                    ai_spline_valid=track_ai_valid,
                    ai_spline_mismatch=track_mismatch,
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
