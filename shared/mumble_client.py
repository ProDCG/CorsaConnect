"""Helpers for locating, configuring, launching, and stopping the Mumble client.

Strictly targets the desktop Mumble client (``mumble.exe`` / ``mumble``) and
never touches the Mumble server (``mumble-server.exe`` / ``murmur.exe``).
"""

from __future__ import annotations

import glob
import hashlib
import logging
import os
import re
import shlex
import shutil
import socket
import sqlite3
import ssl
import subprocess
from typing import Any
from urllib.parse import quote

from shared.constants import MUMBLE_ADMIN_USER, MUMBLE_PORT, MUMBLE_ROOT_CHANNEL

logger = logging.getLogger("ridge.mumble.client")

IS_WINDOWS = os.name == "nt"
_CLIENT_PROCESS_NAMES = {"mumble.exe", "mumble"}
_INVALID_USERNAME_RE = re.compile(r"[\x00-\x1f\x7f@/:?#\[\]]+")


def sanitize_mumble_username(username: str | None) -> str:
    """Clean a Mumble display username, falling back to ``MUMBLE_ADMIN_USER``."""
    cleaned = _INVALID_USERNAME_RE.sub("", (username or "").strip()).strip()
    return cleaned or MUMBLE_ADMIN_USER


def build_mumble_url(
    username: str,
    host: str,
    port: int = MUMBLE_PORT,
    channel: str | None = None,
    root_channel: str = MUMBLE_ROOT_CHANNEL,
) -> str:
    """Build a ``mumble://`` deep link for auto-connecting to a channel."""
    clean_user = sanitize_mumble_username(username)
    encoded_user = quote(clean_user, safe="-_.")
    base = f"mumble://{encoded_user}@{host}:{int(port)}"

    clean_channel = (channel or "").strip().strip("/")
    clean_root = (root_channel or "").strip().strip("/")

    if not clean_channel:
        return base

    if clean_root and clean_channel.lower() == clean_root.lower():
        return f"{base}/{quote(clean_root, safe='')}"

    if clean_root:
        return f"{base}/{quote(clean_root, safe='')}/{quote(clean_channel, safe='')}"

    return f"{base}/{quote(clean_channel, safe='')}"


def _is_valid_client_exe(path: str | None) -> bool:
    """Return True if *path* points to a Mumble client binary, not the server."""
    if not path or not os.path.isfile(path):
        return False
    base = os.path.basename(path).lower()
    if "server" in base or "murmur" in base:
        return False
    return base in _CLIENT_PROCESS_NAMES


def _parse_windows_open_command(cmd: str) -> str | None:
    """Extract the executable path from a Windows URL handler command string."""
    text = (cmd or "").strip()
    if not text:
        return None
    if text.startswith('"'):
        end = text.find('"', 1)
        if end > 1:
            return text[1:end]
    try:
        parts = shlex.split(text, posix=False)
        if parts:
            return parts[0].strip('"')
    except ValueError:
        pass
    lower = text.lower()
    exe_idx = lower.find(".exe")
    if exe_idx > 0:
        return text[: exe_idx + 4].strip('"')
    return None


def find_mumble_client() -> str | None:
    """Locate the local Mumble desktop client executable if installed."""
    if IS_WINDOWS:
        local_appdata = os.environ.get("LOCALAPPDATA", "")
        candidates = [
            r"C:\Program Files\Mumble\client\mumble.exe",
            r"C:\Program Files\Mumble\mumble.exe",
            r"C:\Program Files (x86)\Mumble\client\mumble.exe",
            r"C:\Program Files (x86)\Mumble\mumble.exe",
        ]
        if local_appdata:
            candidates.append(os.path.join(local_appdata, "Mumble", "mumble.exe"))
            candidates.append(os.path.join(local_appdata, "Programs", "Mumble", "mumble.exe"))

        for path in candidates:
            if _is_valid_client_exe(path):
                logger.info("Found Mumble client at: %s", path)
                return path

        # Check registered mumble:// URL protocol handler in Windows Registry
        try:
            import winreg  # type: ignore[import-not-found]

            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"mumble\shell\open\command") as key:
                raw_cmd, _ = winreg.QueryValueEx(key, "")
                exe_path = _parse_windows_open_command(str(raw_cmd))
                if _is_valid_client_exe(exe_path):
                    logger.info("Found Mumble client via registry: %s", exe_path)
                    return exe_path
        except Exception:
            pass

        for name in ("mumble", "mumble.exe"):
            found = shutil.which(name)
            if _is_valid_client_exe(found):
                logger.info("Found Mumble client in PATH: %s", found)
                return found

        for pattern in (r"C:\Program Files*\Mumble*\**\mumble.exe",):
            matches = glob.glob(pattern, recursive=True)
            for match in matches:
                if _is_valid_client_exe(match):
                    logger.info("Found Mumble client via search: %s", match)
                    return match

        logger.warning("Mumble client not found in any standard location")
        return None

    found = shutil.which("mumble")
    if _is_valid_client_exe(found):
        return found
    return None


