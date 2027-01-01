"""TCP command listener — receives commands from the orchestrator."""

from __future__ import annotations

import json
import logging
import socket
import threading
from typing import TYPE_CHECKING

from apps.sled.config import SledConfig

if TYPE_CHECKING:
    from apps.sled.agent import RigAgent

logger = logging.getLogger("ridge.command")


class CommandHandler:
    """Listens for incoming TCP commands and dispatches them to the agent."""

    def __init__(self, agent: RigAgent, config: SledConfig) -> None:
        self.agent = agent
        self.config = config
        self._thread: threading.Thread | None = None
        self._sync_lock = threading.Lock()
        self._sync_in_progress = False
        self._sync_thread: threading.Thread | None = None

    def start(self) -> None:
        """Launch the command listener in a daemon thread."""
        self._thread = threading.Thread(target=self._listen, daemon=True)
        self._thread.start()
        logger.info("Command listener started on port %d", self.config.command_port)

    def _listen(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("0.0.0.0", self.config.command_port))
        sock.listen(5)

        while True:
            conn, addr = sock.accept()
            with conn:
                buffer = b""
                while True:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    buffer += chunk
                    if b"\n" in chunk:
                        break
                if buffer:
                    try:
                        payload = json.loads(buffer.decode("utf-8").strip())
                        logger.info("Command received from %s: %s", addr[0], payload.get("action"))
                        self._dispatch(payload)
                    except Exception as e:
                        logger.error("Error parsing command: %s", e)

    def _run_sync_job(self, payload: dict[str, object], was_racing: bool) -> None:
        """Execute SYNC_MODS in a background thread so TCP commands stay responsive."""
        try:
            from apps.sled.launcher import sync_mods

            source_folder = str(payload.get("sync_source_path") or payload.get("content_folder") or self.config.admin_shared_folder)
            target_folder = str(payload.get("sync_target_path") or self.config.local_ac_folder)
            sync_cars = bool(payload.get("sync_cars", True))
            sync_tracks = bool(payload.get("sync_tracks", True))
            sync_csp = bool(payload.get("sync_csp", False))
            sync_weather = bool(payload.get("sync_weather", False))
            if sync_csp and was_racing:
                logger.info("Closing running Assetto Corsa before CSP sync so dwrite.dll is unlocked")
                self.agent.kill_race()
            ok = sync_mods(
                self.config,
                source_override=source_folder,
                target_override=target_folder,
                sync_cars=sync_cars,
                sync_tracks=sync_tracks,
                sync_csp=sync_csp,
                sync_weather=sync_weather,
            )
            sync_visual_preset = bool(payload.get("sync_visual_preset", sync_weather))
            if sync_visual_preset:
                from shared.visual_preset import apply_visual_preset

                raw_preset = payload.get("visual_preset")
                apply_visual_preset(
                    ac_dir=target_folder,
                    preset_data=raw_preset if isinstance(raw_preset, dict) else None,
                )
            logger.info("Mod sync complete (ok=%s)", ok)
        except Exception as e:
            logger.error("Sync failed: %s", e)
        finally:
            with self._sync_lock:
                self._sync_in_progress = False
                if self.agent.status == "syncing":
                    self.agent.status = "idle"

    def _dispatch(self, payload: dict[str, object]) -> None:
        """Route the command to the appropriate agent method."""
        action = str(payload.get("action", ""))

        if action == "LAUNCH_RACE":
            # Handle re-launch while already racing — kill first
            if self.agent.status == "racing":
                logger.info("LAUNCH_RACE received while racing — killing existing session first")
                self.agent.kill_race()
            self.agent.stop_kiosk()
            # Resolve car: payload (from orchestrator) > agent selection > None
            payload_car = payload.get("car")
            resolved_car = payload_car if (payload_car and str(payload_car) not in ("", "None")) else self.agent.selected_car
            logger.info("Car resolution: payload=%s, agent=%s, resolved=%s",
                         payload_car, self.agent.selected_car, resolved_car)
            params = {
                "car": resolved_car,
                "track": payload.get("track", "monza"),
                "track_layout": payload.get("track_layout") or "",
                "weather": payload.get("weather", "3_clear"),
                "practice_time": payload.get("practice_time", 0),
                "qualy_time": payload.get("qualy_time", 10),
                "race_laps": payload.get("race_laps", 10),
                "race_time": payload.get("race_time", 0),
                "allow_drs": payload.get("allow_drs", True),
                "use_server": payload.get("use_server", False),
                "server_ip": payload.get("server_ip") or self.config.orchestrator_ip,
                "server_port": payload.get("server_port", 9600),
                "server_http_port": payload.get("server_http_port", 8080),
                "server_name": payload.get("server_name", ""),
                "use_csp_extended": payload.get("use_csp_extended", False),
                "csp_features": payload.get("csp_features", []),
                "ai_count": payload.get("ai_count", 0),
                "ai_difficulty": payload.get("ai_difficulty", 80),
                "car_pool": payload.get("car_pool", []),
                "sun_angle": payload.get("sun_angle", -16),
                "time_mult": payload.get("time_mult", 1),
                "ambient_temp": payload.get("ambient_temp", 26),
                "track_grip": payload.get("track_grip", 100),
                "penalties_enabled": payload.get("penalties_enabled", False),
                "allow_wrong_way": payload.get("allow_wrong_way", False),
                "driver_name": payload.get("driver_name", ""),
                "visual_preset": payload.get("visual_preset"),
            }
            self.agent.launch_race(params)

        elif action == "KILL_RACE":
            self.agent.kill_race()

        elif action == "SETUP_MODE":
            logger.info("Entering setup mode (clearing selections)")
            self.agent.status = "setup"
            self.agent.selected_car = None
            with self.agent.file_lock:
                try:
                    with open("selected_car.json", "w") as f:
                        json.dump({"selected_car": None, "ready": False, "status": "setup"}, f)
                except Exception:
                    pass

        elif action == "SYNC_MODS":
            with self._sync_lock:
                if self._sync_in_progress:
                    logger.info("Sync already in progress — ignoring duplicate SYNC_MODS request")
                    return
                self._sync_in_progress = True
                was_racing = self.agent.status == "racing"
                self.agent.status = "syncing"
            logger.info("Syncing mods from admin share...")
            self._sync_thread = threading.Thread(
                target=self._run_sync_job,
                args=(dict(payload), was_racing),
                name="sled-sync",
                daemon=True,
            )
            self._sync_thread.start()

        elif action == "APPLY_VISUAL_PRESET":
            try:
                from shared.visual_preset import apply_visual_preset

                target_folder = str(payload.get("sync_target_path") or self.config.local_ac_folder)
                raw_preset = payload.get("visual_preset")
                res = apply_visual_preset(
                    ac_dir=target_folder,
                    preset_data=raw_preset if isinstance(raw_preset, dict) else None,
                )
                logger.info("Visual preset applied: %s", res)
            except Exception as e:
                logger.error("Applying visual preset failed: %s", e)

        elif action == "UPDATE":
            logger.info("Full update requested — stopping all, pulling, restarting...")
            # 1. Kill any active race
            self.agent.kill_race()
            import time
            time.sleep(1)

            # 2. Run the recovery/restart script
            import os
            import subprocess as _sp
            repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            if os.name == "nt":
                # Prefer RESTART.bat (comprehensive: kills all, pulls, restarts)
                # Fall back to UPDATE_RIG.bat if RESTART.bat is missing
                restart_bat = os.path.join(repo_root, "RESTART.bat")
                # Also check the Desktop shortcut target in case repo copy is stale
                desktop = os.path.join(os.environ.get("USERPROFILE", ""), "Desktop")
                desktop_bat = os.path.join(desktop, "Ridge Link.bat") if desktop else ""

                script = None
                if os.path.exists(restart_bat):
                    script = restart_bat
                elif desktop_bat and os.path.exists(desktop_bat):
                    script = desktop_bat
                    logger.info("Using Desktop fallback: %s", desktop_bat)
                else:
                    # Last resort: legacy UPDATE_RIG.bat
                    legacy = os.path.join(repo_root, "UPDATE_RIG.bat")
                    if os.path.exists(legacy):
                        script = legacy
                        logger.info("Using legacy UPDATE_RIG.bat")

                if script:
                    logger.info("Executing recovery script: %s", script)
                    # Start in a new console window — it will kill us and restart
                    _sp.Popen(
                        ["cmd", "/c", script],
                        cwd=repo_root,
                        creationflags=_sp.CREATE_NEW_CONSOLE,
                    )
                    # The script kills python.exe, so this process will die.
                    # Give it a moment, then force-exit just in case.
                    time.sleep(3)
                    os._exit(0)
                else:
                    logger.error("No restart/update script found in %s", repo_root)
            else:
                # Linux/dev mode: fetch and hard-sync origin/main (handles rollbacks/force-pushes)
                try:
                    fetch_res = _sp.run(["git", "fetch", "origin", "main"], cwd=repo_root, timeout=30)
                    if fetch_res.returncode == 0:
                        _sp.run(["git", "checkout", "-f", "-B", "main", "origin/main"], cwd=repo_root, timeout=30)
                        _sp.run(["git", "reset", "--hard", "origin/main"], cwd=repo_root, timeout=30)
                    logger.info("Git sync complete — restarting...")
                    os._exit(0)
                except Exception as e:
                    logger.error("Git sync failed: %s", e)

        elif action == "START_MUMBLE":
            logger.info("Mumble launch requested from orchestrator")
            self.agent.start_mumble()
        
        elif action == "SPECTATE_ACTION":
            sub_action = str(payload.get("spectate_action", ""))
            self.agent.spectate_action(sub_action)

        else:
            logger.warning("Unknown command action: %s", action)
