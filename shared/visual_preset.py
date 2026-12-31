"""Bundle, parse, merge, and apply Assetto Corsa visual presets (.cmpreset)."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from shared.constants import DEFAULT_PP_FILTER, FALLBACK_PP_FILTER
from shared.utils import resolve_pp_filter

logger = logging.getLogger("ridge.visual_preset")

DEFAULT_VISUAL_PRESET_NAME: str = "Imagined_Visuals_(Ultra).cmpreset"
DEFAULT_VISUAL_PRESET_PATH: Path = (
    Path(__file__).resolve().parent / "presets" / DEFAULT_VISUAL_PRESET_NAME
)

_PRESET_DATA_KEYS: tuple[str, ...] = ("VideoData", "GraphicsData", "OculusData")

# Preserve per-rig hardware/display layout keys when already configured in video.ini
# while enforcing every visual quality setting from the preset.
PRESERVED_VIDEO_KEYS: dict[str, set[str]] = {
    "VIDEO": {"WIDTH", "HEIGHT", "REFRESH", "INDEX", "FULLSCREEN"},
    "REFRESH": {"VALUE"},
    "CAMERA": {"MODE"},
}


def load_visual_preset(
    preset_path: str | os.PathLike[str] | None = None,
    preset_data: dict[str, object] | None = None,
) -> dict[str, str]:
    """Load and validate preset INI payloads (VideoData / GraphicsData / OculusData)."""
    raw: dict[str, object]
    if preset_data is not None:
        raw = preset_data
    else:
        path = Path(preset_path) if preset_path is not None else DEFAULT_VISUAL_PRESET_PATH
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                loaded = json.load(f)
        except Exception as exc:
            logger.warning("Could not load visual preset from %s: %s", path, exc)
            return {}
        if not isinstance(loaded, dict):
            logger.warning("Visual preset at %s is not a JSON object", path)
            return {}
        raw = loaded

    result: dict[str, str] = {}
    for key in _PRESET_DATA_KEYS:
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            result[key] = val
    return result


def parse_ini_sections(ini_text: str) -> dict[str, dict[str, str]]:
    """Parse INI text into uppercase section -> uppercase key -> exact value."""
    sections: dict[str, dict[str, str]] = {}
    current_section = ""
    for line in ini_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(";") or stripped.startswith("#"):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            current_section = stripped[1:-1].strip().upper()
            if current_section and current_section not in sections:
                sections[current_section] = {}
            continue
        if current_section and "=" in stripped:
            key, val = stripped.split("=", 1)
            norm_key = key.strip().upper()
            if norm_key:
                sections[current_section][norm_key] = val.strip()
    return sections


def _resolve_ac_cfg_dir(documents_dir: str | None = None) -> str:
    """Resolve Documents/Assetto Corsa/cfg matching launcher conventions."""
    if documents_dir:
        return os.path.join(documents_dir, "Assetto Corsa", "cfg")
    user_profile = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    documents = os.path.join(user_profile, "Documents")
    onedrive_docs = os.path.join(user_profile, "OneDrive", "Documents")
    if (
        not os.path.exists(os.path.join(documents, "Assetto Corsa"))
        and os.path.exists(onedrive_docs)
    ):
        documents = onedrive_docs
    return os.path.join(documents, "Assetto Corsa", "cfg")


def merge_ini_file(
    ini_path: str,
    updates: dict[str, dict[str, str]],
    preserve_existing: dict[str, set[str]] | None = None,
    create_if_missing: bool = False,
) -> bool:
    """Perform a section-aware merge of updates into an INI file."""
    if not updates:
        return False

    norm_updates: dict[str, dict[str, str]] = {
        sec.strip().upper(): {k.strip().upper(): v for k, v in kvs.items()}
        for sec, kvs in updates.items()
        if sec.strip() and kvs
    }
    if not norm_updates:
        return False

    preserve = {
        sec.strip().upper(): {k.strip().upper() for k in keys}
        for sec, keys in (preserve_existing or {}).items()
    }

    if not os.path.exists(ini_path):
        if not create_if_missing:
            return False
        lines_out: list[str] = []
        for idx, (sec, kvs) in enumerate(norm_updates.items()):
            if idx > 0:
                lines_out.append("\n")
            lines_out.append(f"[{sec}]\n")
            for k, v in kvs.items():
                lines_out.append(f"{k}={v}\n")
        os.makedirs(os.path.dirname(ini_path) or ".", exist_ok=True)
        with open(ini_path, "w", encoding="utf-8") as f:
            f.writelines(lines_out)
        return True

    with open(ini_path, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()

    new_lines: list[str] = []
    current_section = ""
    seen_sections: set[str] = set()
    written_keys: dict[str, set[str]] = {sec: set() for sec in norm_updates}

    def _ensure_trailing_newline() -> None:
        if new_lines and not new_lines[-1].endswith("\n"):
            new_lines[-1] += "\n"

    def _flush_section(sec: str) -> None:
        if sec not in norm_updates:
            return
        missing = [
            (k, v)
            for k, v in norm_updates[sec].items()
            if k not in written_keys[sec]
        ]
        if not missing:
            return
        _ensure_trailing_newline()
        for k, v in missing:
            new_lines.append(f"{k}={v}\n")
            written_keys[sec].add(k)

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if current_section:
                _flush_section(current_section)
            current_section = stripped[1:-1].strip().upper()
            seen_sections.add(current_section)
            new_lines.append(line)
            continue

        if current_section in norm_updates and "=" in stripped and not stripped.startswith(";"):
            raw_key, raw_val = stripped.split("=", 1)
            norm_key = raw_key.strip().upper()
            if norm_key in norm_updates[current_section]:
                if (
                    norm_key in preserve.get(current_section, set())
                    and raw_val.strip() != ""
                ):
                    new_lines.append(line)
                else:
                    new_lines.append(f"{norm_key}={norm_updates[current_section][norm_key]}\n")
                written_keys[current_section].add(norm_key)
                continue

        new_lines.append(line)

    if current_section:
        _flush_section(current_section)

    for sec, kvs in norm_updates.items():
        if sec in seen_sections:
            continue
        _ensure_trailing_newline()
        if new_lines and new_lines[-1].strip():
            new_lines.append("\n")
        new_lines.append(f"[{sec}]\n")
        for k, v in kvs.items():
            new_lines.append(f"{k}={v}\n")

    with open(ini_path, "w", encoding="utf-8") as f:
        f.writelines(new_lines)
    return True


def apply_visual_preset(
    ac_dir: str | None = None,
    documents_dir: str | None = None,
    preset_path: str | os.PathLike[str] | None = None,
    preset_data: dict[str, object] | None = None,
    pp_filter_override: str | None = None,
    preserve_display_settings: bool = True,
) -> dict[str, object]:
    """Merge VideoData, GraphicsData, and OculusData from a .cmpreset onto a rig."""
    preset = load_visual_preset(preset_path=preset_path, preset_data=preset_data)
    cfg_dir = _resolve_ac_cfg_dir(documents_dir=documents_dir)

    video_ok = False
    graphics_ok = False
    oculus_ok = False
    active_filter = (pp_filter_override or DEFAULT_PP_FILTER).strip()

    if "VideoData" in preset:
        video_sections = parse_ini_sections(preset["VideoData"])
        pp_section = video_sections.setdefault("POST_PROCESS", {})
        preferred_filter = (
            pp_filter_override.strip()
            if pp_filter_override and pp_filter_override.strip()
            else pp_section.get("FILTER", DEFAULT_PP_FILTER).strip() or DEFAULT_PP_FILTER
        )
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
        pp_section["FILTER"] = active_filter

        video_ini = os.path.join(cfg_dir, "video.ini")
        if not os.path.exists(video_ini):
            logger.warning(
                "video.ini not found — skipping visual preset patch (%s, FILTER=%s)",
                DEFAULT_VISUAL_PRESET_NAME,
                active_filter,
            )
        else:
            try:
                video_ok = merge_ini_file(
                    video_ini,
                    video_sections,
                    preserve_existing=PRESERVED_VIDEO_KEYS if preserve_display_settings else None,
                    create_if_missing=False,
                )
            except Exception as exc:
                logger.warning("Could not patch video.ini with visual preset: %s", exc)
    else:
        active_filter = resolve_pp_filter(
            ac_dir,
            preferred=active_filter,
            fallback=FALLBACK_PP_FILTER,
        )

    if "GraphicsData" in preset and ac_dir:
        sys_cfg_dir = os.path.join(ac_dir, "system", "cfg")
        if os.path.isdir(sys_cfg_dir):
            graphics_sections = parse_ini_sections(preset["GraphicsData"])
            graphics_ini = os.path.join(sys_cfg_dir, "graphics.ini")
            try:
                graphics_ok = merge_ini_file(
                    graphics_ini,
                    graphics_sections,
                    create_if_missing=True,
                )
            except Exception as exc:
                logger.warning("Could not patch graphics.ini with visual preset: %s", exc)

    if "OculusData" in preset:
        oculus_ini = os.path.join(cfg_dir, "oculus.ini")
        if os.path.exists(oculus_ini):
            oculus_sections = parse_ini_sections(preset["OculusData"])
            try:
                oculus_ok = merge_ini_file(
                    oculus_ini,
                    oculus_sections,
                    create_if_missing=False,
                )
            except Exception as exc:
                logger.warning("Could not patch oculus.ini with visual preset: %s", exc)

    applied = bool(video_ok or graphics_ok or oculus_ok)
    if applied:
        logger.info(
            "Applied visual preset '%s' (FILTER=%s, video_ini=%s, graphics_ini=%s, oculus_ini=%s)",
            DEFAULT_VISUAL_PRESET_NAME,
            active_filter,
            video_ok,
            graphics_ok,
            oculus_ok,
        )
    return {
        "applied": applied,
        "filter": active_filter,
        "video_ini": video_ok,
        "graphics_ini": graphics_ok,
        "oculus_ini": oculus_ok,
        "preset_name": DEFAULT_VISUAL_PRESET_NAME,
    }
