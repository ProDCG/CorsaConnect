"""Safe storage & cache cleanup utilities for CorsaConnect Admin and Rig PCs."""

from __future__ import annotations

import logging
import os
import re
import shutil
from pathlib import Path

logger = logging.getLogger("ridge.cleanup")

_ROTATED_LOG_RE = re.compile(r"\.log\.\d+$", re.IGNORECASE)
_CRASH_LOG_MAX_BYTES = 512 * 1024
_CRASH_LOG_KEEP_BYTES = 32 * 1024


def _file_size_safe(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _remove_file(path: Path) -> int:
    size = _file_size_safe(path)
    try:
        path.unlink()
        return size
    except OSError:
        return 0


def _remove_dir(path: Path) -> tuple[int, int]:
    """Delete a directory tree and return (files_removed, bytes_reclaimed)."""
    files = 0
    total_bytes = 0
    try:
        for root, _dirs, filenames in os.walk(path):
            for fname in filenames:
                fp = Path(root) / fname
                files += 1
                total_bytes += _file_size_safe(fp)
    except OSError:
        pass
    try:
        shutil.rmtree(path, ignore_errors=False)
        return files, total_bytes
    except OSError:
        shutil.rmtree(path, ignore_errors=True)
        return 0, 0


def _cleanup_repo_logs(repo_root: Path) -> tuple[int, int]:
    """Remove rotated backup logs (*.log.1, *.log.2, ...) and cap ridge_crash.log."""
    removed = 0
    reclaimed = 0

    for scan_dir in (repo_root, repo_root / "logs"):
        if not scan_dir.is_dir():
            continue
        try:
            entries = list(scan_dir.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_file():
                continue
            if _ROTATED_LOG_RE.search(entry.name):
                reclaimed += _remove_file(entry)
                removed += 1

    crash_log = repo_root / "ridge_crash.log"
    if crash_log.is_file():
        size = _file_size_safe(crash_log)
        if size > _CRASH_LOG_MAX_BYTES:
            try:
                raw = crash_log.read_bytes()
                crash_log.write_bytes(raw[-_CRASH_LOG_KEEP_BYTES:])
                reclaimed += max(0, size - _CRASH_LOG_KEEP_BYTES)
            except OSError:
                pass

    return removed, reclaimed


def _resolve_ac_docs_dir() -> Path | None:
    user_profile = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    docs = Path(user_profile) / "Documents" / "Assetto Corsa"
    onedrive = Path(user_profile) / "OneDrive" / "Documents" / "Assetto Corsa"
    if docs.is_dir():
        return docs
    if onedrive.is_dir():
        return onedrive
    return None


def cleanup_orchestrator_storage(
    repo_root: str | Path,
    active_group_ids: set[str] | None = None,
    servers_dir: str | Path | None = None,
) -> dict[str, int]:
    """Remove orphaned server directories, stale results/*.bak, and rotated logs."""
    root = Path(repo_root)
    srv_root = Path(servers_dir) if servers_dir is not None else (root / "data" / "servers")

    orphaned_servers_removed = 0
    files_removed = 0
    bytes_reclaimed = 0

    if srv_root.is_dir():
        try:
            children = list(srv_root.iterdir())
        except OSError:
            children = []
        for child in children:
            if not child.is_dir():
                continue
            if active_group_ids is not None and child.name not in active_group_ids:
                f_cnt, b_cnt = _remove_dir(child)
                if not child.exists():
                    orphaned_servers_removed += 1
                    files_removed += f_cnt
                    bytes_reclaimed += b_cnt
                continue

            # Clean stale results/ files and *.bak files inside active server dirs
            results_dir = child / "results"
            if results_dir.is_dir():
                try:
                    for item in results_dir.iterdir():
                        if item.is_file():
                            bytes_reclaimed += _remove_file(item)
                            files_removed += 1
                except OSError:
                    pass
            try:
                for item in child.rglob("*.bak"):
                    if item.is_file():
                        bytes_reclaimed += _remove_file(item)
                        files_removed += 1
            except OSError:
                pass

    log_files, log_bytes = _cleanup_repo_logs(root)
    files_removed += log_files
    bytes_reclaimed += log_bytes

    summary = {
        "orphaned_servers_removed": orphaned_servers_removed,
        "files_removed": files_removed,
        "bytes_reclaimed": bytes_reclaimed,
    }
    if orphaned_servers_removed or files_removed or bytes_reclaimed:
        logger.info(
            "Orchestrator storage cleanup: %d orphaned server(s), %d file(s) removed (%.1f MB reclaimed)",
            orphaned_servers_removed,
            files_removed,
            bytes_reclaimed / (1024 * 1024),
        )
    return summary


def cleanup_rig_storage(
    repo_root: str | Path,
    ac_docs_dir: str | Path | None = None,
) -> dict[str, int]:
    """Safely prune temporary AC logs/replays/out files and stale rig-side server/log clutter.

    Never touches active cfg/*.ini files or extension/ settings.
    """
    root = Path(repo_root)
    ac_docs = Path(ac_docs_dir) if ac_docs_dir is not None else _resolve_ac_docs_dir()

    files_removed = 0
    dirs_removed = 0
    bytes_reclaimed = 0

    if ac_docs is not None and ac_docs.is_dir():
        # 1) AC logs/ (*.log, *.txt, *.dmp)
        logs_dir = ac_docs / "logs"
        if logs_dir.is_dir():
            try:
                for item in logs_dir.iterdir():
                    if item.is_file() and item.suffix.lower() in (".log", ".txt", ".dmp"):
                        bytes_reclaimed += _remove_file(item)
                        files_removed += 1
            except OSError:
                pass

        # 2) AC out/ (old race_out*.json dumps)
        out_dir = ac_docs / "out"
        if out_dir.is_dir():
            try:
                for item in out_dir.iterdir():
                    if item.is_file():
                        bytes_reclaimed += _remove_file(item)
                        files_removed += 1
            except OSError:
                pass

        # 3) AC replay/temp/ and replay/cr (never touches user-saved replays elsewhere)
        temp_replay_dir = ac_docs / "replay" / "temp"
        if temp_replay_dir.is_dir():
            try:
                for item in temp_replay_dir.iterdir():
                    if item.is_file():
                        bytes_reclaimed += _remove_file(item)
                        files_removed += 1
                    elif item.is_dir():
                        fc, bc = _remove_dir(item)
                        if not item.exists():
                            dirs_removed += 1
                            files_removed += fc
                            bytes_reclaimed += bc
            except OSError:
                pass

        cr_replay = ac_docs / "replay" / "cr"
        if cr_replay.is_file():
            bytes_reclaimed += _remove_file(cr_replay)
            files_removed += 1
        elif cr_replay.is_dir():
            fc, bc = _remove_dir(cr_replay)
            if not cr_replay.exists():
                dirs_removed += 1
                files_removed += fc
                bytes_reclaimed += bc

        # 4) Only *.bak / *.tmp inside cfg/ — never active *.ini configs
        cfg_dir = ac_docs / "cfg"
        if cfg_dir.is_dir():
            try:
                for item in cfg_dir.iterdir():
                    if item.is_file() and item.suffix.lower() in (".bak", ".tmp"):
                        bytes_reclaimed += _remove_file(item)
                        files_removed += 1
            except OSError:
                pass

    # 5) Remove any stray data/servers/ directory on rigs (rigs never host dedicated servers)
    rig_servers = root / "data" / "servers"
    if rig_servers.is_dir():
        fc, bc = _remove_dir(rig_servers)
        if not rig_servers.exists():
            dirs_removed += 1
            files_removed += fc
            bytes_reclaimed += bc

    # 6) Rotated backup logs & oversized ridge_crash.log
    log_files, log_bytes = _cleanup_repo_logs(root)
    files_removed += log_files
    bytes_reclaimed += log_bytes

    summary = {
        "files_removed": files_removed,
        "dirs_removed": dirs_removed,
        "bytes_reclaimed": bytes_reclaimed,
    }
    if files_removed or dirs_removed or bytes_reclaimed:
        logger.info(
            "Rig storage cleanup: %d file(s), %d dir(s) removed (%.1f MB reclaimed)",
            files_removed,
            dirs_removed,
            bytes_reclaimed / (1024 * 1024),
        )
    return summary