def is_mumble_client_running() -> bool:
    """Return True if a desktop Mumble client process is running."""
    try:
        import psutil  # type: ignore[import-not-found]

        for proc in psutil.process_iter(["name"]):
            try:
                pinfo = proc.info
                name = (
                    pinfo["name"]
                    if isinstance(pinfo, dict)
                    else getattr(pinfo, "name", "") or ""
                )
                if str(name).lower() in _CLIENT_PROCESS_NAMES:
                    return True
            except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):
                continue
        return False
    except ImportError:
        pass

    if IS_WINDOWS:
        try:
            out = subprocess.check_output(
                ["tasklist", "/FI", "IMAGENAME eq mumble.exe", "/NH"],
                text=True,
                timeout=3,
                stderr=subprocess.DEVNULL,
            )
            return "mumble.exe" in out.lower()
        except Exception:
            return False

    return False


def stop_mumble_client(proc: subprocess.Popen[Any] | None = None) -> bool:
    """Stop the spawned Mumble client and any remaining client processes.

    Matches only exact process names ``mumble.exe`` / ``mumble`` so the Mumble
    server (``mumble-server.exe`` / ``murmur.exe``) is never affected.
    """
    stopped_any = False

    if proc is not None:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                stopped_any = True
        except Exception as exc:
            logger.debug("Error stopping tracked Mumble client process: %s", exc)

    try:
        import psutil  # type: ignore[import-not-found]

        targets = []
        for p in psutil.process_iter(["name"]):
            try:
                pinfo = p.info
                name = (
                    pinfo["name"]
                    if isinstance(pinfo, dict)
                    else getattr(pinfo, "name", "") or ""
                )
                if str(name).lower() in _CLIENT_PROCESS_NAMES:
                    targets.append(p)
            except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):
                continue

        for p in targets:
            try:
                p.terminate()
                stopped_any = True
            except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):
                continue

        if targets:
            _gone, alive = psutil.wait_procs(targets, timeout=3)
            for p in alive:
                try:
                    p.kill()
                except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):
                    continue
        return stopped_any
    except ImportError:
        pass

    if IS_WINDOWS:
        try:
            res = subprocess.run(
                ["taskkill", "/IM", "mumble.exe"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if res.returncode == 0:
                stopped_any = True
        except Exception as exc:
            logger.debug("taskkill fallback for mumble.exe failed: %s", exc)

    return stopped_any


def trust_mumble_server_cert(
    host: str,
    port: int,
    extra_hosts: list[str] | None = None,
    db_path: str | None = None,
) -> bool:
    """Pre-trust the Mumble server certificate in the local client database.

    Stores the server certificate SHA-1 digest in ``mumble.sqlite`` for *host*
    and any *extra_hosts* so connecting avoids the certificate confirmation dialog.
    """
    resolved_db = db_path
    if not resolved_db:
        appdata = os.environ.get("APPDATA", "")
        if not appdata:
            logger.debug("No APPDATA — skipping Mumble cert pre-trust")
            return False
        resolved_db = os.path.join(appdata, "Mumble", "Mumble", "mumble.sqlite")

    try:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with socket.create_connection((host, int(port)), timeout=5) as raw_sock:
            with ctx.wrap_socket(raw_sock, server_hostname=host) as ssl_sock:
                der_cert = ssl_sock.getpeercert(binary_form=True)
                if not der_cert:
                    logger.warning("No certificate received from Mumble server %s:%d", host, port)
                    return False
                digest = hashlib.sha1(der_cert).hexdigest()
    except Exception as exc:
        logger.warning("Could not fetch Mumble server cert from %s:%d: %s", host, port, exc)
        return False

    hosts: list[str] = []
    for h in [host, *(extra_hosts or [])]:
        clean = (h or "").strip()
        if clean and clean not in hosts:
            hosts.append(clean)

    if not hosts:
        return False

    try:
        os.makedirs(os.path.dirname(resolved_db) or ".", exist_ok=True)
        conn = sqlite3.connect(resolved_db)
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS cert (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    hostname TEXT NOT NULL,
                    port INTEGER NOT NULL DEFAULT 64738,
                    digest TEXT NOT NULL
                )
                """
            )
            for h in hosts:
                cursor.execute(
                    "SELECT id FROM cert WHERE hostname = ? AND port = ?",
                    (h, int(port)),
                )
                if cursor.fetchone():
                    cursor.execute(
                        "UPDATE cert SET digest = ? WHERE hostname = ? AND port = ?",
                        (digest, h, int(port)),
                    )
                else:
                    cursor.execute(
                        "INSERT INTO cert (hostname, port, digest) VALUES (?, ?, ?)",
                        (h, int(port), digest),
                    )
            conn.commit()
        finally:
            conn.close()
        logger.info("Trusted Mumble cert for %s (port %d)", ", ".join(hosts), port)
        return True
    except Exception as exc:
        logger.warning("Could not write Mumble cert trust database: %s", exc)
        return False
