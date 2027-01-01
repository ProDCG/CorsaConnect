from __future__ import annotations

import os
import socket

from shared.constants import DEFAULT_PP_FILTER, FALLBACK_PP_FILTER

def get_local_ip() -> str:
    """Best-effort local IP discovery, including when offline.
    Prioritizes the 192.168.10.x subnet for the isolated ethernet network.
    """
    # 1. First, check if there's a local interface on the 192.168.10.x subnet
    try:
        hostname = socket.gethostname()
        for ip in socket.gethostbyname_ex(hostname)[2]:
            if ip.startswith("192.168.10."):
                return ip
    except Exception:
        pass

    # 2. Fall back to standard route detection
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            # Try a public IP first (works if default route exists)
            s.connect(("8.8.8.8", 80))
            return str(s.getsockname()[0])
        except Exception:
            pass

        try:
            # Try local broadcast - this often works offline to find the primary interface
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.connect(("<broadcast>", 0))
            return str(s.getsockname()[0])
        except Exception:
            pass

        # Try some common private network gateways as a fallback
        for ip in ["192.168.10.1", "192.168.1.1", "10.0.0.1", "172.16.0.1", "192.168.0.1", "192.168.9.1"]:
            try:
                s.connect((ip, 80))
                return str(s.getsockname()[0])
            except Exception:
                pass
        s.close()
    except Exception:
        pass

    # Fallback to hostname resolution
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass

    return "127.0.0.1"


def resolve_pp_filter(
    ac_folder: str | None,
    preferred: str = DEFAULT_PP_FILTER,
    fallback: str = FALLBACK_PP_FILTER,
) -> str:
    """Resolve the active Assetto Corsa PP filter stem from system/cfg/ppfilters.

    Rules:
    1. Return preferred if ac_folder is missing, ppfilters dir does not exist,
       or ppfilters dir contains no .ini files.
    2. Return the exact on-disk stem for a case-insensitive exact match.
    3. Return the best prefix match (preferring variants containing "pure",
       then shortest stem, then lexicographical order).
    4. Fall back to the exact on-disk stem for fallback if present.
    5. Otherwise return preferred.
    """
    preferred = (preferred or DEFAULT_PP_FILTER).strip()
    fallback = (fallback or FALLBACK_PP_FILTER).strip()
    if not ac_folder:
        return preferred

    ppfilters_dir = os.path.join(ac_folder, "system", "cfg", "ppfilters")
    if not os.path.isdir(ppfilters_dir):
        return preferred

    try:
        entries = os.listdir(ppfilters_dir)
    except OSError:
        return preferred

    stems: list[str] = []
    for entry in entries:
        if not entry.lower().endswith(".ini"):
            continue
        if os.path.isfile(os.path.join(ppfilters_dir, entry)):
            stems.append(entry[:-4])

    if not stems:
        return preferred

    pref_lower = preferred.lower()
    for stem in stems:
        if stem.lower() == pref_lower:
            return stem

    prefix_matches = [stem for stem in stems if stem.lower().startswith(pref_lower)]
    if prefix_matches:
        return sorted(
            prefix_matches,
            key=lambda s: (0 if "pure" in s.lower() else 1, len(s), s.lower()),
        )[0]

    fallback_lower = fallback.lower()
    for stem in stems:
        if stem.lower() == fallback_lower:
            return stem

    return preferred


def sun_angle_to_seconds(angle: float) -> int:
    """Convert Assetto Corsa / AssettoServer SUN_ANGLE to seconds past midnight (0..86399).

    Official Assetto Corsa / AssettoServer formula:
        SUN_ANGLE = 16 * (hours - 13)
        seconds   = (46800 + (SUN_ANGLE / 16) * 3600) % 86400

    Examples:
        -112 -> 06:00 (21600s)   -16 -> 12:00 (43200s)   0   -> 13:00 (46800s)
         32  -> 15:00 (54000s)    88 -> 18:30 (66600s)   152 -> 22:30 (81000s)
        176  -> 00:00 (0s)
    """
    seconds = int(round(46800.0 + (float(angle) / 16.0) * 3600.0)) % 86400
    return max(0, min(86399, seconds))
