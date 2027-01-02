"""Unit tests for the AssettoServer port components (stdlib unittest)."""

from __future__ import annotations

import logging
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from apps.orchestrator.services.acserver import (
    ACServerManager,
    get_assettoserver_status,
)
from apps.orchestrator.services.content_scanner import check_track_ai_support, scan_tracks
from apps.orchestrator.services.udp_plugin import (
    ACSP_ADMIN_COMMAND,
    ACSP_BROADCAST_CHAT,
    ACSP_CE_COLLISION_WITH_CAR,
    ACSP_CLIENT_EVENT,
    ACSP_LAP_COMPLETED,
    ACSP_NEW_CONNECTION,
    ACServerUDPBridge,
    encode_admin_command,
    encode_broadcast_chat,
    encode_utf32_string,
    read_uint8,
    read_utf32_string,
)
from shared.logging_config import QuietPollingFilter


def _encode_ascii(text: str) -> bytes:
    raw = text.encode("ascii", errors="replace")[:255]
    return bytes([len(raw)]) + raw


class TestExtraCfgGeneration(unittest.TestCase):
    def setUp(self) -> None:
        self.state = MagicMock()
        self.state.settings.content_folder = "/tmp/ac"
        self.manager = ACServerManager(state=self.state, ac_server_path="")

    def test_race_mode_extra_cfg_yml(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            yml = self.manager._write_extra_cfg_yml(
                tmpdir,
                ai_mode="race",
                ai_count=6,
                ai_difficulty=75,
                weather_fx_enabled=True,
                rain_grip_reduction=0.15,
                dynamic_weather=False,
                write_to_disk=True,
            )
            self.assertIn("EnableAi: true", yml)
            self.assertIn("MaxAiTargetCount: 6", yml)
            self.assertIn("CorneringSpeedFactor:", yml)
            self.assertIn("TwoWayTraffic: false", yml)
            self.assertIn("EnableWeatherFx: true", yml)
            self.assertIn("MinimumCSPVersion: 1937", yml)
            for forbidden in (
                "RainTrackGripReductionPercent",
                "Aggression",
                "Consistency",
                "MinRacingSkill",
                "MaxRacingSkill",
                "RandomWeatherPlugin",
            ):
                self.assertNotIn(forbidden, yml)
            self.assertNotIn("\t", yml)
            self.assertTrue((Path(tmpdir) / "cfg" / "extra_cfg.yml").is_file())
            self.assertFalse((Path(tmpdir) / "cfg" / "plugin_random_weather_cfg.yml").exists())

    def test_traffic_mode_and_dynamic_weather_yml(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            yml = self.manager._write_extra_cfg_yml(
                tmpdir,
                ai_mode="traffic",
                ai_count=18,
                ai_difficulty=80,
                traffic_density=12,
                traffic_max_speed_kph=130,
                traffic_aggression=0.65,
                traffic_two_way=True,
                weather_fx_enabled=True,
                rain_grip_reduction=0.25,
                dynamic_weather=True,
                weather_transition_sec=240,
                write_to_disk=True,
            )
            self.assertIn("EnableAi: true", yml)
            self.assertIn("MaxAiTargetCount: 18", yml)
            self.assertIn("AiPerPlayerTargetCount: 12", yml)
            self.assertIn("MaxSpeedKph: 130", yml)
            self.assertIn("TwoWayTraffic: true", yml)
            self.assertIn("MinimumCSPVersion: 1937", yml)
            self.assertIn("EnablePlugins:\n  - RandomWeatherPlugin", yml)
            for forbidden in (
                "RainTrackGripReductionPercent",
                "Aggression",
                "Consistency",
                "MinRacingSkill",
                "MaxRacingSkill",
            ):
                self.assertNotIn(forbidden, yml)

            rw_path = Path(tmpdir) / "cfg" / "plugin_random_weather_cfg.yml"
            self.assertTrue(rw_path.is_file())
            rw_text = rw_path.read_text(encoding="utf-8")
            self.assertIn("MinTransitionDurationSeconds: 240", rw_text)
            self.assertIn("MaxTransitionDurationSeconds: 480", rw_text)

            # Disabling dynamic weather cleans up plugin_random_weather_cfg.yml
            self.manager._write_extra_cfg_yml(
                tmpdir,
                ai_mode="traffic",
                ai_count=18,
                dynamic_weather=False,
                write_to_disk=True,
            )
            self.assertFalse(rw_path.exists())

    def test_race_ai_difficulty_scaling(self) -> None:
        def _parse_ai_params(yml_text: str) -> dict[str, float]:
            params: dict[str, float] = {}
            in_block = False
            for line in yml_text.splitlines():
                if line.strip() == "AiParams:":
                    in_block = True
                    continue
                if in_block:
                    if not line.startswith("  "):
                        break
                    key, raw_val = line.strip().split(":", 1)
                    raw_val = raw_val.strip()
                    if raw_val not in ("true", "false"):
                        params[key] = float(raw_val)
            return params

        with tempfile.TemporaryDirectory() as tmpdir:
            rookie_yml = self.manager._write_extra_cfg_yml(
                tmpdir, ai_mode="race", ai_count=6, ai_difficulty=0, write_to_disk=False
            )
            medium_yml = self.manager._write_extra_cfg_yml(
                tmpdir, ai_mode="race", ai_count=6, ai_difficulty=60, write_to_disk=False
            )
            pro_yml = self.manager._write_extra_cfg_yml(
                tmpdir, ai_mode="race", ai_count=6, ai_difficulty=100, write_to_disk=False
            )

        for yml in (rookie_yml, medium_yml, pro_yml):
            for forbidden in (
                "RainTrackGripReductionPercent",
                "Aggression",
                "Consistency",
                "MinRacingSkill",
                "MaxRacingSkill",
            ):
                self.assertNotIn(forbidden, yml)

        r = _parse_ai_params(rookie_yml)
        m = _parse_ai_params(medium_yml)
        p = _parse_ai_params(pro_yml)

        self.assertEqual(r["MaxSpeedKph"], 110.0)
        self.assertEqual(m["MaxSpeedKph"], 236.0)
        self.assertEqual(p["MaxSpeedKph"], 320.0)
        self.assertLess(r["DefaultAcceleration"], m["DefaultAcceleration"])
        self.assertLess(m["DefaultAcceleration"], p["DefaultAcceleration"])
        self.assertEqual(r["DefaultAcceleration"], 2.5)
        self.assertEqual(m["DefaultAcceleration"], 7.0)
        self.assertEqual(p["DefaultAcceleration"], 10.0)
        self.assertEqual(r["DefaultDeceleration"], 6.0)
        self.assertEqual(m["DefaultDeceleration"], 13.2)
        self.assertEqual(p["DefaultDeceleration"], 18.0)
        self.assertEqual(r["CorneringSpeedFactor"], 0.65)
        self.assertEqual(m["CorneringSpeedFactor"], 1.07)
        self.assertEqual(p["CorneringSpeedFactor"], 1.35)
        self.assertEqual(r["CorneringBrakeDistanceFactor"], 3.0)
        self.assertEqual(m["CorneringBrakeDistanceFactor"], 1.86)
        self.assertEqual(p["CorneringBrakeDistanceFactor"], 1.1)
        self.assertEqual(r["CorneringBrakeForceFactor"], 0.55)
        self.assertEqual(m["CorneringBrakeForceFactor"], 0.82)
        self.assertEqual(p["CorneringBrakeForceFactor"], 1.0)
        self.assertGreater(r["MaxSpeedVariationPercent"], p["MaxSpeedVariationPercent"])
        self.assertGreater(r["MinAiSafetyDistanceMeters"], p["MinAiSafetyDistanceMeters"])
        self.assertGreater(r["MaxAiSafetyDistanceMeters"], p["MaxAiSafetyDistanceMeters"])

    def test_traffic_aggression_scaling(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            calm_yml = self.manager._write_extra_cfg_yml(
                tmpdir,
                ai_mode="traffic",
                ai_count=15,
                traffic_density=10,
                traffic_max_speed_kph=120,
                traffic_aggression=0.0,
                write_to_disk=False,
            )
            wild_yml = self.manager._write_extra_cfg_yml(
                tmpdir,
                ai_mode="traffic",
                ai_count=15,
                traffic_density=10,
                traffic_max_speed_kph=120,
                traffic_aggression=1.0,
                write_to_disk=False,
            )

        for yml in (calm_yml, wild_yml):
            for forbidden in (
                "RainTrackGripReductionPercent",
                "Aggression",
                "Consistency",
                "MinRacingSkill",
                "MaxRacingSkill",
            ):
                self.assertNotIn(forbidden, yml)

        self.assertIn("RightLaneOffsetKph: 10", calm_yml)
        self.assertIn("RightLaneOffsetKph: 25", wild_yml)
        self.assertIn("DefaultAcceleration: 2.0", calm_yml)
        self.assertIn("DefaultAcceleration: 5.0", wild_yml)
        self.assertIn("CorneringSpeedFactor: 0.75", calm_yml)
        self.assertIn("CorneringSpeedFactor: 1.05", wild_yml)
        self.assertIn("MinAiSafetyDistanceMeters: 20", calm_yml)
        self.assertIn("MinAiSafetyDistanceMeters: 8", wild_yml)
        self.assertIn("MaxAiSafetyDistanceMeters: 55", calm_yml)
        self.assertIn("MaxAiSafetyDistanceMeters: 25", wild_yml)


class TestServerCfgAndEntryList(unittest.TestCase):
    def setUp(self) -> None:
        self.state = MagicMock()
        self.state.settings.content_folder = "/tmp/ac"
        self.state.settings.enable_csp = True
        self.state.settings.udp_plugin_base_port = 11000
        self.state.get_rig.return_value = {
            "selected_car": "ks_porsche_911_gt3_r_2016",
            "driver_name": "Alice",
        }
        self.manager = ACServerManager(state=self.state, ac_server_path="")

    def test_entry_list_assettoserver_vs_kunos(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ai_ids = self.manager._write_entry_list(
                tmpdir,
                rig_ids=["rig-1"],
                cars=["ks_porsche_911_gt3_r_2016"],
                ai_count=2,
                ai_difficulty=80,
                total_slots=4,
                is_assettoserver=True,
                ai_mode="traffic",
                traffic_cars=["bmw_m3_e30"],
                write_to_disk=True,
            )
            self.assertEqual(ai_ids, [1, 2])
            text = (Path(tmpdir) / "cfg" / "entry_list.ini").read_text(encoding="utf-8")
            self.assertIn("MODEL=ks_porsche_911_gt3_r_2016", text)
            self.assertIn("AI=none", text)
            self.assertIn("MODEL=bmw_m3_e30", text)
            self.assertIn("DRIVERNAME=Traffic Car 1", text)
            self.assertIn("AI=fixed", text)

            kunos_ids = self.manager._write_entry_list(
                tmpdir,
                rig_ids=["rig-1"],
                cars=["ks_porsche_911_gt3_r_2016"],
                ai_count=1,
                total_slots=3,
                is_assettoserver=False,
                ai_mode="race",
                write_to_disk=False,
            )
            self.assertEqual(kunos_ids, [1])
            rendered, _ = self.manager._render_entry_list(
                rig_ids=["rig-1"],
                cars=["ks_porsche_911_gt3_r_2016"],
                ai_count=1,
                total_slots=3,
                is_assettoserver=False,
                ai_mode="race",
            )
            self.assertIn("AI=auto", rendered)
            self.assertNotIn("AI=fixed", rendered)

    def test_server_cfg_udp_plugin_and_traffic_practice(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = self.manager._write_server_cfg(
                config_dir=tmpdir,
                name="Shutoko",
                track="shuto_revival_project_beta",
                cars=["bmw_m3_e30"],
                udp_port=9600,
                tcp_port=9600,
                http_port=8080,
                race_laps=0,
                practice_time=0,
                qualy_time=0,
                max_clients=12,
                weather="7",
                enable_csp=True,
                write_to_disk=False,
                practice_enabled=False,
                race_enabled=True,
                udp_plugin_local_port=11000,
                udp_plugin_address="127.0.0.1:11001",
                ai_mode="traffic",
                is_assettoserver=True,
                ai_count=10,
            )
            assert cfg is not None
            self.assertIn("TRACK=shuto_revival_project_beta\n", cfg)
            self.assertNotIn("TRACK=csp/", cfg)
            self.assertNotIn("REAL_CONDITIONS_PARAMS=", cfg)
            self.assertNotIn("[__CM_DYNAMIC_TRACK_OFF]", cfg)
            self.assertIn("UDP_PLUGIN_LOCAL_PORT=11000", cfg)
            self.assertIn("UDP_PLUGIN_ADDRESS=127.0.0.1:11001", cfg)
            self.assertIn("[PRACTICE]\nNAME=Practice\nTIME=90\nIS_OPEN=1\nINFINITE=1", cfg)
            self.assertIn("[__CM_RACE_OFF]", cfg)
            self.assertIn("GRAPHICS=sol_42_thunderstorm_type=7\n", cfg)
            self.assertIn("__CM_WFX_USE_CUSTOM_TIME=0\n", cfg)
            self.assertNotIn("__CM_WFX_TIME=", cfg)
            self.assertNotIn("__CM_WFX_TIME_MULT=", cfg)
            self.assertIn("__CM_WFX_TYPE=7", cfg)

            # AssettoServer race-AI also auto-enables Practice
            as_race_cfg = self.manager._write_server_cfg(
                config_dir=tmpdir,
                name="RaceAI",
                track="monza",
                cars=["bmw_m3_e30"],
                udp_port=9600,
                tcp_port=9600,
                http_port=8080,
                race_laps=5,
                practice_time=0,
                qualy_time=0,
                max_clients=12,
                weather="15",
                enable_csp=False,
                write_to_disk=False,
                practice_enabled=False,
                race_enabled=True,
                ai_mode="race",
                is_assettoserver=True,
                ai_count=4,
            )
            assert as_race_cfg is not None
            self.assertIn("[PRACTICE]\nNAME=Practice\nTIME=90\nIS_OPEN=1\nINFINITE=1", as_race_cfg)
            self.assertIn("[RACE]\nNAME=Race", as_race_cfg)

            # Legacy Kunos acServer preserves csp/2000/../D/../ path, _time=, & REAL_CONDITIONS_PARAMS
            kunos_cfg = self.manager._write_server_cfg(
                config_dir=tmpdir,
                name="Kunos",
                track="monza",
                cars=["bmw_m3_e30"],
                udp_port=9600,
                tcp_port=9600,
                http_port=8080,
                race_laps=5,
                practice_time=10,
                qualy_time=0,
                max_clients=10,
                weather="15",
                enable_csp=True,
                write_to_disk=False,
                is_assettoserver=False,
            )
            assert kunos_cfg is not None
            self.assertIn("TRACK=csp/2000/../D/../monza\n", kunos_cfg)
            self.assertIn("_time=", kunos_cfg)
            self.assertIn("__CM_WFX_USE_CUSTOM_TIME=1\n", kunos_cfg)
            self.assertIn("REAL_CONDITIONS_PARAMS=", kunos_cfg)
            self.assertIn("[__CM_DYNAMIC_TRACK_OFF]", kunos_cfg)

    def test_preview_group_configs_in_memory(self) -> None:
        group = MagicMock()
        group.name = "GT3 Mix"
        group.rig_ids = ["rig-1"]
        group.car_pool = ["ks_porsche_911_gt3_r_2016"]
        group.traffic_car_pool = []
        group.track = "monza"
        group.track_layout = None
        group.race_laps = 5
        group.practice_time = 0
        group.qualy_time = 0
        group.weather = "15"
        group.sun_angle = 48
        group.time_mult = 1
        group.ai_mode = "race"
        group.ai_count = 3
        group.ai_difficulty = 80
        group.traffic_density = 10
        group.traffic_max_speed_kph = 100
        group.traffic_aggression = 0.5
        group.traffic_two_way = False
        group.weather_fx_enabled = True
        group.rain_grip_reduction = 0.15
        group.dynamic_weather = False
        group.weather_transition_sec = 180
        group.practice_enabled = False
        group.qualy_enabled = False
        group.race_enabled = True
        group.unlimited_fuel = False
        group.damage_enabled = True
        group.penalties_enabled = False
        self.state.get_group.return_value = group

        with tempfile.TemporaryDirectory() as tmpdir:
            self.manager._work_dir = tmpdir
            preview = self.manager.preview_group_configs("grp-1")
            self.assertEqual(preview["status"], "success")
            self.assertIn("[SERVER]", str(preview["config"]))
            self.assertIn("EnableWeatherFx:", str(preview["extra_cfg"]))
            self.assertIn("[CAR_0]", str(preview["entry_list"]))


class TestTrackAiSupport(unittest.TestCase):
    def test_check_track_ai_support_root_and_layouts(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tracks_root = Path(tmpdir) / "content" / "tracks"
            (tracks_root / "track_root_ai" / "ai").mkdir(parents=True)
            (tracks_root / "track_root_ai" / "ai" / "fast_lane.ai").write_bytes(b"spline")

            (tracks_root / "track_layout_ai" / "gp" / "ai").mkdir(parents=True)
            (tracks_root / "track_layout_ai" / "gp" / "ai" / "fast_lane.aip").write_bytes(b"spline")
            (tracks_root / "track_layout_ai" / "ui" / "gp").mkdir(parents=True)
            (tracks_root / "track_layout_ai" / "ui" / "gp" / "ui_track.json").write_text(
                '{"name": "Layout GP"}', encoding="utf-8"
            )
            (tracks_root / "track_layout_ai" / "no_ai" / "data").mkdir(parents=True)
            (tracks_root / "track_layout_ai" / "ui" / "no_ai").mkdir(parents=True)
            (tracks_root / "track_layout_ai" / "ui" / "no_ai" / "ui_track.json").write_text(
                '{"name": "No AI"}', encoding="utf-8"
            )

            (tracks_root / "drift_pad" / "data").mkdir(parents=True)

            # Multi-layout default resolution (e.g., ks_nordschleife -> nordschleife)
            (tracks_root / "ks_nordschleife" / "nordschleife" / "ai").mkdir(parents=True)
            (tracks_root / "ks_nordschleife" / "nordschleife" / "ai" / "fast_lane.ai").write_bytes(b"spline")
            (tracks_root / "ks_nordschleife" / "no_ai" / "data").mkdir(parents=True)

            root_res = check_track_ai_support(tmpdir, "track_root_ai")
            self.assertTrue(root_res["tracks_dir_found"])
            self.assertTrue(root_res["has_ai_spline"])

            gp_res = check_track_ai_support(tmpdir, "track_layout_ai", "gp")
            self.assertTrue(gp_res["has_ai_spline"])

            no_ai_layout_res = check_track_ai_support(tmpdir, "track_layout_ai", "no_ai")
            self.assertFalse(no_ai_layout_res["has_ai_spline"])

            nords_default_res = check_track_ai_support(tmpdir, "ks_nordschleife")
            self.assertEqual(nords_default_res["layout_id"], "nordschleife")
            self.assertTrue(nords_default_res["has_ai_spline"])

            nords_no_ai_res = check_track_ai_support(tmpdir, "ks_nordschleife", "no_ai")
            self.assertFalse(nords_no_ai_res["has_ai_spline"])

            drift_res = check_track_ai_support(tmpdir, "drift_pad")
            self.assertFalse(drift_res["has_ai_spline"])

            scanned = {t.id: t for t in scan_tracks(tmpdir)}
            self.assertTrue(scanned["track_root_ai"].has_ai_spline)
            self.assertTrue(scanned["track_layout_ai"].has_ai_spline)
            self.assertFalse(scanned["drift_pad"].has_ai_spline)

    def test_sync_backfills_layout_ai_and_start_server_checks(self) -> None:
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            ac_root = root / "ac"
            cars_dir = ac_root / "content" / "cars"
            tracks_dir = ac_root / "content" / "tracks"

            # One valid car, one incomplete rig car missing data/ & data.acd
            (cars_dir / "valid_car" / "data").mkdir(parents=True)
            (cars_dir / "incomplete_car" / "ui").mkdir(parents=True)

            # Multi-layout track initially synced without layout AI spline
            (tracks_dir / "ks_nordschleife" / "nordschleife" / "data").mkdir(parents=True)

            as_dir = root / "as_bin"
            as_dir.mkdir(parents=True)
            exe_name = "AssettoServer.exe" if os.name == "nt" else "AssettoServer"
            exe_path = as_dir / exe_name
            exe_path.write_bytes(b"exe")
            companion = as_dir / "companion.json"
            companion.write_text("v1", encoding="utf-8")

            work_dir = root / "servers"
            work_dir.mkdir(parents=True)

            state = MagicMock()
            state.settings.content_folder = str(ac_root)
            state.settings.server_backend = "assettoserver"
            state.settings.assettoserver_path = str(exe_path)
            state.settings.enable_csp = True
            state.settings.udp_plugin_base_port = 11000

            group = MagicMock()
            group.rig_ids = ["rig-1"]
            group.track_layout = None
            group.ai_mode = "race"
            group.traffic_density = 10
            group.traffic_max_speed_kph = 100
            group.traffic_aggression = 0.5
            group.traffic_two_way = False
            group.traffic_car_pool = []
            group.weather_fx_enabled = True
            group.rain_grip_reduction = 0.0
            group.dynamic_weather = False
            group.weather_transition_sec = 180
            group.practice_enabled = False
            group.qualy_enabled = False
            group.race_enabled = True
            group.penalties_enabled = False
            group.unlimited_fuel = False
            group.damage_enabled = True
            group.allow_wrong_way = False
            state.get_group.return_value = group
            state.get_rig.return_value = {"selected_car": "incomplete_car", "driver_name": "Bob"}

            manager = ACServerManager(state=state, ac_server_path="")
            manager._work_dir = str(work_dir)

            # Pre-seed AssettoServer track dir without layout AI (plain content/tracks/<track>), then add layout AI in source
            srv_dir = work_dir / "grp-1"
            (srv_dir / "content" / "tracks" / "ks_nordschleife" / "nordschleife" / "data").mkdir(parents=True)
            (tracks_dir / "ks_nordschleife" / "nordschleife" / "ai").mkdir(parents=True)
            (tracks_dir / "ks_nordschleife" / "nordschleife" / "ai" / "fast_lane.aip").write_bytes(b"aip")

            # Also seed a layout surfaces.ini with stale [CSPFACE_0] to verify restoration
            (tracks_dir / "ks_nordschleife" / "nordschleife" / "data").mkdir(parents=True, exist_ok=True)
            (tracks_dir / "ks_nordschleife" / "nordschleife" / "data" / "surfaces.ini").write_text(
                "[SURFACE_0]\nKEY=ROAD\n", encoding="utf-8"
            )
            (srv_dir / "content" / "tracks" / "ks_nordschleife" / "nordschleife" / "data" / "surfaces.ini").write_text(
                "[CSPFACE_0]\nKEY=ROAD\n", encoding="utf-8"
            )

            # Also seed an un-synced track with surfaces.ini to verify AssettoServer does NOT patch SURFACE_0
            (tracks_dir / "monza" / "data").mkdir(parents=True)
            (tracks_dir / "monza" / "data" / "surfaces.ini").write_text("[SURFACE_0]\nKEY=ROAD\n", encoding="utf-8")
            (tracks_dir / "monza" / "ai").mkdir(parents=True)
            (tracks_dir / "monza" / "ai" / "fast_lane.ai").write_bytes(b"monza-ai")

            fake_proc = MagicMock()
            fake_proc.poll.return_value = None
            fake_proc.pid = 4321

            with patch("apps.orchestrator.services.acserver.subprocess.Popen", return_value=fake_proc) as mock_popen, patch(
                "apps.orchestrator.services.acserver.time.sleep"
            ), patch("apps.orchestrator.services.acserver.ACServerUDPBridge.start", return_value=False):
                res = manager.start_server(
                    group_id="grp-1",
                    group_name="Nords",
                    track="ks_nordschleife",
                    cars=["valid_car"],
                    ai_count=3,
                )

            self.assertEqual(res["status"], "success")
            import subprocess as _sp
            self.assertEqual(mock_popen.call_args.kwargs.get("stdin"), _sp.DEVNULL)
            self.assertIn("ai_warning", res)
            self.assertIn("Practice session was auto-enabled", str(res["ai_warning"]))
            self.assertEqual(res["validated_cars"], ["valid_car"])
            self.assertTrue(
                (srv_dir / "content" / "tracks" / "ks_nordschleife" / "nordschleife" / "ai" / "fast_lane.aip").is_file()
            )
            self.assertEqual(
                (srv_dir / "content" / "tracks" / "ks_nordschleife" / "nordschleife" / "data" / "surfaces.ini").read_text(encoding="utf-8"),
                "[SURFACE_0]\nKEY=ROAD\n",
            )
            extra_opts = (srv_dir / "cfg" / "csp_extra_options.ini").read_text(encoding="utf-8")
            self.assertIn("DISABLE_RAIN_PHYSICS=1", extra_opts)
            self.assertEqual((srv_dir / "companion.json").read_text(encoding="utf-8"), "v1")

            # Verify stale [CSPFACE_0] in root data/surfaces.ini is restored from source for AssettoServer
            (srv_dir / "content" / "tracks" / "monza" / "data").mkdir(parents=True, exist_ok=True)
            (srv_dir / "content" / "tracks" / "monza" / "data" / "surfaces.ini").write_text(
                "[CSPFACE_0]\nKEY=ROAD\n", encoding="utf-8"
            )
            manager._sync_server_content(str(srv_dir), ["valid_car"], "monza", enable_csp=False, patch_surfaces=False)
            self.assertTrue((srv_dir / "content" / "tracks" / "monza" / "ai" / "fast_lane.ai").is_file())
            self.assertIn(
                "[SURFACE_0]",
                (srv_dir / "content" / "tracks" / "monza" / "data" / "surfaces.ini").read_text(encoding="utf-8"),
            )

            # Seed AssettoServer logs/ folder and verify stop_server cleans up both logs/ and server_output.log
            (srv_dir / "logs").mkdir(exist_ok=True)
            (srv_dir / "logs" / "log-20261221.txt").write_text("huge debug log", encoding="utf-8")
            self.assertTrue((srv_dir / "server_output.log").is_file())
            manager.stop_server("grp-1")
            self.assertFalse((srv_dir / "logs").exists())
            self.assertFalse((srv_dir / "server_output.log").exists())

            # Upgrading companion file refreshes target on next start
            companion.write_text("v2-updated", encoding="utf-8")
            with patch("apps.orchestrator.services.acserver.subprocess.Popen", return_value=fake_proc), patch(
                "apps.orchestrator.services.acserver.time.sleep"
            ), patch("apps.orchestrator.services.acserver.ACServerUDPBridge.start", return_value=False):
                res2 = manager.start_server(
                    group_id="grp-1",
                    group_name="Nords",
                    track="ks_nordschleife",
                    cars=["valid_car"],
                    ai_count=3,
                )
            self.assertEqual(res2["status"], "success")
            self.assertEqual((srv_dir / "companion.json").read_text(encoding="utf-8"), "v2-updated")

            # Fatal AssettoServer startup log while process waits on keypress must be caught & killed
            hung_proc = MagicMock()
            hung_proc.poll.return_value = None
            hung_proc.returncode = None

            def _fake_popen_fatal(_cmd: object, **kwargs: object) -> MagicMock:
                stdout_f = kwargs.get("stdout")
                if stdout_f is not None:
                    stdout_f.write("[15:29:41 FTL] Error starting server\nAssettoServer has failed to start.\nPress any other key to exit\n")  # type: ignore[union-attr]
                    stdout_f.flush()  # type: ignore[union-attr]
                return hung_proc

            with patch("apps.orchestrator.services.acserver.subprocess.Popen", side_effect=_fake_popen_fatal), patch(
                "apps.orchestrator.services.acserver.time.sleep"
            ), patch("apps.orchestrator.services.acserver.ACServerUDPBridge.start", return_value=False):
                res_fatal = manager.start_server(
                    group_id="grp-fatal",
                    group_name="FatalGroup",
                    track="monza",
                    cars=["valid_car"],
                    ai_count=3,
                )
            self.assertEqual(res_fatal["status"], "error")
            self.assertIn("AssettoServer has failed to start", str(res_fatal.get("server_log", "")))
            hung_proc.terminate.assert_called_once()
            self.assertNotIn("grp-fatal", manager._servers)

    def test_ks_layout_resolution_and_root_ai_bridge(self) -> None:
        from unittest.mock import patch
        from apps.orchestrator.services.content_scanner import resolve_track_layout

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            ac_root = root / "ac"
            tracks = ac_root / "content" / "tracks"
            (ac_root / "content" / "cars" / "valid_car" / "data").mkdir(parents=True)

            # 1) ks_highlands: layout_drift (no AI) + layout_int (has AI)
            (tracks / "ks_highlands" / "layout_drift" / "data").mkdir(parents=True)
            (tracks / "ks_highlands" / "ui" / "layout_drift").mkdir(parents=True)
            (tracks / "ks_highlands" / "ui" / "layout_drift" / "ui_track.json").write_text('{"name": "Drift"}', encoding="utf-8")
            (tracks / "ks_highlands" / "layout_int" / "ai").mkdir(parents=True)
            (tracks / "ks_highlands" / "layout_int" / "ai" / "fast_lane.ai").write_bytes(b"int-ai")
            (tracks / "ks_highlands" / "ui" / "layout_int").mkdir(parents=True)
            (tracks / "ks_highlands" / "ui" / "layout_int" / "ui_track.json").write_text('{"name": "Int"}', encoding="utf-8")

            self.assertEqual(resolve_track_layout(str(ac_root), "ks_highlands", None, prefer_ai=True), "layout_int")
            hl_support = check_track_ai_support(str(ac_root), "ks_highlands", None)
            self.assertEqual(hl_support["layout_id"], "layout_int")
            self.assertTrue(hl_support["has_ai_spline"])

            # 2) ks_barcelona: disk has "gp" while DEFAULT_TRACK_LAYOUTS has "layout_gp"
            (tracks / "ks_barcelona" / "gp" / "ai").mkdir(parents=True)
            (tracks / "ks_barcelona" / "gp" / "ai" / "fast_lane.ai").write_bytes(b"bcn-gp-ai")
            (tracks / "ks_barcelona" / "ui" / "gp").mkdir(parents=True)
            (tracks / "ks_barcelona" / "ui" / "gp" / "ui_track.json").write_text('{"name": "GP"}', encoding="utf-8")
            self.assertEqual(resolve_track_layout(str(ac_root), "ks_barcelona", "layout_gp", prefer_ai=True), "gp")

            # 3) ks_laguna_seca: single-layout with root ai/ even when stale track_layout passed
            (tracks / "ks_laguna_seca" / "ai").mkdir(parents=True)
            (tracks / "ks_laguna_seca" / "ai" / "fast_lane.ai").write_bytes(b"ls-ai")
            self.assertIsNone(resolve_track_layout(str(ac_root), "ks_laguna_seca", "layout_gp", prefer_ai=True))
            ls_support = check_track_ai_support(str(ac_root), "ks_laguna_seca", "layout_gp")
            self.assertIsNone(ls_support["layout_id"])
            self.assertTrue(ls_support["has_ai_spline"])

            # 4) Multi-layout track with AI spline only in root ai/ -> bridged into <layout>/ai/
            (tracks / "ks_shared" / "ai").mkdir(parents=True)
            (tracks / "ks_shared" / "ai" / "fast_lane.ai").write_bytes(b"shared-root-ai")
            (tracks / "ks_shared" / "gp" / "data").mkdir(parents=True)
            (tracks / "ks_shared" / "ui" / "gp").mkdir(parents=True)
            (tracks / "ks_shared" / "ui" / "gp" / "ui_track.json").write_text('{"name": "GP"}', encoding="utf-8")

            as_dir = root / "as_bin"
            as_dir.mkdir(parents=True)
            exe_name = "AssettoServer.exe" if os.name == "nt" else "AssettoServer"
            exe_path = as_dir / exe_name
            exe_path.write_bytes(b"exe")
            work_dir = root / "servers"
            work_dir.mkdir(parents=True)

            state = MagicMock()
            state.settings.content_folder = str(ac_root)
            state.settings.server_backend = "assettoserver"
            state.settings.assettoserver_path = str(exe_path)
            state.settings.enable_csp = False
            state.settings.udp_plugin_base_port = 11000
            group = MagicMock()
            group.rig_ids = []
            group.track_layout = "layout_gp"
            group.ai_mode = "race"
            group.traffic_density = 10
            group.traffic_max_speed_kph = 100
            group.traffic_aggression = 0.5
            group.traffic_two_way = False
            group.traffic_car_pool = []
            group.weather_fx_enabled = True
            group.rain_grip_reduction = 0.15
            group.dynamic_weather = False
            group.weather_transition_sec = 180
            group.practice_enabled = True
            group.qualy_enabled = False
            group.race_enabled = True
            group.penalties_enabled = False
            group.unlimited_fuel = False
            group.damage_enabled = True
            group.allow_wrong_way = False
            state.get_group.return_value = group

            manager = ACServerManager(state=state, ac_server_path=str(exe_path))
            manager._work_dir = str(work_dir)
            fake_proc = MagicMock()
            fake_proc.poll.return_value = None
            fake_proc.pid = 6543

            with patch("apps.orchestrator.services.acserver.subprocess.Popen", return_value=fake_proc), patch(
                "apps.orchestrator.services.acserver.time.sleep"
            ), patch("apps.orchestrator.services.acserver.ACServerUDPBridge.start", return_value=False):
                res_bcn = manager.start_server(
                    group_id="grp-bcn",
                    group_name="BCN",
                    track="ks_barcelona",
                    cars=["valid_car"],
                    ai_count=4,
                )
            self.assertEqual(res_bcn["status"], "success")
            bcn_cfg = (work_dir / "grp-bcn" / "cfg" / "server_cfg.ini").read_text(encoding="utf-8")
            bcn_extra = (work_dir / "grp-bcn" / "cfg" / "extra_cfg.yml").read_text(encoding="utf-8")
            self.assertIn("CONFIG_TRACK=gp\n", bcn_cfg)
            self.assertIn("EnableAi: true", bcn_extra)
            self.assertEqual(manager._servers["grp-bcn"].track_layout, "gp")

            # Verify Layout -> Root AI bridge (both gp/ai and root ai/ have active layout spline)
            bcn_srv = work_dir / "grp-bcn"
            self.assertEqual(
                (bcn_srv / "content" / "tracks" / "ks_barcelona" / "gp" / "ai" / "fast_lane.ai").read_bytes(),
                b"bcn-gp-ai",
            )
            self.assertEqual(
                (bcn_srv / "content" / "tracks" / "ks_barcelona" / "ai" / "fast_lane.ai").read_bytes(),
                b"bcn-gp-ai",
            )

            # Verify switching layout refreshes dst/ai and clears stale *.aic1 cache
            (tracks / "ks_barcelona" / "moto" / "ai").mkdir(parents=True)
            (tracks / "ks_barcelona" / "moto" / "ai" / "fast_lane.ai").write_bytes(b"bcn-moto-ai")
            (bcn_srv / "cache").mkdir(parents=True, exist_ok=True)
            stale_cache = bcn_srv / "cache" / "OLD123.aic1"
            stale_cache.write_bytes(b"stale")
            manager._sync_server_content(
                str(bcn_srv), ["valid_car"], "ks_barcelona", enable_csp=False, patch_surfaces=False, track_layout="moto"
            )
            self.assertEqual(
                (bcn_srv / "content" / "tracks" / "ks_barcelona" / "ai" / "fast_lane.ai").read_bytes(),
                b"bcn-moto-ai",
            )
            self.assertFalse(stale_cache.exists())

            # Verify self-healing sync repairs missing .kn5 while skipping client-only ui/ and skins/
            (tracks / "ks_shared" / "ui" / "preview.png").write_bytes(b"ui-img")
            (tracks / "ks_shared" / "skins").mkdir(parents=True, exist_ok=True)
            (tracks / "ks_shared" / "skins" / "s1.png").write_bytes(b"skin-img")
            (tracks / "ks_shared" / "ks_shared.kn5").write_bytes(b"kn5-data")
            shared_srv = work_dir / "grp-shared"
            (shared_srv / "content" / "tracks" / "ks_shared").mkdir(parents=True, exist_ok=True)
            manager._sync_server_content(
                str(shared_srv), ["valid_car"], "ks_shared", enable_csp=False, patch_surfaces=False, track_layout="gp"
            )
            self.assertTrue((shared_srv / "content" / "tracks" / "ks_shared" / "gp" / "ai" / "fast_lane.ai").is_file())
            self.assertTrue((shared_srv / "content" / "tracks" / "ks_shared" / "ks_shared.kn5").is_file())
            self.assertFalse((shared_srv / "content" / "tracks" / "ks_shared" / "ui").exists())
            self.assertFalse((shared_srv / "content" / "tracks" / "ks_shared" / "skins").exists())

            # Verify custom .aip spline filename recognition in root ai/
            (tracks / "srp_custom" / "ai").mkdir(parents=True)
            (tracks / "srp_custom" / "ai" / "traffic_custom.aip").write_bytes(b"zip-aip")
            (tracks / "srp_custom" / "shibaura" / "data").mkdir(parents=True)
            (tracks / "srp_custom" / "ui" / "shibaura").mkdir(parents=True)
            (tracks / "srp_custom" / "ui" / "shibaura" / "ui_track.json").write_text('{"name": "Shibaura"}', encoding="utf-8")
            self.assertTrue(check_track_ai_support(str(ac_root), "srp_custom", "shibaura")["has_ai_spline"])

            # Verify _extract_startup_error_reason pulls exact AssettoServer message
            srp_crash = (
                "at AssettoServer.Program.RunServerAsync(...)\n\n"
                "\ufffd\ufffd\ufffd\ufffd\n"
                "Mismatched AI spline, AI spline is for track shutoko_revival_project_094_ptb1\n"
                "\ufffd\ufffd\ufffd\ufffd\n"
                "AssettoServer has failed to start.\n"
            )
            self.assertEqual(
                ACServerManager._extract_startup_error_reason(srp_crash),
                "Mismatched AI spline, AI spline is for track shutoko_revival_project_094_ptb1",
            )

            # Verify single-layout track explicitly writes empty CONFIG_TRACK=
            cfg_empty = manager._write_server_cfg(
                config_dir=str(shared_srv),
                name="Laguna",
                track="ks_barcelona",
                cars=["valid_car"],
                udp_port=9600,
                tcp_port=9600,
                http_port=8080,
                race_laps=5,
                practice_time=0,
                qualy_time=0,
                max_clients=10,
                weather="15",
                track_layout="",
                write_to_disk=False,
            )
            assert cfg_empty is not None
            self.assertIn("CONFIG_TRACK=\n", cfg_empty)


class TestUDPPluginBridge(unittest.TestCase):
    def test_encoders_and_incoming_packet_handlers(self) -> None:
        state = MagicMock()
        bridge = ACServerUDPBridge(
            group_id="grp-1",
            group_name="Shutoko",
            track="shuto_revival_project_beta",
            track_layout="",
            weather="7",
            server_plugin_port=11000,
            listen_port=11001,
            state=state,
            ai_car_ids={2},
        )

        # Outgoing admin command / broadcast chat UTF-32LE encoding
        cmd_pkt = encode_admin_command("/setcspweather Rain 30")
        pid, offset = read_uint8(cmd_pkt, 0)
        cmd_text, _ = read_utf32_string(cmd_pkt, offset)
        self.assertEqual(pid, ACSP_ADMIN_COMMAND)
        self.assertEqual(cmd_text, "/setcspweather Rain 30")

        chat_pkt = encode_broadcast_chat("Pit window open")
        pid_c, off_c = read_uint8(chat_pkt, 0)
        chat_text, _ = read_utf32_string(chat_pkt, off_c)
        self.assertEqual(pid_c, ACSP_BROADCAST_CHAT)
        self.assertEqual(chat_text, "Pit window open")

        # Simulate ACSP_NEW_CONNECTION for human car_id=0 and AI car_id=2
        human_conn = (
            bytes([ACSP_NEW_CONNECTION])
            + encode_utf32_string("Max")
            + encode_utf32_string("76561198000000001")
            + bytes([0])
            + _encode_ascii("ks_ferrari_488_gt3")
            + _encode_ascii("red")
        )
        res_conn = bridge.handle_packet(human_conn)
        self.assertIsNotNone(res_conn)
        self.assertEqual(res_conn["driver_name"], "Max")

        ai_conn = (
            bytes([ACSP_NEW_CONNECTION])
            + encode_utf32_string("Traffic Car 1")
            + encode_utf32_string("")
            + bytes([2])
            + _encode_ascii("abarth500")
            + _encode_ascii("white")
        )
        bridge.handle_packet(ai_conn)

        state.get_group_rigs.return_value = []

        # Simulate human lap completion -> checks group rigs for DB submission
        human_lap = (
            bytes([ACSP_LAP_COMPLETED, 0])
            + struct.pack("<IBB", 91234, 0, 1)
            + struct.pack("<BIHB", 0, 91234, 1, 1)
        )
        res_lap = bridge.handle_packet(human_lap)
        self.assertIsNotNone(res_lap)
        self.assertEqual(res_lap["lap_time_ms"], 91234)
        self.assertTrue(res_lap["is_valid"])
        self.assertEqual(state.get_group_rigs.call_count, 1)

        # Simulate AI car lap completion -> skipped before group rig / leaderboard lookup
        ai_lap = bytes([ACSP_LAP_COMPLETED, 2]) + struct.pack("<IBB", 95000, 0, 0)
        res_ai_lap = bridge.handle_packet(ai_lap)
        self.assertIsNotNone(res_ai_lap)
        self.assertEqual(state.get_group_rigs.call_count, 1)
        self.assertEqual(len(bridge.recent_laps), 2)

        # Simulate collision event
        collision_pkt = bytes([ACSP_CLIENT_EVENT, ACSP_CE_COLLISION_WITH_CAR, 0, 2]) + struct.pack("<f", 42.5)
        res_ev = bridge.handle_packet(collision_pkt)
        self.assertIsNotNone(res_ev)
        self.assertEqual(res_ev["event"], "collision_car")
        self.assertAlmostEqual(float(res_ev["impact_speed"]), 42.5, places=1)


class TestLoggingAndProvisioning(unittest.TestCase):
    def test_quiet_polling_filter(self) -> None:
        flt = QuietPollingFilter()
        noisy = logging.LogRecord(
            "uvicorn.access",
            logging.INFO,
            "",
            0,
            '%s - "%s %s HTTP/%s" %d',
            ("127.0.0.1:5000", "GET", "/api/server/status", "1.1", 200),
            None,
        )
        post_status = logging.LogRecord(
            "uvicorn.access",
            logging.INFO,
            "",
            0,
            '%s - "%s %s HTTP/%s" %d',
            ("127.0.0.1:5001", "POST", "/rigs/rig-1/status", "1.1", 200),
            None,
        )
        error_req = logging.LogRecord(
            "uvicorn.access",
            logging.INFO,
            "",
            0,
            '%s - "%s %s HTTP/%s" %d',
            ("127.0.0.1:5002", "GET", "/api/server/status", "1.1", 500),
            None,
        )
        start_req = logging.LogRecord(
            "uvicorn.access",
            logging.INFO,
            "",
            0,
            '%s - "%s %s HTTP/%s" %d',
            ("127.0.0.1:5003", "POST", "/api/server/start", "1.1", 200),
            None,
        )
        self.assertFalse(flt.filter(noisy))
        self.assertFalse(flt.filter(post_status))
        self.assertTrue(flt.filter(error_req))
        self.assertTrue(flt.filter(start_req))

    def test_get_assettoserver_status_with_configured_binary(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            exe_name = "AssettoServer.exe" if os.name == "nt" else "AssettoServer"
            exe_path = Path(tmpdir) / exe_name
            exe_path.write_bytes(b"binary")
            (Path(tmpdir) / "version.json").write_text('{"tag_name": "v0.0.55"}', encoding="utf-8")

            status = get_assettoserver_status(str(tmpdir))
            self.assertTrue(status["installed"])
            self.assertEqual(status["version"], "v0.0.55")
            self.assertEqual(status["exe_path"], str(exe_path))


class TestDiscordDeduplication(unittest.TestCase):
    @staticmethod
    def _ensure_framework_modules() -> dict[str, object]:
        """Provide lightweight stdlib fallbacks when pydantic/fastapi aren't installed."""
        import types

        stubs: dict[str, object] = {}
        try:
            import pydantic  # noqa: F401
        except ImportError:
            pydantic_mod = types.ModuleType("pydantic")

            class _FieldSpec:
                def __init__(self, default_factory: object = None, default: object = None) -> None:
                    self.default_factory = default_factory
                    self.default = default

            def _field(default: object = None, default_factory: object = None, **_kwargs: object) -> _FieldSpec:
                return _FieldSpec(default_factory=default_factory, default=default)

            class _BaseModel:
                def __init__(self, **kwargs: object) -> None:
                    seen: set[str] = set()
                    for cls in type(self).__mro__:
                        if cls is _BaseModel or cls is object:
                            continue
                        for name in getattr(cls, "__annotations__", {}):
                            seen.add(name)
                        for name, val in cls.__dict__.items():
                            if name.startswith("_") or callable(val):
                                continue
                            seen.add(name)
                    for name in seen:
                        if name in kwargs:
                            setattr(self, name, kwargs[name])
                            continue
                        default = getattr(type(self), name, None)
                        if isinstance(default, _FieldSpec):
                            val = default.default_factory() if default.default_factory else default.default
                        elif isinstance(default, (list, dict, set)):
                            val = default.copy()
                        else:
                            val = default
                        setattr(self, name, val)

                def model_dump(self) -> dict[str, object]:
                    return dict(self.__dict__)

            pydantic_mod.BaseModel = _BaseModel  # type: ignore[attr-defined]
            pydantic_mod.Field = _field  # type: ignore[attr-defined]
            stubs["pydantic"] = pydantic_mod

        try:
            import fastapi  # noqa: F401
        except ImportError:
            fastapi_mod = types.ModuleType("fastapi")

            class _BackgroundTasks:
                def __init__(self) -> None:
                    self.tasks: list[tuple[object, tuple[object, ...], dict[str, object]]] = []

                def add_task(self, func: object, *args: object, **kwargs: object) -> None:
                    self.tasks.append((func, args, kwargs))

                def run_all(self) -> None:
                    for func, args, kwargs in self.tasks:
                        func(*args, **kwargs)  # type: ignore[operator]
                    self.tasks.clear()

            class _APIRouter:
                def __init__(self, *_args: object, **_kwargs: object) -> None:
                    self.routes: dict[str, object] = {}
                    self.method_routes: dict[tuple[str, str], object] = {}

                def post(self, path: str, *_args: object, **_kwargs: object) -> object:
                    def decorator(fn: object) -> object:
                        self.routes[path] = fn
                        self.method_routes[("POST", path)] = fn
                        return fn

                    return decorator

                def get(self, path: str, *_args: object, **_kwargs: object) -> object:
                    def decorator(fn: object) -> object:
                        self.routes[path] = fn
                        self.method_routes[("GET", path)] = fn
                        return fn

                    return decorator

                def delete(self, path: str, *_args: object, **_kwargs: object) -> object:
                    def decorator(fn: object) -> object:
                        self.routes[path] = fn
                        self.method_routes[("DELETE", path)] = fn
                        return fn

                    return decorator

                def put(self, path: str, *_args: object, **_kwargs: object) -> object:
                    def decorator(fn: object) -> object:
                        self.routes[path] = fn
                        self.method_routes[("PUT", path)] = fn
                        return fn

                    return decorator

            fastapi_mod.APIRouter = _APIRouter  # type: ignore[attr-defined]
            fastapi_mod.BackgroundTasks = _BackgroundTasks  # type: ignore[attr-defined]
            fastapi_mod.Request = object  # type: ignore[attr-defined]
            responses_mod = types.ModuleType("fastapi.responses")

            class _PlainTextResponse:
                def __init__(self, content: str = "", media_type: str = "text/plain", headers: object = None) -> None:
                    self.body = content
                    self.media_type = media_type
                    self.headers = headers or {}

            responses_mod.PlainTextResponse = _PlainTextResponse  # type: ignore[attr-defined]
            fastapi_mod.responses = responses_mod  # type: ignore[attr-defined]
            stubs["fastapi"] = fastapi_mod
            stubs["fastapi.responses"] = responses_mod

        return stubs

    def test_finish_race_session_idempotent_across_group_rigs(self) -> None:
        import sys
        from unittest.mock import patch

        stubs = self._ensure_framework_modules()
        with patch.dict(sys.modules, stubs):
            from apps.orchestrator.state import AppState

            with tempfile.TemporaryDirectory() as tmpdir:
                state = AppState(data_dir=tmpdir)
                rig_ids = ["SR1", "SR2", "SR3", "SR4", "SR6"]
                sid = state.start_race_session(
                    track="monza",
                    group_name="Veterans Day",
                    group_id="grp-vet",
                    rig_ids=rig_ids,
                )

                # Simulate 5 separate KILL_RACE calls (one per rig)
                first = state.finish_race_session(rig_ids=[rig_ids[0]])
                self.assertEqual(first, [sid])
                for rid in rig_ids[1:]:
                    self.assertEqual(state.finish_race_session(rig_ids=[rid]), [])

                # Sibling rigs must have their current_session_id cleared
                for rid in rig_ids:
                    r = state.get_rig(rid)
                    self.assertIsNotNone(r)
                    assert r is not None
                    self.assertIsNone(r.get("current_session_id"))

                # Idempotency helpers return True only once per session
                self.assertTrue(state.mark_session_podium_notified(sid))
                self.assertFalse(state.mark_session_podium_notified(sid))
                self.assertTrue(state.mark_session_finalized(sid))
                self.assertFalse(state.mark_session_finalized(sid))

    def test_claim_lap_completion_atomic_and_commands_dedup(self) -> None:
        import asyncio
        import sys
        from unittest.mock import patch

        stubs = self._ensure_framework_modules()
        with patch.dict(sys.modules, stubs):
            from fastapi import BackgroundTasks

            from apps.orchestrator.routers.commands import create_router
            from apps.orchestrator.services.discord import (
                clear_webhook_dedup_cache,
                notify_session_podium,
                send_discord_webhook,
            )
            from apps.orchestrator.state import AppState
            from shared.models import Command, LeaderboardEntry

            clear_webhook_dedup_cache()

            with tempfile.TemporaryDirectory() as tmpdir:
                state = AppState(data_dir=tmpdir)
                s = state.settings
                s.discord_webhook_url = "https://discord.com/api/webhooks/test/dedup"
                s.discord_notify_podiums = True
                s.discord_debug_webhook_url = "https://discord.com/api/webhooks/debug/dedup"
                s.discord_debug_race_start = True
                s.discord_debug_race_stop = True
                state.settings = s

                group = state.create_group("Veterans Day", mode="multiplayer")
                for rid in ("SR1", "SR2", "SR6"):
                    state.upsert_rig(rid, {"ip": "web-kiosk", "status": "idle"})
                    state.add_rig_to_group(group.id, rid)

                # Claim lap progression atomically
                state.update_rig_field("SR6", "status", "racing")
                state.update_rig_field("SR6", "race_armed", True)
                self.assertEqual(state.claim_lap_completion("SR6", 1), (True, 0))
                self.assertEqual(state.claim_lap_completion("SR6", 1), (False, 1))

                cmd_router = create_router(state)
                routes = getattr(cmd_router, "routes", None)
                if not isinstance(routes, dict):
                    routes = {getattr(r, "path", ""): getattr(r, "endpoint", None) for r in cmd_router.routes}
                send_group_cmd = routes["/command/group/{group_id}"]
                send_single_cmd = routes["/command"]

                dispatched_webhooks: list[str] = []

                def fake_urlopen(req: object, timeout: float = 5.0) -> MagicMock:
                    import json as _json
                    payload = _json.loads(req.data.decode("utf-8"))  # type: ignore[attr-defined]
                    dispatched_webhooks.append(payload["embeds"][0]["title"])
                    resp = MagicMock()
                    resp.status = 204
                    resp.__enter__.return_value = resp
                    return resp

                def _drain_bg(bg: object) -> None:
                    if hasattr(bg, "run_all"):
                        bg.run_all()  # type: ignore[attr-defined]
                    else:
                        for task in getattr(bg, "tasks", []):
                            task.func(*task.args, **task.kwargs)

                with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                    # Double-click LAUNCH_RACE on group -> only 1 race_start embed
                    bg1 = BackgroundTasks()
                    bg2 = BackgroundTasks()
                    asyncio.run(send_group_cmd(group.id, Command(rig_id="GROUP", action="LAUNCH_RACE", track="monza"), bg1))
                    asyncio.run(send_group_cmd(group.id, Command(rig_id="GROUP", action="LAUNCH_RACE", track="monza"), bg2))
                    _drain_bg(bg1)
                    _drain_bg(bg2)

                    sid = state.get_latest_session_id()
                    self.assertIsNotNone(sid)
                    assert sid is not None
                    state.add_leaderboard_entry(
                        LeaderboardEntry(
                            rig_id="SR6",
                            driver_name="Rig SR6",
                            car="ks_lotus_evora_gtc",
                            track="monza",
                            group_name="Veterans Day",
                            lap=1,
                            lap_time_ms=320032,
                            session_id=sid,
                            is_valid=True,
                        )
                    )

                    # Stop via group endpoint twice (simulates 2 tabs / auto-expire + manual stop)
                    bg3 = BackgroundTasks()
                    bg4 = BackgroundTasks()
                    asyncio.run(send_group_cmd(group.id, Command(rig_id="GROUP", action="KILL_RACE"), bg3))
                    asyncio.run(send_group_cmd(group.id, Command(rig_id="GROUP", action="KILL_RACE"), bg4))
                    _drain_bg(bg3)
                    _drain_bg(bg4)

                    # Per-rig stop after group stop should not re-emit podium
                    bg5 = BackgroundTasks()
                    asyncio.run(send_single_cmd(Command(rig_id="SR6", action="KILL_RACE"), bg5))
                    _drain_bg(bg5)

                    start_embeds = [t for t in dispatched_webhooks if "Launched" in t]
                    stop_embeds = [t for t in dispatched_webhooks if "Stopped" in t]
                    podium_embeds = [t for t in dispatched_webhooks if "Session Completed" in t]
                    self.assertEqual(len(start_embeds), 1)
                    self.assertEqual(len(stop_embeds), 1)
                    self.assertEqual(len(podium_embeds), 1)

                    # Direct notify_session_podium duplicate calls suppressed by webhook dedup
                    standings = state.leaderboard_db.get_session_standings(sid)
                    assert standings is not None
                    notify_session_podium("https://discord.com/api/webhooks/test/direct", standings)
                    notify_session_podium("https://discord.com/api/webhooks/test/direct", standings)
                    direct_podiums = [t for t in dispatched_webhooks if "Session Completed" in t]
                    self.assertEqual(len(direct_podiums), 2)  # +1 for direct URL, 2nd suppressed

                    # Different titles are not suppressed
                    send_discord_webhook("https://discord.com/api/webhooks/test/direct", "Unique 1", "Desc")
                    send_discord_webhook("https://discord.com/api/webhooks/test/direct", "Unique 2", "Desc")
                    self.assertIn("Unique 1", dispatched_webhooks)
                    self.assertIn("Unique 2", dispatched_webhooks)

    def test_cross_source_lap_dedup_and_track_record_preserved(self) -> None:
        import asyncio
        import sys
        from unittest.mock import patch

        stubs = self._ensure_framework_modules()
        with patch.dict(sys.modules, stubs):
            from fastapi import BackgroundTasks

            from apps.orchestrator.routers.rigs import create_router as create_rigs_router
            from apps.orchestrator.services.discord import clear_webhook_dedup_cache
            from apps.orchestrator.state import AppState
            from shared.models import RigStatusUpdate

            clear_webhook_dedup_cache()

            with tempfile.TemporaryDirectory() as tmpdir:
                state = AppState(data_dir=tmpdir)
                s = state.settings
                s.discord_webhook_url = "https://discord.com/api/webhooks/test/records"
                s.discord_notify_records = True
                s.discord_debug_webhook_url = "https://discord.com/api/webhooks/debug/laps"
                s.discord_debug_lap_complete = True
                s.ridge_auto_sync = True
                s.ridge_api_key = "test-api-key"
                state.settings = s

                ridge_mock = MagicMock()
                state.ridge_service = ridge_mock  # type: ignore[attr-defined]

                group = state.create_group("GT3 Trackday", mode="multiplayer")
                state.update_group(group.id, track="monza", car_pool=["ks_ferrari_488_gt3"])
                state.upsert_rig(
                    "SR1",
                    {
                        "ip": "127.0.0.1",
                        "status": "racing",
                        "driver_name": "Alice",
                        "selected_car": "ks_ferrari_488_gt3",
                        "race_armed": True,
                        "last_lap_count": 0,
                    },
                )
                state.add_rig_to_group(group.id, "SR1")
                sid = state.start_race_session(
                    track="monza",
                    group_name="GT3 Trackday",
                    group_id=group.id,
                    rig_ids=["SR1"],
                )

                rigs_router = create_rigs_router(state)
                routes = getattr(rigs_router, "routes", None)
                if not isinstance(routes, dict):
                    routes = {getattr(r, "path", ""): getattr(r, "endpoint", None) for r in rigs_router.routes}
                update_rig_status = routes["/rigs/{rig_id}/status"]

                bridge = ACServerUDPBridge(
                    group_id=group.id,
                    group_name="GT3 Trackday",
                    track="monza",
                    track_layout="",
                    weather="15",
                    server_plugin_port=11000,
                    listen_port=11001,
                    state=state,
                    async_notifications=False,
                )
                conn_pkt = (
                    bytes([ACSP_NEW_CONNECTION])
                    + encode_utf32_string("Alice")
                    + encode_utf32_string("76561198000000001")
                    + bytes([0])
                    + _encode_ascii("ks_ferrari_488_gt3")
                    + _encode_ascii("red")
                )
                bridge.handle_packet(conn_pkt)

                dispatched_titles: list[str] = []

                def fake_urlopen(req: object, timeout: float = 5.0) -> MagicMock:
                    import json as _json
                    payload = _json.loads(req.data.decode("utf-8"))  # type: ignore[attr-defined]
                    dispatched_titles.append(payload["embeds"][0]["title"])
                    resp = MagicMock()
                    resp.status = 204
                    resp.__enter__.return_value = resp
                    return resp

                def _drain_bg(bg: object) -> None:
                    if hasattr(bg, "run_all"):
                        bg.run_all()  # type: ignore[attr-defined]
                    else:
                        for task in getattr(bg, "tasks", []):
                            task.func(*task.args, **task.kwargs)

                def fake_request() -> object:
                    req = MagicMock()
                    req.headers = {}
                    req.client = MagicMock()
                    req.client.host = "127.0.0.1"
                    return req

                with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                    # Order A: UDP bridge records Lap 1 first (1:45.000), then rig heartbeat arrives
                    lap1_pkt = bytes([ACSP_LAP_COMPLETED, 0]) + struct.pack("<IBB", 105000, 0, 0)
                    bridge.handle_packet(lap1_pkt)

                    bg1 = BackgroundTasks()
                    asyncio.run(
                        update_rig_status(
                            "SR1",
                            RigStatusUpdate(
                                status="racing",
                                telemetry={"completed_laps": 1, "last_lap_time": 105000, "last_lap_valid": True},
                            ),
                            fake_request(),
                            bg1,
                        )
                    )
                    _drain_bg(bg1)

                    laps_after_a = state.leaderboard_db.get_by_session(sid)
                    self.assertEqual(len(laps_after_a), 1)
                    self.assertEqual(laps_after_a[0].lap_time_ms, 105000)
                    record_embeds_a = [t for t in dispatched_titles if "track record" in t.lower()]
                    self.assertEqual(len(record_embeds_a), 1)
                    self.assertEqual(ridge_mock.sync_session_laps.call_count, 1)

                    # Order B: Rig heartbeat records Lap 2 first (1:42.000), then UDP bridge packet arrives
                    bg2 = BackgroundTasks()
                    asyncio.run(
                        update_rig_status(
                            "SR1",
                            RigStatusUpdate(
                                status="racing",
                                telemetry={"completed_laps": 2, "last_lap_time": 102000, "last_lap_valid": True},
                            ),
                            fake_request(),
                            bg2,
                        )
                    )
                    _drain_bg(bg2)

                    lap2_pkt = bytes([ACSP_LAP_COMPLETED, 0]) + struct.pack("<IBB", 102000, 0, 0)
                    bridge.handle_packet(lap2_pkt)

                    laps_after_b = state.leaderboard_db.get_by_session(sid)
                    self.assertEqual(len(laps_after_b), 2)
                    record_embeds_b = [t for t in dispatched_titles if "track record" in t.lower()]
                    self.assertEqual(len(record_embeds_b), 2)
                    self.assertEqual(ridge_mock.sync_session_laps.call_count, 2)

    def test_solo_ai_off_dispatches_zero_and_shutdown_stops_servers(self) -> None:
        import asyncio
        import sys
        from unittest.mock import patch

        stubs = self._ensure_framework_modules()
        with patch.dict(sys.modules, stubs):
            from fastapi import BackgroundTasks

            from apps.orchestrator.routers import server as server_router
            from apps.orchestrator.routers.commands import create_router as create_commands_router
            from apps.orchestrator.state import AppState
            from shared.models import Command

            with tempfile.TemporaryDirectory() as tmpdir:
                state = AppState(data_dir=tmpdir)
                group = state.create_group("Solo Practice", mode="solo")
                state.update_group(group.id, ai_mode="off", ai_count=5)
                state.upsert_rig("SR1", {"ip": "10.0.0.10", "status": "idle", "selected_car": "abarth500"})
                state.add_rig_to_group(group.id, "SR1")

                cmd_router = create_commands_router(state)
                routes = getattr(cmd_router, "routes", None)
                if not isinstance(routes, dict):
                    routes = {getattr(r, "path", ""): getattr(r, "endpoint", None) for r in cmd_router.routes}
                send_group_cmd = routes["/command/group/{group_id}"]

                bg = BackgroundTasks()
                with patch("apps.orchestrator.routers.commands.dispatch_command") as mock_dispatch:
                    asyncio.run(send_group_cmd(group.id, Command(rig_id="GROUP", action="LAUNCH_RACE"), bg))
                    if hasattr(bg, "run_all"):
                        bg.run_all()  # type: ignore[attr-defined]
                    else:
                        for task in getattr(bg, "tasks", []):
                            task.func(*task.args, **task.kwargs)
                    mock_dispatch.assert_called_once()
                    dispatched_payload = mock_dispatch.call_args[0][2]
                    self.assertEqual(dispatched_payload["ai_count"], 0)
                    self.assertFalse(dispatched_payload["use_server"])

                # Shutdown helper calls stop_all on active manager
                mock_mgr = MagicMock()
                prev_mgr = server_router._manager
                try:
                    server_router._manager = mock_mgr
                    server_router.stop_all_servers()
                    mock_mgr.stop_all.assert_called_once()
                finally:
                    server_router._manager = prev_mgr


class TestSledAndSpectatorCspRaceIni(unittest.TestCase):
    def test_generate_race_ini_csp_remote_fields(self) -> None:
        import sys
        from unittest.mock import patch

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        with patch.dict(sys.modules, stubs), tempfile.TemporaryDirectory() as tmpdir:
            from apps.sled.launcher import generate_race_ini

            fake_cfg = MagicMock()
            fake_cfg.rig_id = "SR1"
            fake_cfg.default_car = "ks_ferrari_488_gt3"
            fake_cfg.local_ac_folder = tmpdir
            fake_cfg.orchestrator_ip = "192.168.108.10"

            with patch.dict(os.environ, {"USERPROFILE": tmpdir}, clear=False):
                ini_ext = generate_race_ini(
                    fake_cfg,
                    {
                        "car": "ks_abarth_595ss",
                        "track": "monza",
                        "use_server": True,
                        "server_ip": "192.168.108.10",
                        "server_port": 9600,
                        "server_http_port": 8080,
                        "server_name": "Ridge - Mason",
                        "use_csp_extended": True,
                    },
                )
                assert ini_ext is not None
                ext_text = Path(ini_ext).read_text(encoding="utf-8")
                self.assertIn("SERVER_NAME=Ridge - Mason\n", ext_text)
                self.assertIn("__CM_EXTENDED=1\n", ext_text)
                self.assertIn("__FEATURES=WEATHERFX_V1,SPECTATING_AWARE,LOWER_CLIENTS_SENDING_RATE,EMOJI", ext_text)

                ini_custom = generate_race_ini(
                    fake_cfg,
                    {
                        "car": "ks_abarth_595ss",
                        "track": "monza",
                        "use_server": True,
                        "server_ip": "192.168.108.10",
                        "server_port": 9600,
                        "server_http_port": 8080,
                        "server_name": "Ridge - Custom",
                        "use_csp_extended": True,
                        "csp_features": ["WEATHERFX_V1", "CUSTOM_FLAG", "WEATHERFX_V1"],
                    },
                )
                assert ini_custom is not None
                custom_text = Path(ini_custom).read_text(encoding="utf-8")
                self.assertIn("__FEATURES=WEATHERFX_V1,CUSTOM_FLAG", custom_text)

                ini_off = generate_race_ini(
                    fake_cfg,
                    {
                        "car": "ks_abarth_595ss",
                        "track": "monza",
                        "use_server": False,
                        "use_csp_extended": True,
                    },
                )
                assert ini_off is not None
                off_text = Path(ini_off).read_text(encoding="utf-8")
                self.assertIn("SERVER_NAME=Ridge-Link\n", off_text)
                self.assertIn("__CM_EXTENDED=0", off_text)
                self.assertNotIn("__FEATURES=", off_text)

                ini_kunos = generate_race_ini(
                    fake_cfg,
                    {
                        "car": "ks_abarth_595ss",
                        "track": "monza",
                        "use_server": True,
                        "server_name": "Ridge - Legacy",
                        "use_csp_extended": False,
                    },
                )
                assert ini_kunos is not None
                kunos_text = Path(ini_kunos).read_text(encoding="utf-8")
                self.assertIn("SERVER_NAME=Ridge - Legacy\n", kunos_text)
                self.assertIn("__CM_EXTENDED=0", kunos_text)
                self.assertNotIn("__FEATURES=", kunos_text)

    def test_ensure_weather_fx_ini_preserves_pure_lcs(self) -> None:
        import sys
        from unittest.mock import patch

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        with patch.dict(sys.modules, stubs), tempfile.TemporaryDirectory() as tmpdir:
            from apps.sled.launcher import _ensure_weather_fx_ini, generate_race_ini

            ext_dir = Path(tmpdir) / "Documents" / "Assetto Corsa" / "cfg" / "extension"
            wf_path = Path(_ensure_weather_fx_ini(str(ext_dir)))
            default_text = wf_path.read_text(encoding="utf-8")
            self.assertIn("[BASIC]\nENABLED=1\n", default_text)
            self.assertIn("[CONTROLLER]\nACTIVE=1\nIMPLEMENTATION=pure\n", default_text)

            pure_lcs = (
                "[BASIC]\n"
                "CONTROLLER='pureCtrl static'\n"
                "IMPLEMENTATION=Pure LCS\n"
                "\n"
                "[CONTROLLER]\n"
                "ACTIVE=0\n"
                "IMPLEMENTATION=pure\n"
                "\n"
                "[__PLUGINS]\n"
                "IMPLEMENTATION_SETTINGS=\n"
            )
            wf_path.write_text(pure_lcs, encoding="utf-8")

            fake_cfg = MagicMock()
            fake_cfg.rig_id = "SR4"
            fake_cfg.default_car = "ks_abarth_595ss"
            fake_cfg.local_ac_folder = tmpdir
            fake_cfg.orchestrator_ip = "192.168.108.100"
            with patch.dict(os.environ, {"USERPROFILE": tmpdir}, clear=False):
                generate_race_ini(fake_cfg, {"car": "ks_abarth_595ss", "track": "magione"})

            merged = wf_path.read_text(encoding="utf-8")
            self.assertIn("CONTROLLER='pureCtrl static'\n", merged)
            self.assertIn("IMPLEMENTATION=Pure LCS\n", merged)
            self.assertIn("ENABLED=1\n", merged)
            self.assertIn("ACTIVE=1\n", merged)
            self.assertIn("IMPLEMENTATION=pure\n", merged)
            self.assertIn("[__PLUGINS]\nIMPLEMENTATION_SETTINGS=\n", merged)
            self.assertEqual(merged.count("ENABLED="), 1)
            self.assertEqual(merged.count("ACTIVE="), 1)

    def test_command_handler_forwards_missing_launch_params(self) -> None:
        import sys
        from unittest.mock import patch

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        with patch.dict(sys.modules, stubs):
            from apps.sled.command_handler import CommandHandler

            agent = MagicMock()
            agent.status = "idle"
            agent.selected_car = None
            cfg = MagicMock()
            cfg.command_port = 5000
            cfg.orchestrator_ip = "192.168.108.10"

            handler = CommandHandler(agent, cfg)
            handler._dispatch(
                {
                    "action": "LAUNCH_RACE",
                    "car": "ks_abarth_595ss",
                    "track": "ks_nordschleife",
                    "track_layout": "nordschleife",
                    "penalties_enabled": True,
                    "allow_wrong_way": True,
                    "use_server": True,
                    "server_name": "Ridge - Mason",
                    "use_csp_extended": True,
                    "csp_features": ["WEATHERFX_V1", "EMOJI"],
                }
            )
            agent.launch_race.assert_called_once()
            forwarded = agent.launch_race.call_args[0][0]
            self.assertEqual(forwarded["track_layout"], "nordschleife")
            self.assertTrue(forwarded["penalties_enabled"])
            self.assertTrue(forwarded["allow_wrong_way"])
            self.assertEqual(forwarded["server_name"], "Ridge - Mason")
            self.assertTrue(forwarded["use_csp_extended"])
            self.assertEqual(forwarded["csp_features"], ["WEATHERFX_V1", "EMOJI"])

    def test_spectator_race_ini_csp_remote_fields(self) -> None:
        from unittest.mock import patch

        from apps.orchestrator.services.spectator import _generate_spectator_race_ini

        with tempfile.TemporaryDirectory() as tmpdir, patch.dict(os.environ, {"USERPROFILE": tmpdir}, clear=False):
            ini_path = _generate_spectator_race_ini(
                server_ip="127.0.0.1",
                server_port=9600,
                server_http_port=8080,
                track="monza",
                config_track="",
                car="ks_ferrari_488_gt3",
                sun_angle=48.0,
                server_name="Ridge - Mason",
                use_csp_extended=True,
            )
            text = Path(ini_path).read_text(encoding="utf-8")
            self.assertIn("SERVER_NAME=Ridge - Mason\n", text)
            self.assertIn("__CM_EXTENDED=1\n", text)
            self.assertIn("__FEATURES=WEATHERFX_V1,SPECTATING_AWARE,LOWER_CLIENTS_SENDING_RATE,EMOJI\n", text)

            ini_custom = _generate_spectator_race_ini(
                server_ip="127.0.0.1",
                server_port=9600,
                server_http_port=8080,
                track="monza",
                config_track="",
                car="ks_ferrari_488_gt3",
                sun_angle=48.0,
                server_name="Ridge - Mason",
                use_csp_extended=True,
                csp_features=["WEATHERFX_V1", "EMOJI"],
            )
            custom_text = Path(ini_custom).read_text(encoding="utf-8")
            self.assertIn("__FEATURES=WEATHERFX_V1,EMOJI\n", custom_text)

            ini_default = _generate_spectator_race_ini(
                server_ip="127.0.0.1",
                server_port=9600,
                server_http_port=8080,
                track="monza",
                config_track="",
                car="ks_ferrari_488_gt3",
                sun_angle=48.0,
            )
            default_text = Path(ini_default).read_text(encoding="utf-8")
            self.assertIn("SERVER_NAME=Ridge-Link\n", default_text)
            self.assertIn("__CM_EXTENDED=0\n", default_text)
            self.assertNotIn("__FEATURES=", default_text)

    def test_server_connection_info_fetches_and_falls_back_csp_features(self) -> None:
        from unittest.mock import patch

        from apps.orchestrator.services.acserver import ACServerInstance

        self.assertEqual(
            ACServerManager._extract_csp_features(
                {"features": ["WEATHERFX_V1", "EMOJI", "WEATHERFX_V1"], "extraFeatures": "SPECTATING_AWARE, EMOJI"}
            ),
            ["WEATHERFX_V1", "EMOJI", "SPECTATING_AWARE"],
        )
        self.assertEqual(
            ACServerManager._extract_csp_features({"cfeature": "WEATHERFX_V1,LOWER_CLIENTS_SENDING_RATE"}),
            ["WEATHERFX_V1", "LOWER_CLIENTS_SENDING_RATE"],
        )

        state = MagicMock()
        state.settings.content_folder = "/tmp/ac"
        manager = ACServerManager(state=state, ac_server_path="")

        alive_proc = MagicMock()
        alive_proc.poll.return_value = None

        # Live /INFO JSON response populates cached csp_features
        manager._servers["grp-live"] = ACServerInstance(
            group_id="grp-live",
            group_name="Live",
            port=9600,
            http_port=8080,
            process=alive_proc,
            backend="assettoserver",
            weather_fx_enabled=True,
        )
        fake_resp = MagicMock()
        fake_resp.read.return_value = b'{"features":["WEATHERFX_V1","SPECTATING_AWARE","EMOJI"]}'
        fake_resp.__enter__.return_value = fake_resp
        with patch("apps.orchestrator.services.acserver.urllib.request.urlopen", return_value=fake_resp), patch(
            "shared.utils.get_local_ip", return_value="192.168.108.100"
        ):
            info = manager.get_server_connection_info("grp-live")
        assert info is not None
        self.assertEqual(info["csp_features"], ["WEATHERFX_V1", "SPECTATING_AWARE", "EMOJI"])

        # Fallback when HTTP fails: WEATHERFX_V1 included iff weather_fx_enabled=True
        manager._servers["grp-wfx-on"] = ACServerInstance(
            group_id="grp-wfx-on",
            group_name="WfxOn",
            port=9601,
            http_port=8081,
            process=alive_proc,
            backend="assettoserver",
            weather_fx_enabled=True,
        )
        manager._servers["grp-wfx-off"] = ACServerInstance(
            group_id="grp-wfx-off",
            group_name="WfxOff",
            port=9602,
            http_port=8082,
            process=alive_proc,
            backend="assettoserver",
            weather_fx_enabled=False,
        )
        with patch("apps.orchestrator.services.acserver.urllib.request.urlopen", side_effect=OSError("refused")), patch(
            "shared.utils.get_local_ip", return_value="192.168.108.100"
        ):
            info_on = manager.get_server_connection_info("grp-wfx-on")
            info_off = manager.get_server_connection_info("grp-wfx-off")
        assert info_on is not None and info_off is not None
        self.assertEqual(
            info_on["csp_features"],
            ["WEATHERFX_V1", "SPECTATING_AWARE", "LOWER_CLIENTS_SENDING_RATE", "EMOJI"],
        )
        self.assertEqual(
            info_off["csp_features"],
            ["SPECTATING_AWARE", "LOWER_CLIENTS_SENDING_RATE", "EMOJI"],
        )


class TestOvertakeHudAndScript(unittest.TestCase):
    def test_render_overtake_lua_contents_and_syntax(self) -> None:
        import shutil
        import subprocess
        from apps.orchestrator.services.overtake_script import VALID_HUD_STYLES, render_overtake_lua

        distinct_mults: set[str] = set()
        for style in VALID_HUD_STYLES:
            for show_lb in (True, False):
                for penalties_on in (False, True):
                    lua = render_overtake_lua(
                        min_speed_kph=95,
                        show_leaderboard=show_lb,
                        style=style,
                        penalties_enabled=penalties_on,
                        session_id="a1b2c3d4",
                    )
                    self.assertNotIn("ac.storage", lua)
                    self.assertNotIn("flushPB", lua)
                    self.assertNotIn("pbDirty", lua)
                    for token in (
                        "function script.update(dt)",
                        "function script.drawUI()",
                        "ac.getCar(0)",
                        "REQUIRED_SPEED = 95",
                        "NO HESI!",
                        "NEAR MISS!",
                        "CLOSE CALL!",
                        "ONCOMING",
                        "PTS",
                        "Weight=",
                        "Black",
                        "ac.OnlineEvent",
                        'SESSION_ID = "a1b2c3d4"',
                        "corsaOvertakeV3_",
                        "sim.currentSessionIndex",
                        "CORNER CUT! SCORE RESET",
                        "wheelsOutside",
                        "pcall(drawHudContents,",
                        "ui.endTransparentWindow()",
                        f"SHOW_LEADERBOARD = {'true' if show_lb else 'false'}",
                        f"PENALTIES_ENABLED = {'true' if penalties_on else 'false'}",
                        f'HUD_STYLE = "{style}"',
                    ):
                        self.assertIn(token, lua, msg=f"style={style} lb={show_lb} pen={penalties_on} missing {token}")
                    self.assertNotIn("CORSA OVERTAKE   •   PB", lua)

                    # Track multBg line so we prove all 3 themes have distinct colors
                    mult_line = next(line.strip() for line in lua.splitlines() if line.strip().startswith("multBg = "))
                    distinct_mults.add(mult_line)

                    if shutil.which("luac"):
                        import re as _re

                        proc = subprocess.run(
                            ["luac", "-l", "-p", "-"],
                            input=lua,
                            text=True,
                            capture_output=True,
                            check=False,
                        )
                        self.assertEqual(proc.returncode, 0, msg=f"style={style} lb={show_lb} pen={penalties_on}: {proc.stderr}")
                        allowed_globals = {
                            "ac",
                            "math",
                            "pcall",
                            "rgbm",
                            "script",
                            "string",
                            "table",
                            "tonumber",
                            "tostring",
                            "type",
                            "ui",
                            "vec2",
                            "web",
                        }
                        used_globals = set(
                            _re.findall(r"(?:GETTABUP|SETTABUP)[^\n]*;\s*_ENV\s+\"([^\"]+)\"", proc.stdout)
                        )
                        unexpected = used_globals - allowed_globals
                        self.assertEqual(
                            unexpected,
                            set(),
                            msg=f"style={style} lb={show_lb} pen={penalties_on} unexpected globals: {sorted(unexpected)}",
                        )

        reported_lua = render_overtake_lua(
            style="nohesi",
            show_leaderboard=True,
            penalties_enabled=False,
            session_id="cafebabe",
            report_url="http://192.168.108.100:8000/api/leaderboard/overtake",
        )
        self.assertIn('REPORT_URL = "http://192.168.108.100:8000/api/leaderboard/overtake"', reported_lua)
        self.assertIn("isSpectatorName", reported_lua)
        self.assertIn('"spectator"', reported_lua)
        self.assertIn("screenW - winW - 24", reported_lua)
        self.assertIn("isAiOrTrafficCar", reported_lua)
        self.assertIn("ac.getDriverTeam", reported_lua)

        default_lua = render_overtake_lua()
        self.assertIn('SESSION_ID = ""', default_lua)
        self.assertIn('REPORT_URL = ""', default_lua)
        self.assertNotIn("ac.storage", default_lua)
        self.assertEqual(len(distinct_mults), 3)

    def test_overtake_lua_runtime_scoring_and_session_reset(self) -> None:
        import shutil
        import subprocess
        from apps.orchestrator.services.overtake_script import render_overtake_lua

        lua_bin = shutil.which("lua")
        if not lua_bin:
            self.skipTest("lua interpreter not installed")

        rendered = render_overtake_lua(
            min_speed_kph=80,
            show_leaderboard=True,
            style="nohesi",
            penalties_enabled=False,
            session_id="deadbeef",
        )
        harness = r"""
local logs = {}
local broadcasts = {}
local function strict_obj(tbl, label)
    return setmetatable(tbl, {
        __index = function(_, k)
            error(label .. " has no member named '" .. tostring(k) .. "'")
        end,
    })
end

function vec2(x, y) return { x = x or 0, y = y or 0 } end
function rgbm(r, g, b, mult) return { r = r or 0, g = g or 0, b = b or 0, mult = mult or 1 } end

local simData = {
    carsCount = 2,
    isInMainMenu = false,
    isPaused = false,
    isReplayActive = false,
    currentSessionIndex = 0,
    raceSessionType = 1,
    windowWidth = 1920,
}
local playerData = {
    isInPit = false,
    isInPitlane = false,
    speedKmh = 180.0,
    collidedWith = -1,
    collisionDepth = 0.0,
    wheelsOutside = 0,
    position = { x = 0.0, y = 0.0, z = 0.0 },
    look = { x = 0.0, y = 0.0, z = 1.0 },
    aabbSize = { x = 1.85 },
    driverName = "SR1",
}
local otherData = {
    isConnected = true,
    isActive = true,
    isAIControlled = true,
    isInPit = false,
    isInPitlane = false,
    speedKmh = 90.0,
    position = { x = 2.2, y = 0.0, z = 10.0 },
    look = { x = 0.0, y = 0.0, z = 1.0 },
    aabbSize = { x = 1.85 },
    driverName = "Traffic Car 1",
}
local simObj = strict_obj(simData, "ac.StateSim")
local playerObj = strict_obj(playerData, "ac.StateCar")
local otherObj = strict_obj(otherData, "ac.StateCar")

ac = {
    getSim = function() return simObj end,
    getCar = function(idx)
        if idx == 0 then return playerObj end
        if idx == 1 then return otherObj end
        return nil
    end,
    getDriverName = function(idx)
        if idx == 0 then return "SR1" end
        return "Traffic Car 1"
    end,
    getUI = function() return { windowSize = { x = 1920, y = 1080 } } end,
    log = function(msg) table.insert(logs, tostring(msg)) end,
    StructItem = {
        key = function(k) return k end,
        int32 = function() return "int32" end,
        int16 = function() return "int16" end,
    },
    OnlineEvent = function(schema, cb)
        return function(payload)
            table.insert(broadcasts, { score = payload.score, pb = payload.pb, combo10 = payload.combo10 })
        end
    end,
}
ui = {
    beginTransparentWindow = function() end,
    endTransparentWindow = function() end,
    drawRectFilled = function() end,
    drawRect = function() end,
    drawCircleFilled = function() end,
    drawTriangleFilled = function() end,
    dwriteDrawText = function() end,
    measureDWriteText = function() return vec2(60, 14) end,
    pushDWriteFont = function() return true end,
    popDWriteFont = function() end,
}
script = {}
"""
        runner = r"""
-- Advance past pitGrace (1.5s) and drive past traffic car (fwd: +10 -> 0 -> -5)
for step = 1, 35 do
    script.update(0.05)
end
otherData.position.z = 0.0
script.update(0.05)
otherData.position.z = -5.0
script.update(0.05)
script.drawUI()

assert(#logs == 0, "Unexpected ac.log errors: " .. table.concat(logs, "; "))
assert(#broadcasts > 0, "Expected at least one OnlineEvent broadcast")
local peak = broadcasts[#broadcasts]
assert(peak.score > 200 and peak.pb >= peak.score, string.format("Expected overtake score > 200, got score=%s pb=%s", tostring(peak.score), tostring(peak.pb)))

-- Simulate in-place AC session switch: currentSessionIndex 0 -> 1
simData.currentSessionIndex = 1
script.update(0.05)
assert(#logs == 0, "Unexpected ac.log errors after session switch: " .. table.concat(logs, "; "))
local afterReset = broadcasts[#broadcasts]
assert(afterReset.score == 0 and afterReset.pb == 0, string.format("Expected reset to 0/0, got score=%s pb=%s", tostring(afterReset.score), tostring(afterReset.pb)))
print(string.format("OK peak=%d reset=%d/%d", peak.score, afterReset.score, afterReset.pb))
"""
        full_lua = harness + "\n" + rendered + "\n" + runner
        proc = subprocess.run([lua_bin, "-"], input=full_lua, text=True, capture_output=True, check=False)
        self.assertEqual(proc.returncode, 0, msg=f"Lua runtime failed:\nstdout={proc.stdout}\nstderr={proc.stderr}")
        self.assertIn("OK peak=", proc.stdout)

    def test_overtake_hud_right_side_and_excludes_traffic_bots(self) -> None:
        import shutil
        import subprocess
        from apps.orchestrator.services.overtake_script import render_overtake_lua

        lua_bin = shutil.which("lua")
        if not lua_bin:
            self.skipTest("lua interpreter not installed")

        rendered = render_overtake_lua(
            min_speed_kph=80,
            show_leaderboard=True,
            style="nohesi",
            penalties_enabled=False,
            session_id="feed1234",
        )
        script_src = r"""
local logs = {}
local drawn = {}
local winPos = nil
local winSize = nil

local function strict_obj(tbl, label)
    return setmetatable(tbl, {
        __index = function(_, k)
            error(label .. " has no member named '" .. tostring(k) .. "'")
        end,
    })
end

function vec2(x, y) return { x = x or 0, y = y or 0 } end
function rgbm(r, g, b, mult) return { r = r or 0, g = g or 0, b = b or 0, mult = mult or 1 } end

local roster = {
    [0] = { name = "user1", team = "Ridge-Link", isAIControlled = false },
    [1] = { name = "user2", team = "Ridge-Link", isAIControlled = false },
    [2] = { name = "Aiden", team = "", isAIControlled = false },
    [3] = { name = "traffic13", team = "", isAIControlled = false },
    [4] = { name = "traffic26", team = "", isAIControlled = false },
    [5] = { name = "Traffic Car 4", team = "Traffic", isAIControlled = false },
    [6] = { name = "Civic Sedan", team = "Traffic", isAIControlled = false },
    [7] = { name = "Spectator", team = "Spectator", isAIControlled = false },
}
local cars = {}
for idx, r in pairs(roster) do
    cars[idx] = strict_obj({
        isConnected = true,
        isActive = true,
        isAIControlled = r.isAIControlled,
        isInPit = false,
        isInPitlane = false,
        speedKmh = 140.0,
        collidedWith = -1,
        collisionDepth = 0.0,
        wheelsOutside = 0,
        position = { x = 0.0, y = 0.0, z = 0.0 },
        look = { x = 0.0, y = 0.0, z = 1.0 },
        aabbSize = { x = 1.85 },
        driverName = r.name,
    }, "car" .. tostring(idx))
end
local simObj = strict_obj({
    carsCount = 8,
    isInMainMenu = false,
    isPaused = false,
    isReplayActive = false,
    currentSessionIndex = 0,
    raceSessionType = 1,
    windowWidth = 1920,
}, "ac.StateSim")

ac = {
    getSim = function() return simObj end,
    getCar = function(idx) return cars[idx] end,
    getDriverName = function(idx) return roster[idx] and roster[idx].name or "" end,
    getDriverTeam = function(idx) return roster[idx] and roster[idx].team or "" end,
    getUI = function() return { windowSize = { x = 1920, y = 1080 } } end,
    log = function(msg) table.insert(logs, tostring(msg)) end,
    StructItem = {
        key = function(k) return k end,
        int32 = function() return "int32" end,
        int16 = function() return "int16" end,
    },
    OnlineEvent = function() return function() end end,
}
ui = {
    beginTransparentWindow = function(_, pos, size)
        winPos = pos
        winSize = size
    end,
    endTransparentWindow = function() end,
    drawRectFilled = function() end,
    drawRect = function() end,
    drawCircleFilled = function() end,
    drawTriangleFilled = function() end,
    dwriteDrawText = function(text) table.insert(drawn, tostring(text)) end,
    measureDWriteText = function() return vec2(60, 14) end,
    pushDWriteFont = function() return true end,
    popDWriteFont = function() end,
}
script = {}
"""
        runner = r"""
script.drawUI()
assert(#logs == 0, "Unexpected ac.log errors: " .. table.concat(logs, "; "))
assert(winPos ~= nil and winSize ~= nil, "Window was not opened")
assert(winPos.x == 1456, "Expected winX=1456, got " .. tostring(winPos.x))
assert(winPos.y == 20, "Expected winY=20, got " .. tostring(winPos.y))
assert(winSize.x == 440, "Expected winW=440, got " .. tostring(winSize.x))
local joined = table.concat(drawn, " | ")
for _, keep in ipairs({ "user1", "user2", "Aiden", "Server Leaderboard" }) do
    assert(string.find(joined, keep, 1, true), "Missing expected text: " .. keep .. " in: " .. joined)
end
for _, drop in ipairs({ "traffic13", "traffic26", "Traffic Car", "Civic Sedan", "Spectator" }) do
    assert(not string.find(joined, drop, 1, true), "Unexpected bot text found: " .. drop .. " in: " .. joined)
end
print(string.format("OK x=%d y=%d w=%d h=%d", winPos.x, winPos.y, winSize.x, winSize.y))
"""
        proc = subprocess.run([lua_bin, "-"], input=script_src + "\n" + rendered + "\n" + runner, text=True, capture_output=True, check=False)
        self.assertEqual(proc.returncode, 0, msg=f"Lua runtime failed:\nstdout={proc.stdout}\nstderr={proc.stderr}")
        self.assertIn("OK x=1456 y=20 w=440", proc.stdout)

    def test_overtake_script_route_order_and_matching(self) -> None:
        import re

        server_py = (Path(__file__).resolve().parent.parent / "apps" / "orchestrator" / "routers" / "server.py").read_text(encoding="utf-8")
        routes = re.findall(r'@router\.get\("(/scripts/overtake[^"]*)"\)', server_py)
        self.assertEqual(
            routes,
            [
                "/scripts/overtake_{style}_lb{lb:int}_p{pen:int}_s{session_id}.lua",
                "/scripts/overtake_{style}_lb{lb:int}_p{pen:int}.lua",
                "/scripts/overtake_{style}_lb{lb:int}.lua",
                "/scripts/overtake.lua",
            ],
        )

        # Simulate Starlette path matching order with :int converters
        def _compile_starlette(tpl: str) -> re.Pattern[str]:
            pat = re.escape(tpl)
            pat = re.sub(r"\\\{(\w+):int\\\}", r"(?P<\1>[0-9]+)", pat)
            pat = re.sub(r"\\\{(\w+)\\\}", r"(?P<\1>[^/]+)", pat)
            return re.compile(f"^{pat}$")

        compiled = [(tpl, _compile_starlette(tpl)) for tpl in routes]

        def _match(path: str) -> tuple[str, dict[str, str]]:
            for tpl, rx in compiled:
                m = rx.match(path)
                if m:
                    return tpl, m.groupdict()
            raise AssertionError(f"No route matched {path}")

        self.assertEqual(
            _match("/scripts/overtake_nohesi_lb1_p0_sa1b2c3d4.lua"),
            (
                "/scripts/overtake_{style}_lb{lb:int}_p{pen:int}_s{session_id}.lua",
                {"style": "nohesi", "lb": "1", "pen": "0", "session_id": "a1b2c3d4"},
            ),
        )
        self.assertEqual(
            _match("/scripts/overtake_nohesi_lb1_p0.lua"),
            ("/scripts/overtake_{style}_lb{lb:int}_p{pen:int}.lua", {"style": "nohesi", "lb": "1", "pen": "0"}),
        )
        self.assertEqual(
            _match("/scripts/overtake_ridge_lb0_p1.lua"),
            ("/scripts/overtake_{style}_lb{lb:int}_p{pen:int}.lua", {"style": "ridge", "lb": "0", "pen": "1"}),
        )
        self.assertEqual(
            _match("/scripts/overtake_midnight_lb1.lua"),
            ("/scripts/overtake_{style}_lb{lb:int}.lua", {"style": "midnight", "lb": "1"}),
        )
        self.assertEqual(
            _match("/scripts/overtake.lua"),
            ("/scripts/overtake.lua", {}),
        )

    def test_render_csp_extra_options(self) -> None:
        self.assertEqual(ACServerManager._render_csp_extra_options(), "")

        both = ACServerManager._render_csp_extra_options(
            allow_wrong_way=True,
            disable_rain_physics=True,
            overtake_script_url="http://192.168.1.10:8000/api/server/scripts/overtake.lua",
            director_script_url="http://192.168.1.10:8000/api/server/scripts/director_auto_mix.lua",
            hide_label_car_ids=[8, 6, 7, 6],
        )
        self.assertIn("[EXTRA_RULES]\nALLOW_WRONG_WAY=1\nDISABLE_RAIN_PHYSICS=1", both)
        self.assertIn("[SPECIAL_CARS]\nHIDE_LABELS = 6, 7, 8", both)
        self.assertIn(
            "[SCRIPT_1]\nSCRIPT = 'http://192.168.1.10:8000/api/server/scripts/overtake.lua'\nREQUIRED = 0",
            both,
        )
        self.assertIn(
            "[SCRIPT_2]\nSCRIPT = 'http://192.168.1.10:8000/api/server/scripts/director_auto_mix.lua'\nREQUIRED = 0",
            both,
        )

        director_only = ACServerManager._render_csp_extra_options(
            director_script_url="http://192.168.1.10:8000/api/server/scripts/director_auto_mix.lua",
        )
        self.assertIn(
            "[SCRIPT_1]\nSCRIPT = 'http://192.168.1.10:8000/api/server/scripts/director_auto_mix.lua'\nREQUIRED = 0",
            director_only,
        )
        self.assertNotIn("[SCRIPT_2]", director_only)

    def test_start_server_writes_overtake_script_and_preview(self) -> None:
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            ac_root = root / "ac"
            (ac_root / "content" / "cars" / "valid_car" / "data").mkdir(parents=True)
            (ac_root / "content" / "tracks" / "monza" / "data").mkdir(parents=True)
            (ac_root / "content" / "tracks" / "monza" / "data" / "surfaces.ini").write_text(
                "[SURFACE_0]\nKEY=ROAD\n", encoding="utf-8"
            )

            as_dir = root / "as_bin"
            as_dir.mkdir(parents=True)
            exe_name = "AssettoServer.exe" if os.name == "nt" else "AssettoServer"
            exe_path = as_dir / exe_name
            exe_path.write_bytes(b"exe")

            work_dir = root / "servers"
            work_dir.mkdir(parents=True)

            state = MagicMock()
            state.settings.content_folder = str(ac_root)
            state.settings.server_backend = "assettoserver"
            state.settings.assettoserver_path = str(exe_path)
            state.settings.enable_csp = False
            state.settings.udp_plugin_base_port = 11000
            group = MagicMock()
            group.name = "Highway"
            group.rig_ids = []
            group.track = "monza"
            group.track_layout = None
            group.car_pool = ["valid_car"]
            group.traffic_car_pool = []
            group.ai_mode = "off"
            group.ai_count = 0
            group.ai_difficulty = 80
            group.traffic_density = 10
            group.traffic_max_speed_kph = 100
            group.traffic_aggression = 0.5
            group.traffic_two_way = False
            group.overtake_enabled = True
            group.weather_fx_enabled = False
            group.rain_grip_reduction = 0.15
            group.dynamic_weather = False
            group.weather_transition_sec = 180
            group.practice_enabled = True
            group.qualy_enabled = False
            group.race_enabled = False
            group.practice_time = 0
            group.qualy_time = 0
            group.race_laps = 10
            group.weather = "15"
            group.sun_angle = 48
            group.time_mult = 1
            group.unlimited_fuel = False
            group.damage_enabled = True
            group.penalties_enabled = False
            group.allow_wrong_way = False
            state.get_group.return_value = group

            manager = ACServerManager(state=state, ac_server_path=str(exe_path))
            manager._work_dir = str(work_dir)

            fake_proc = MagicMock()
            fake_proc.poll.return_value = None
            fake_proc.pid = 5555

            with patch("apps.orchestrator.services.acserver.subprocess.Popen", return_value=fake_proc), patch(
                "apps.orchestrator.services.acserver.time.sleep"
            ), patch("apps.orchestrator.services.acserver.ACServerUDPBridge.start", return_value=False), patch(
                "shared.utils.get_local_ip", return_value="192.168.108.100"
            ):
                res = manager.start_server(
                    group_id="grp-ov",
                    group_name="Highway",
                    track="monza",
                    cars=["valid_car"],
                    overtake_enabled=True,
                )
                preview = manager.preview_group_configs("grp-ov")

            import re as _re

            self.assertEqual(res["status"], "success")
            csp_opts = (work_dir / "grp-ov" / "cfg" / "csp_extra_options.ini").read_text(encoding="utf-8")
            m1 = _re.search(
                r"\[SCRIPT_1\]\nSCRIPT = 'http://192\.168\.108\.100:8000/api/server/scripts/overtake_nohesi_lb1_p0_s([0-9a-f]{8})\.lua'\nREQUIRED = 0",
                csp_opts,
            )
            self.assertIsNotNone(m1, msg=f"Unexpected csp_extra_options.ini:\n{csp_opts}")
            self.assertIn(
                "[SCRIPT_2]\nSCRIPT = 'http://192.168.108.100:8000/api/server/scripts/director_auto_mix.lua'\nREQUIRED = 0",
                csp_opts,
            )
            extra_yml = (work_dir / "grp-ov" / "cfg" / "extra_cfg.yml").read_text(encoding="utf-8")
            self.assertIn("MinimumCSPVersion: 1937", extra_yml)
            self.assertIn("EnableClientMessages: true", extra_yml)
            self.assertIn("[SCRIPT_1]", str(preview["csp_extra_options"]))
            self.assertIn("[SCRIPT_2]", str(preview["csp_extra_options"]))

            # Custom style + leaderboard disabled + penalties enabled emits variant URL with new session ID
            group.penalties_enabled = True
            with patch("apps.orchestrator.services.acserver.subprocess.Popen", return_value=fake_proc), patch(
                "apps.orchestrator.services.acserver.time.sleep"
            ), patch("apps.orchestrator.services.acserver.ACServerUDPBridge.start", return_value=False), patch(
                "shared.utils.get_local_ip", return_value="192.168.108.100"
            ):
                res_ridge = manager.start_server(
                    group_id="grp-ov",
                    group_name="Highway",
                    track="monza",
                    cars=["valid_car"],
                    overtake_enabled=True,
                    overtake_leaderboard_enabled=False,
                    overtake_hud_style="ridge",
                )
            self.assertEqual(res_ridge["status"], "success")
            csp_ridge = (work_dir / "grp-ov" / "cfg" / "csp_extra_options.ini").read_text(encoding="utf-8")
            m2 = _re.search(
                r"\[SCRIPT_1\]\nSCRIPT = 'http://192\.168\.108\.100:8000/api/server/scripts/overtake_ridge_lb0_p1_s([0-9a-f]{8})\.lua'\nREQUIRED = 0",
                csp_ridge,
            )
            self.assertIsNotNone(m2, msg=f"Unexpected csp_extra_options.ini:\n{csp_ridge}")
            self.assertIn(
                "[SCRIPT_2]\nSCRIPT = 'http://192.168.108.100:8000/api/server/scripts/director_auto_mix.lua'\nREQUIRED = 0",
                csp_ridge,
            )
            assert m1 is not None and m2 is not None
            self.assertNotEqual(m1.group(1), m2.group(1))
            group.penalties_enabled = False

            # Disabling overtake_enabled removes overtake script & EnableClientMessages while keeping director as [SCRIPT_1]
            with patch("apps.orchestrator.services.acserver.subprocess.Popen", return_value=fake_proc), patch(
                "apps.orchestrator.services.acserver.time.sleep"
            ), patch("apps.orchestrator.services.acserver.ACServerUDPBridge.start", return_value=False), patch(
                "shared.utils.get_local_ip", return_value="192.168.108.100"
            ):
                res_off = manager.start_server(
                    group_id="grp-ov",
                    group_name="Highway",
                    track="monza",
                    cars=["valid_car"],
                    overtake_enabled=False,
                )
            self.assertEqual(res_off["status"], "success")
            csp_off = (work_dir / "grp-ov" / "cfg" / "csp_extra_options.ini").read_text(encoding="utf-8")
            self.assertNotIn("overtake_", csp_off)
            self.assertIn(
                "[SCRIPT_1]\nSCRIPT = 'http://192.168.108.100:8000/api/server/scripts/director_auto_mix.lua'\nREQUIRED = 0",
                csp_off,
            )
            self.assertNotIn("[SCRIPT_2]", csp_off)
            extra_yml_off = (work_dir / "grp-ov" / "cfg" / "extra_cfg.yml").read_text(encoding="utf-8")
            self.assertNotIn("EnableClientMessages", extra_yml_off)


class TestOfflineAiScaling(unittest.TestCase):
    def test_scale_offline_ai_level_and_generate_race_ini(self) -> None:
        import sys
        from unittest.mock import patch

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        with patch.dict(sys.modules, stubs):
            from apps.sled.launcher import _scale_offline_ai_level, generate_race_ini

            self.assertEqual(_scale_offline_ai_level(0), 70)
            self.assertEqual(_scale_offline_ai_level(60), 88)
            self.assertEqual(_scale_offline_ai_level(100), 100)

            with tempfile.TemporaryDirectory() as tmpdir:
                cfg = MagicMock()
                cfg.rig_id = "SR1"
                cfg.default_car = "ks_abarth_595ss"
                cfg.local_ac_folder = tmpdir
                cfg.orchestrator_ip = "127.0.0.1"

                with patch.dict(os.environ, {"USERPROFILE": tmpdir}, clear=False):
                    rookie_path = generate_race_ini(
                        cfg,
                        {
                            "use_server": False,
                            "track": "monza",
                            "car": "ks_abarth_595ss",
                            "ai_count": 3,
                            "ai_difficulty": 0,
                        },
                    )
                    assert rookie_path is not None
                    rookie_ini = Path(rookie_path).read_text(encoding="utf-8")

                    pro_path = generate_race_ini(
                        cfg,
                        {
                            "use_server": False,
                            "track": "monza",
                            "car": "ks_abarth_595ss",
                            "ai_count": 3,
                            "ai_difficulty": 100,
                        },
                    )
                    assert pro_path is not None
                    pro_ini = Path(pro_path).read_text(encoding="utf-8")

                self.assertIn("\nAI_LEVEL=70\n", rookie_ini)
                self.assertIn("\nAI_LEVEL=100\n", pro_ini)
                for ini_text in (rookie_ini, pro_ini):
                    levels = [
                        int(line.split("=", 1)[1])
                        for line in ini_text.splitlines()
                        if line.startswith("AI_LEVEL=")
                    ]
                    self.assertTrue(levels)
                    for lvl in levels:
                        self.assertGreaterEqual(lvl, 70)
                        self.assertLessEqual(lvl, 100)


class TestGitAutoSyncAndCspSync(unittest.TestCase):
    def test_start_scripts_force_sync_origin_main(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        for name in ("START_ADMIN.bat", "START_RIG.bat"):
            text = (repo_root / name).read_text(encoding="utf-8")
            self.assertIn("git fetch origin main", text, msg=name)
            self.assertIn("git checkout -f -B main origin/main", text, msg=name)
            self.assertIn("git reset --hard origin/main", text, msg=name)
            self.assertNotIn("git pull --ff-only", text, msg=name)
            self.assertNotIn("git stash --include-untracked", text, msg=name)

    def test_detect_csp_version(self) -> None:
        from apps.orchestrator.services.content_scanner import detect_csp_version

        with tempfile.TemporaryDirectory() as tmpdir:
            ac_root = Path(tmpdir) / "assettocorsa"
            manifest = ac_root / "extension" / "config" / "data_manifest.ini"
            manifest.parent.mkdir(parents=True)
            manifest.write_text(
                '[VERSION]\nSHADERS_PATCH="0.3.1-preview10"\nBUILD=3950\n',
                encoding="utf-8",
            )
            (ac_root / "content").mkdir(parents=True)

            # Missing dwrite.dll -> installed=False
            missing_dll = detect_csp_version(str(ac_root))
            self.assertFalse(missing_dll["installed"])
            self.assertFalse(missing_dll["has_dwrite_dll"])
            self.assertTrue(missing_dll["has_extension_dir"])
            self.assertEqual(missing_dll["version"], "0.3.1-preview10")
            self.assertEqual(missing_dll["build"], "3950")

            # Add dwrite.dll -> installed=True from both AC root and content/
            (ac_root / "dwrite.dll").write_bytes(b"dll")
            info_root = detect_csp_version(str(ac_root))
            self.assertTrue(info_root["installed"])
            self.assertEqual(info_root["version"], "0.3.1-preview10")
            self.assertEqual(info_root["build"], "3950")

            info_content = detect_csp_version(str(ac_root / "content"))
            self.assertTrue(info_content["installed"])
            self.assertEqual(info_content["ac_root"], str(ac_root))
            self.assertEqual(info_content["version"], "0.3.1-preview10")

    def test_sync_mods_csp_weather_and_nested_content(self) -> None:
        import sys
        from unittest.mock import patch

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        with patch.dict(sys.modules, stubs), tempfile.TemporaryDirectory() as tmpdir:
            from apps.sled.config import SledConfig
            from apps.sled.launcher import sync_mods

            src = Path(tmpdir) / "admin_ac"
            dst = Path(tmpdir) / "rig_ac"
            (src / "content" / "cars" / "demo_car").mkdir(parents=True)
            (src / "content" / "weather" / "clear").mkdir(parents=True)
            (src / "extension" / "weather" / "Pure").mkdir(parents=True)
            (src / "system" / "cfg" / "ppfilters").mkdir(parents=True)
            (src / "system" / "cfg" / "ppfilters" / "pure.ini").write_text("", encoding="utf-8")
            (src / "apps" / "lua" / "PureConfig").mkdir(parents=True)
            (src / "dwrite.dll").write_bytes(b"dll")

            cfg = SledConfig(admin_shared_folder=str(src), local_ac_folder=str(dst))
            fake_ok = MagicMock(returncode=1)

            # 1) CSP + Weather together: skips duplicate extension/weather copy
            with patch("apps.sled.launcher.IS_WINDOWS", True), patch(
                "apps.sled.launcher.subprocess.run", return_value=fake_ok
            ) as mock_run:
                ok = sync_mods(
                    cfg,
                    sync_cars=False,
                    sync_tracks=False,
                    sync_csp=True,
                    sync_weather=True,
                )
            self.assertTrue(ok)
            cmds = [c.args[0] for c in mock_run.call_args_list]
            self.assertEqual(len(cmds), 5)
            self.assertEqual(cmds[0][:4], ["robocopy", str(src), str(dst), "dwrite.dll"])
            self.assertEqual(cmds[1][:3], ["robocopy", str(src / "extension"), str(dst / "extension")])
            self.assertEqual(cmds[2][:3], ["robocopy", str(src / "content" / "weather"), str(dst / "content" / "weather")])
            self.assertEqual(cmds[3][:3], ["robocopy", str(src / "system" / "cfg" / "ppfilters"), str(dst / "system" / "cfg" / "ppfilters")])
            self.assertEqual(cmds[4][:3], ["robocopy", str(src / "apps" / "lua"), str(dst / "apps" / "lua")])

            # 2) Nested content/cars resolved when source is AC root
            with patch("apps.sled.launcher.IS_WINDOWS", True), patch(
                "apps.sled.launcher.subprocess.run", return_value=fake_ok
            ) as mock_run_cars:
                ok_cars = sync_mods(cfg, sync_cars=True, sync_tracks=False)
            self.assertTrue(ok_cars)
            self.assertEqual(
                mock_run_cars.call_args_list[0].args[0][:3],
                ["robocopy", str(src / "content" / "cars"), str(dst / "content" / "cars")],
            )

            # 3) Missing dwrite.dll fails safely without invoking robocopy
            (src / "dwrite.dll").unlink()
            with patch("apps.sled.launcher.IS_WINDOWS", True), patch(
                "apps.sled.launcher.subprocess.run", return_value=fake_ok
            ) as mock_run_missing:
                ok_missing = sync_mods(cfg, sync_cars=False, sync_tracks=False, sync_csp=True)
            self.assertFalse(ok_missing)
            self.assertFalse(mock_run_missing.called)

    def test_sync_router_forwards_csp_weather_and_rig_filter(self) -> None:
        import asyncio
        import sys
        from unittest.mock import patch

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        with patch.dict(sys.modules, stubs):
            from apps.orchestrator.routers.settings import create_router

            fake_state = MagicMock()
            fake_state.settings.content_folder = r"\\ADMIN-PC\RidgeContent"
            fake_state.settings.sync_source_path = r"\\ADMIN-PC\RidgeContent"
            fake_state.settings.sync_target_path = r"C:\AC"
            fake_state.get_rigs.return_value = [
                {"rig_id": "SR1", "ip": "192.168.1.101"},
                {"rig_id": "SR2", "ip": "192.168.1.102"},
                {"rig_id": "KIOSK", "ip": "web-kiosk"},
            ]

            router = create_router(fake_state)
            sync_fn = router.routes["/sync"]
            bg = stubs["fastapi"].BackgroundTasks()  # type: ignore[attr-defined]
            res = asyncio.run(
                sync_fn(
                    bg,
                    {
                        "sync_cars": False,
                        "sync_tracks": False,
                        "sync_csp": True,
                        "sync_weather": True,
                        "rig_ids": ["SR2"],
                    },
                )
            )
            self.assertEqual(res["status"], "success")
            self.assertEqual(res["synced_rigs"], ["SR2"])
            self.assertTrue(res["sync_csp"])
            self.assertTrue(res["sync_weather"])
            self.assertEqual(len(bg.tasks), 1)
            dispatched_payload = bg.tasks[0][1][2]
            self.assertEqual(dispatched_payload["action"], "SYNC_MODS")
            self.assertEqual(dispatched_payload["rig_id"], "SR2")
            self.assertTrue(dispatched_payload["sync_csp"])
            self.assertTrue(dispatched_payload["sync_weather"])
            self.assertFalse(dispatched_payload["sync_cars"])
            self.assertFalse(dispatched_payload["sync_tracks"])


class TestSlotAllocationAndRainFx(unittest.TestCase):
    @staticmethod
    def _parse_entry_list(text: str) -> list[dict[str, str]]:
        blocks: list[dict[str, str]] = []
        current: dict[str, str] | None = None
        for line in text.splitlines():
            s = line.strip()
            if s.startswith("[CAR_") and s.endswith("]"):
                current = {}
                blocks.append(current)
            elif current is not None and "=" in s:
                k, v = s.split("=", 1)
                current[k.strip()] = v.strip()
        return blocks

    def _make_start_env(self, root: Path, cars: list[str]) -> tuple[MagicMock, ACServerManager, Path]:
        ac_root = root / "ac"
        for car in cars:
            (ac_root / "content" / "cars" / car / "data").mkdir(parents=True, exist_ok=True)
        (ac_root / "content" / "tracks" / "monza" / "data").mkdir(parents=True, exist_ok=True)
        (ac_root / "content" / "tracks" / "monza" / "data" / "surfaces.ini").write_text(
            "[SURFACE_0]\nKEY=ROAD\n", encoding="utf-8"
        )
        (ac_root / "content" / "tracks" / "monza" / "ai").mkdir(parents=True, exist_ok=True)
        (ac_root / "content" / "tracks" / "monza" / "ai" / "fast_lane.ai").write_bytes(b"ai")

        as_dir = root / "as_bin"
        as_dir.mkdir(parents=True, exist_ok=True)
        exe_name = "AssettoServer.exe" if os.name == "nt" else "AssettoServer"
        exe_path = as_dir / exe_name
        exe_path.write_bytes(b"exe")

        work_dir = root / "servers"
        work_dir.mkdir(parents=True, exist_ok=True)

        state = MagicMock()
        state.settings.content_folder = str(ac_root)
        state.settings.server_backend = "assettoserver"
        state.settings.assettoserver_path = str(exe_path)
        state.settings.enable_csp = True
        state.settings.udp_plugin_base_port = 11000
        state.get_rig.return_value = {"selected_car": "", "driver_name": ""}

        manager = ACServerManager(state=state, ac_server_path=str(exe_path))
        manager._work_dir = str(work_dir)
        return state, manager, work_dir

    def test_six_rig_mixed_cars_entry_list_has_spare_human_slots(self) -> None:
        from unittest.mock import patch

        pool_cars = ["car_a", "car_b"] + [f"unused_{i}" for i in range(10)]
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            state, manager, work_dir = self._make_start_env(root, pool_cars)

            group = MagicMock()
            group.name = "SixRigRace"
            group.rig_ids = [f"SR{i}" for i in range(1, 7)]
            group.track_layout = None
            group.ai_mode = "race"
            group.traffic_density = 10
            group.traffic_max_speed_kph = 100
            group.traffic_aggression = 0.5
            group.traffic_two_way = False
            group.traffic_car_pool = []
            group.overtake_enabled = False
            group.weather_fx_enabled = True
            group.rain_grip_reduction = 0.15
            group.dynamic_weather = False
            group.weather_transition_sec = 180
            group.practice_enabled = True
            group.qualy_enabled = False
            group.race_enabled = True
            group.allow_wrong_way = False
            group.unlimited_fuel = False
            group.damage_enabled = True
            group.penalties_enabled = False
            state.get_group.return_value = group

            rig_cars = {
                "SR1": "car_a",
                "SR2": "car_a",
                "SR3": "car_a",
                "SR4": "car_a",
                "SR5": "car_b",
                "SR6": "car_b",
            }
            fake_proc = MagicMock()
            fake_proc.poll.return_value = None
            fake_proc.pid = 7777

            with patch("apps.orchestrator.services.acserver.subprocess.Popen", return_value=fake_proc), patch(
                "apps.orchestrator.services.acserver.time.sleep"
            ), patch("apps.orchestrator.services.acserver.ACServerUDPBridge.start", return_value=False):
                res = manager.start_server(
                    group_id="grp-6",
                    group_name="SixRigRace",
                    track="monza",
                    cars=pool_cars,
                    ai_count=5,
                    max_clients=11,
                    rig_cars=rig_cars,
                )

            self.assertEqual(res["status"], "success")
            server_cfg = (work_dir / "grp-6" / "cfg" / "server_cfg.ini").read_text(encoding="utf-8")
            entry_text = (work_dir / "grp-6" / "cfg" / "entry_list.ini").read_text(encoding="utf-8")
            entries = self._parse_entry_list(entry_text)
            max_clients_val = int(
                next(line.split("=", 1)[1] for line in server_cfg.splitlines() if line.startswith("MAX_CLIENTS="))
            )
            self.assertGreaterEqual(max_clients_val, 17)  # 6 rigs + 6 spare + 5 AI
            self.assertEqual(max_clients_val, len(entries))

            human_entries = [e for e in entries if e.get("AI") == "none"]
            ai_entries = [e for e in entries if e.get("AI") == "fixed"]
            self.assertEqual(len(ai_entries), 5)
            self.assertEqual(len(human_entries), max_clients_val - 5)

            car_a_humans = [e for e in human_entries if e.get("MODEL") == "car_a"]
            car_b_humans = [e for e in human_entries if e.get("MODEL") == "car_b"]
            self.assertGreater(len(car_a_humans), 4)
            self.assertGreater(len(car_b_humans), 2)
            # Every spare slot uses an actual rig car rather than unused catalog cars
            self.assertTrue(all(e.get("MODEL") in ("car_a", "car_b") for e in human_entries))
            self.assertTrue(all(e.get("GUID", "") == "" for e in human_entries))

    def test_six_rig_traffic_mode_retains_spare_human_slots(self) -> None:
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            state, manager, work_dir = self._make_start_env(root, ["player_car", "traffic_car"])

            group = MagicMock()
            group.name = "SixRigTraffic"
            group.rig_ids = [f"SR{i}" for i in range(1, 7)]
            group.track_layout = None
            group.ai_mode = "traffic"
            group.traffic_density = 10
            group.traffic_max_speed_kph = 110
            group.traffic_aggression = 0.5
            group.traffic_two_way = False
            group.traffic_car_pool = ["traffic_car"]
            group.overtake_enabled = False
            group.weather_fx_enabled = True
            group.rain_grip_reduction = 0.15
            group.dynamic_weather = False
            group.weather_transition_sec = 180
            group.practice_enabled = False
            group.qualy_enabled = False
            group.race_enabled = False
            group.allow_wrong_way = False
            group.unlimited_fuel = False
            group.damage_enabled = True
            group.penalties_enabled = False
            state.get_group.return_value = group

            fake_proc = MagicMock()
            fake_proc.poll.return_value = None
            fake_proc.pid = 8888

            with patch("apps.orchestrator.services.acserver.subprocess.Popen", return_value=fake_proc), patch(
                "apps.orchestrator.services.acserver.time.sleep"
            ), patch("apps.orchestrator.services.acserver.ACServerUDPBridge.start", return_value=False):
                res = manager.start_server(
                    group_id="grp-tr",
                    group_name="SixRigTraffic",
                    track="monza",
                    cars=["player_car"],
                    ai_count=0,
                    max_clients=8,
                )

            self.assertEqual(res["status"], "success")
            entries = self._parse_entry_list(
                (work_dir / "grp-tr" / "cfg" / "entry_list.ini").read_text(encoding="utf-8")
            )
            human_entries = [e for e in entries if e.get("AI") == "none"]
            ai_entries = [e for e in entries if e.get("AI") == "fixed"]
            self.assertEqual(len(ai_entries), 10)
            self.assertGreaterEqual(len(human_entries), 12)  # 6 rigs + 6 spare

    def test_ai_race_bots_use_selected_car_preset_only(self) -> None:
        from unittest.mock import patch

        preset_cars = ["ferrari_488", "ferrari_laferrari"]
        other_cars = ["abarth_500", "fiat_tiny"]
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            state, manager, work_dir = self._make_start_env(root, preset_cars + other_cars)

            group = MagicMock()
            group.name = "FerrariCup"
            group.rig_ids = ["SR1", "SR2"]
            group.track_layout = None
            group.ai_mode = "race"
            group.traffic_density = 10
            group.traffic_max_speed_kph = 100
            group.traffic_aggression = 0.5
            group.traffic_two_way = False
            group.traffic_car_pool = []
            group.overtake_enabled = False
            group.weather_fx_enabled = True
            group.rain_grip_reduction = 0.15
            group.dynamic_weather = False
            group.weather_transition_sec = 180
            group.practice_enabled = True
            group.qualy_enabled = False
            group.race_enabled = True
            group.allow_wrong_way = False
            group.unlimited_fuel = False
            group.damage_enabled = True
            group.penalties_enabled = False
            state.get_group.return_value = group

            fake_proc = MagicMock()
            fake_proc.poll.return_value = None
            fake_proc.pid = 9999

            with patch("apps.orchestrator.services.acserver.subprocess.Popen", return_value=fake_proc), patch(
                "apps.orchestrator.services.acserver.time.sleep"
            ), patch("apps.orchestrator.services.acserver.ACServerUDPBridge.start", return_value=False):
                res = manager.start_server(
                    group_id="grp-ferrari",
                    group_name="FerrariCup",
                    track="monza",
                    cars=preset_cars,
                    ai_count=6,
                    rig_cars={"SR1": "abarth_500", "SR2": "ferrari_488"},
                )

            self.assertEqual(res["status"], "success")
            entries = self._parse_entry_list(
                (work_dir / "grp-ferrari" / "cfg" / "entry_list.ini").read_text(encoding="utf-8")
            )
            ai_entries = [e for e in entries if e.get("AI") == "fixed"]
            self.assertEqual(len(ai_entries), 6)
            self.assertTrue(
                all(e.get("MODEL") in preset_cars for e in ai_entries),
                msg=f"Unexpected AI cars: {[e.get('MODEL') for e in ai_entries]}",
            )
            # Human override car is still included so SR1 can join
            self.assertIn("abarth_500", [e.get("MODEL") for e in entries if e.get("AI") == "none"])
            # Race bots keep nametags visible (no HIDE_LABELS section)
            csp_opts_race_path = work_dir / "grp-ferrari" / "cfg" / "csp_extra_options.ini"
            if csp_opts_race_path.exists():
                self.assertNotIn("HIDE_LABELS", csp_opts_race_path.read_text(encoding="utf-8"))

    def test_multiplayer_launch_race_staggers_rig_dispatch(self) -> None:
        import asyncio
        import sys
        from unittest.mock import patch

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        with patch.dict(sys.modules, stubs), tempfile.TemporaryDirectory() as tmpdir:
            from apps.orchestrator.routers.commands import create_router
            from apps.orchestrator.state import AppState
            from shared.models import Command

            state = AppState(data_dir=tmpdir)
            group = state.create_group(name="StaggerTest", mode="multiplayer")
            for idx in range(1, 4):
                rid = f"SR{idx}"
                state.upsert_rig(rid, {"ip": f"192.168.108.{100 + idx}", "status": "idle"})
                state.add_rig_to_group(group.id, rid)

            router = create_router(state)
            send_group_cmd = router.routes["/command/group/{group_id}"]
            bg_launch = stubs["fastapi"].BackgroundTasks()  # type: ignore[attr-defined]
            bg_kill = stubs["fastapi"].BackgroundTasks()  # type: ignore[attr-defined]

            with patch("apps.orchestrator.routers.commands.dispatch_command") as mock_disp:
                asyncio.run(
                    send_group_cmd(
                        group.id,
                        Command(rig_id="GROUP", action="LAUNCH_RACE", track="monza"),
                        bg_launch,
                    )
                )
                asyncio.run(
                    send_group_cmd(
                        group.id,
                        Command(rig_id="GROUP", action="KILL_RACE", track="monza"),
                        bg_kill,
                    )
                )
                launch_dispatch_tasks = [
                    t for t in bg_launch.tasks
                    if t[0] is mock_disp or getattr(t[0], "__name__", "") == "_dispatch_command_delayed"
                ]
                kill_dispatch_tasks = [
                    t for t in bg_kill.tasks
                    if t[0] is mock_disp or getattr(t[0], "__name__", "") == "_dispatch_command_delayed"
                ]
                self.assertEqual(len(launch_dispatch_tasks), 3)
                # First rig dispatches immediately; rigs 2 and 3 use delayed helper (0.35s, 0.70s)
                self.assertIs(launch_dispatch_tasks[0][0], mock_disp)
                self.assertEqual(launch_dispatch_tasks[1][0].__name__, "_dispatch_command_delayed")
                self.assertEqual(launch_dispatch_tasks[1][1][3], 0.35)
                self.assertEqual(launch_dispatch_tasks[2][0].__name__, "_dispatch_command_delayed")
                self.assertEqual(launch_dispatch_tasks[2][1][3], 0.7)
                # KILL_RACE dispatches directly with zero delay for every rig
                self.assertEqual(len(kill_dispatch_tasks), 3)
                for fn, _args, _kwargs in kill_dispatch_tasks:
                    self.assertIs(fn, mock_disp)

    def test_ensure_rain_fx_ini_and_offline_weather_type(self) -> None:
        import sys
        from unittest.mock import patch

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        with patch.dict(sys.modules, stubs), tempfile.TemporaryDirectory() as tmpdir:
            from apps.sled.launcher import _ensure_rain_fx_ini, generate_race_ini

            ext_dir = Path(tmpdir) / "ext"
            # 1) Creates [BASIC] ENABLED=1 when missing
            p = Path(_ensure_rain_fx_ini(str(ext_dir)))
            self.assertEqual(p.read_text(encoding="utf-8"), "[BASIC]\nENABLED=1\n")

            # 2) Flips ENABLED=0 -> ENABLED=1 and preserves custom sections
            p.write_text(
                "[BASIC]\nENABLED=0\nCUSTOM_FLAG=1\n\n[RAIN]\nDROP_DENSITY=2.0\n",
                encoding="utf-8",
            )
            _ensure_rain_fx_ini(str(ext_dir))
            updated = p.read_text(encoding="utf-8")
            self.assertIn("ENABLED=1\n", updated)
            self.assertNotIn("ENABLED=0", updated)
            self.assertIn("CUSTOM_FLAG=1", updated)
            self.assertIn("[RAIN]\nDROP_DENSITY=2.0", updated)

            # 3) generate_race_ini writes TYPE=7 for rain and generates rain_fx.ini
            cfg = MagicMock()
            cfg.rig_id = "SR1"
            cfg.default_car = "ks_abarth_595ss"
            cfg.local_ac_folder = tmpdir
            cfg.orchestrator_ip = "127.0.0.1"
            with patch.dict(os.environ, {"USERPROFILE": tmpdir}, clear=False):
                ini_path = generate_race_ini(
                    cfg,
                    {
                        "use_server": False,
                        "track": "monza",
                        "car": "ks_abarth_595ss",
                        "weather": "7",
                    },
                )
            assert ini_path is not None
            ini_text = Path(ini_path).read_text(encoding="utf-8")
            self.assertIn("[WEATHER]\nNAME=sol_42_thunderstorm\nGRAPHICS=sol_42_thunderstorm\nCONTROLLER=pure\nTYPE=7", ini_text)
            generated_rain_fx = Path(ini_path).parent / "extension" / "rain_fx.ini"
            self.assertTrue(generated_rain_fx.is_file())
            self.assertIn("[BASIC]\nENABLED=1", generated_rain_fx.read_text(encoding="utf-8"))

    def test_check_track_ai_support_detects_aip_track_mismatch_and_match(self) -> None:
        import zipfile
        from apps.orchestrator.services.content_scanner import check_track_ai_support, scan_tracks

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            track_dir = root / "content" / "tracks" / "shuto_revival_project_beta"
            layout_dir = track_dir / "shibaura_pa"
            layout_ai = layout_dir / "ai"
            layout_ai.mkdir(parents=True)
            ui_layout = track_dir / "ui" / "shibaura_pa"
            ui_layout.mkdir(parents=True)
            (ui_layout / "ui_track.json").write_text('{"name": "Shibaura PA"}', encoding="utf-8")

            aip_path = layout_ai / "fast_lane.aip"
            # 1) Matching Track in ZIP config.yml
            with zipfile.ZipFile(aip_path, "w") as zf:
                zf.writestr("config.yml", "Track: shuto_revival_project_beta\n")
                zf.writestr("fast_lane.ai", b"dummy")
            match_res = check_track_ai_support(str(root), "shuto_revival_project_beta", "shibaura_pa")
            self.assertTrue(match_res["has_ai_spline"])
            self.assertTrue(match_res["ai_spline_valid"])
            self.assertIsNone(match_res["ai_spline_mismatch"])
            self.assertIsNone(match_res["ai_spline_error"])

            # 2) Mismatched quoted Track with inline comment in ZIP config.yml
            with zipfile.ZipFile(aip_path, "w") as zf:
                zf.writestr(
                    "config.yml",
                    'Nested:\n  Track: wrong_nested_value\nTrack: "shutoko_revival_project_094_ptb1" # comment\n',
                )
                zf.writestr("fast_lane.ai", b"dummy")
            mismatch_res = check_track_ai_support(str(root), "shuto_revival_project_beta", "shibaura_pa")
            self.assertTrue(mismatch_res["has_ai_spline"])
            self.assertFalse(mismatch_res["ai_spline_valid"])
            self.assertEqual(mismatch_res["ai_spline_mismatch"], "shutoko_revival_project_094_ptb1")
            self.assertEqual(mismatch_res["ai_spline_mismatch_file"], "ai/fast_lane.aip")
            self.assertIn("shutoko_revival_project_094_ptb1", str(mismatch_res["ai_spline_error"]))

            scanned = scan_tracks(str(root))
            srp = next(t for t in scanned if t.id == "shuto_revival_project_beta")
            self.assertTrue(srp.has_ai_spline)
            self.assertFalse(srp.ai_spline_valid)
            self.assertEqual(srp.ai_spline_mismatch, "shutoko_revival_project_094_ptb1")
            lay = next(l for l in srp.layouts if l["id"] == "shibaura_pa")
            self.assertFalse(lay["ai_spline_valid"])
            self.assertEqual(lay["ai_spline_mismatch"], "shutoko_revival_project_094_ptb1")

            # 3) Non-zip dummy bytes stay valid (preserves synthetic fixture compatibility)
            aip_path.write_bytes(b"fake-aip")
            dummy_res = check_track_ai_support(str(root), "shuto_revival_project_beta", "shibaura_pa")
            self.assertTrue(dummy_res["has_ai_spline"])
            self.assertTrue(dummy_res["ai_spline_valid"])
            self.assertIsNone(dummy_res["ai_spline_mismatch"])

    def test_start_server_auto_disables_ai_on_mismatched_aip_and_prunes_stale_aip(self) -> None:
        import zipfile
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            state, manager, work_dir = self._make_start_env(root, ["player_car", "traffic_car"])
            state.settings.enable_csp = False
            track_ai = root / "ac" / "content" / "tracks" / "shuto_revival_project_beta" / "ai"
            track_ai.mkdir(parents=True, exist_ok=True)
            bad_aip = track_ai / "fast_lane.aip"
            with zipfile.ZipFile(bad_aip, "w") as zf:
                zf.writestr("config.yml", "Track: shutoko_revival_project_094_ptb1\n")
                zf.writestr("fast_lane.ai", b"dummy")

            group = MagicMock()
            group.name = "SRPTest"
            group.rig_ids = ["SR1"]
            group.track_layout = None
            group.ai_mode = "traffic"
            group.traffic_density = 10
            group.traffic_max_speed_kph = 110
            group.traffic_aggression = 0.5
            group.traffic_two_way = False
            group.traffic_car_pool = ["traffic_car"]
            group.overtake_enabled = False
            group.weather_fx_enabled = False
            group.rain_grip_reduction = 0.15
            group.dynamic_weather = False
            group.weather_transition_sec = 180
            group.practice_enabled = True
            group.qualy_enabled = False
            group.race_enabled = False
            group.allow_wrong_way = False
            group.unlimited_fuel = False
            group.damage_enabled = True
            group.penalties_enabled = False
            state.get_group.return_value = group

            fake_proc = MagicMock()
            fake_proc.poll.return_value = None
            fake_proc.pid = 6543

            with patch("apps.orchestrator.services.acserver.subprocess.Popen", return_value=fake_proc), patch(
                "apps.orchestrator.services.acserver.time.sleep"
            ), patch("apps.orchestrator.services.acserver.ACServerUDPBridge.start", return_value=False):
                res = manager.start_server(
                    group_id="grp-srp",
                    group_name="SRPTest",
                    track="shuto_revival_project_beta",
                    cars=["player_car"],
                    ai_mode="traffic",
                    ai_count=10,
                )

            self.assertEqual(res["status"], "success")
            self.assertEqual(res["ai_mode"], "off")
            self.assertEqual(res["ai_count"], 0)
            self.assertIn("shutoko_revival_project_094_ptb1", str(res.get("ai_warning", "")))
            extra_cfg = (work_dir / "grp-srp" / "cfg" / "extra_cfg.yml").read_text(encoding="utf-8")
            self.assertIn("EnableAi: false", extra_cfg)

            # Confirm mismatched .aip was synced, then replace it in master content and prune stale files
            server_dir = work_dir / "grp-srp"
            dst_ai = server_dir / "content" / "tracks" / "shuto_revival_project_beta" / "ai"
            self.assertTrue((dst_ai / "fast_lane.aip").is_file())
            cache_dir = server_dir / "cache"
            cache_dir.mkdir(parents=True, exist_ok=True)
            stale_cache = cache_dir / "OLD.aic1"
            stale_cache.write_bytes(b"cache")

            bad_aip.unlink()
            (track_ai / "fast_lane.ai").write_bytes(b"fixed-spline")
            manager._sync_server_content(
                str(server_dir),
                ["player_car"],
                "shuto_revival_project_beta",
                enable_csp=False,
            )
            self.assertFalse((dst_ai / "fast_lane.aip").exists())
            self.assertTrue((dst_ai / "fast_lane.ai").is_file())
            self.assertFalse(stale_cache.exists())

    def test_large_car_pool_samples_capped_unique_ai_models_and_slim_syncs(self) -> None:
        from unittest.mock import patch

        all_40_cars = [f"car_{i:02d}" for i in range(40)]
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            state, manager, work_dir = self._make_start_env(root, all_40_cars)
            state.settings.enable_csp = False

            # Populate server-required + client-only files for every car
            cars_root = root / "ac" / "content" / "cars"
            for cid in all_40_cars:
                cdir = cars_root / cid
                (cdir / "data.acd").write_bytes(b"acd")
                (cdir / "collider.kn5").write_bytes(b"collider")
                (cdir / "ui").mkdir(parents=True, exist_ok=True)
                (cdir / "ui" / "ui_car.json").write_text(f'{{"name": "{cid}"}}', encoding="utf-8")
                (cdir / "skins" / "default").mkdir(parents=True, exist_ok=True)
                (cdir / "skins" / "default" / "livery.dds").write_bytes(b"huge-skin")
                (cdir / "sfx").mkdir(parents=True, exist_ok=True)
                (cdir / "sfx" / "engine.bank").write_bytes(b"huge-audio")
                (cdir / "body_lod0.kn5").write_bytes(b"huge-mesh")

            group = MagicMock()
            group.name = "SRPBright"
            group.rig_ids = ["SR1"]
            group.track_layout = None
            group.ai_mode = "traffic"
            group.traffic_density = 16
            group.traffic_max_speed_kph = 120
            group.traffic_aggression = 0.75
            group.traffic_two_way = False
            group.traffic_car_pool = []
            group.overtake_enabled = False
            group.weather_fx_enabled = False
            group.rain_grip_reduction = 0.15
            group.dynamic_weather = False
            group.weather_transition_sec = 180
            group.practice_enabled = True
            group.qualy_enabled = False
            group.race_enabled = False
            group.allow_wrong_way = False
            group.unlimited_fuel = False
            group.damage_enabled = True
            group.penalties_enabled = False
            state.get_group.return_value = group

            fake_proc = MagicMock()
            fake_proc.poll.return_value = None
            fake_proc.pid = 7070

            with patch("apps.orchestrator.services.acserver.subprocess.Popen", return_value=fake_proc), patch(
                "apps.orchestrator.services.acserver.time.sleep"
            ), patch("apps.orchestrator.services.acserver.ACServerUDPBridge.start", return_value=False):
                res = manager.start_server(
                    group_id="grp-big",
                    group_name="SRPBright",
                    track="monza",
                    cars=all_40_cars,
                    ai_mode="traffic",
                    ai_count=30,
                    rig_cars={"SR1": "car_00"},
                )

            self.assertEqual(res["status"], "success")
            server_dir = work_dir / "grp-big"
            entry_text = (server_dir / "cfg" / "entry_list.ini").read_text(encoding="utf-8")
            entries = self._parse_entry_list(entry_text)
            ai_entries = [e for e in entries if e.get("AI") == "fixed"]
            self.assertEqual(len(ai_entries), 30)
            unique_ai_models = {e["MODEL"] for e in ai_entries}
            self.assertEqual(len(unique_ai_models), ACServerManager.MAX_UNIQUE_AI_CAR_MODELS)

            active_models = {e["MODEL"] for e in entries}
            self.assertLessEqual(len(active_models), ACServerManager.MAX_UNIQUE_AI_CAR_MODELS + 1)

            server_cfg = (server_dir / "cfg" / "server_cfg.ini").read_text(encoding="utf-8")
            cars_line = next(line.split("=", 1)[1] for line in server_cfg.splitlines() if line.startswith("CARS="))
            self.assertEqual(set(cars_line.split(";")), active_models)
            self.assertEqual(set(res["validated_cars"]), active_models)  # type: ignore[arg-type]

            synced_cars_root = server_dir / "content" / "cars"
            synced_dirs = {p.name for p in synced_cars_root.iterdir() if p.is_dir()}
            self.assertEqual(synced_dirs, active_models)
            for cid in synced_dirs:
                dst_c = synced_cars_root / cid
                self.assertTrue((dst_c / "data.acd").is_file())
                self.assertTrue((dst_c / "collider.kn5").is_file())
                self.assertTrue((dst_c / "ui" / "ui_car.json").is_file())
                self.assertFalse((dst_c / "skins").exists())
                self.assertFalse((dst_c / "sfx").exists())
                self.assertFalse((dst_c / "body_lod0.kn5").exists())

            extra_cfg = (server_dir / "cfg" / "extra_cfg.yml").read_text(encoding="utf-8")
            self.assertIn("SplineHeightOffsetMeters: 0.0", extra_cfg)

            csp_opts = (server_dir / "cfg" / "csp_extra_options.ini").read_text(encoding="utf-8")
            expected_labels = ", ".join(str(i) for i in range(1, 31))
            self.assertIn(f"[SPECIAL_CARS]\nHIDE_LABELS = {expected_labels}", csp_opts)

    def test_server_router_runs_start_and_stop_off_event_loop(self) -> None:
        import asyncio
        import sys
        from unittest.mock import patch

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        with patch.dict(sys.modules, stubs), tempfile.TemporaryDirectory() as tmpdir:
            from apps.orchestrator.routers import server as server_router
            from apps.orchestrator.state import AppState

            state = AppState(data_dir=tmpdir)
            group = state.create_group(name="AsyncTest", mode="multiplayer")
            router = server_router.create_router(state)
            start_ep = router.routes["/start"]
            stop_ep = router.routes["/stop/{group_id}"]
            stop_all_ep = router.routes["/stop-all"]

            calls: list[object] = []

            async def _fake_to_thread(fn: object, *args: object, **kwargs: object) -> object:
                calls.append(fn)
                return fn(*args, **kwargs)  # type: ignore[operator]

            req = server_router.StartServerRequest(group_id=group.id, track="monza", cars=["car_a"])
            with patch.object(server_router.asyncio, "to_thread", side_effect=_fake_to_thread), patch.object(
                server_router._manager, "start_server", return_value={"status": "success"}
            ) as mock_start, patch.object(
                server_router._manager, "stop_server", return_value={"status": "success"}
            ) as mock_stop, patch.object(
                server_router._manager, "stop_all", return_value=None
            ) as mock_stop_all:
                res_start = asyncio.run(start_ep(req))
                res_stop = asyncio.run(stop_ep(group.id))
                res_stop_all = asyncio.run(stop_all_ep())

            self.assertEqual(res_start["status"], "success")
            self.assertEqual(res_stop["status"], "success")
            self.assertEqual(res_stop_all["status"], "success")
            self.assertEqual(calls, [mock_start, mock_stop, mock_stop_all])


class TestFreeplayCleanupLobbyAndDirector(unittest.TestCase):
    def test_freeplay_and_all_sessions_off_use_two_hour_practice(self) -> None:
        import sys
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmpdir:
            mgr = ACServerManager(state=MagicMock(), ac_server_path=None)
            cfg_dir = Path(tmpdir) / "cfg"
            cfg_dir.mkdir(parents=True)

            # 1) Explicit freeplay=True on AssettoServer -> 120-min Practice + INFINITE=1
            res_fp = mgr._write_server_cfg(
                config_dir=str(cfg_dir),
                name="FreeplayTest",
                track="monza",
                cars=["car_a"],
                udp_port=9600,
                tcp_port=9600,
                http_port=8080,
                race_laps=10,
                practice_time=5,
                qualy_time=10,
                max_clients=8,
                weather="15",
                practice_enabled=False,
                qualy_enabled=True,
                race_enabled=True,
                is_assettoserver=True,
                freeplay=True,
            )
            assert res_fp is not None
            fp_text = res_fp
            self.assertIn("[PRACTICE]\nNAME=Practice\nTIME=120\nIS_OPEN=1\nINFINITE=1", fp_text)
            self.assertNotIn("[QUALIFY]", fp_text)
            self.assertNotIn("[RACE]", fp_text)

            # 2) All sessions off on Kunos -> 120-min Practice (no INFINITE)
            res_all_off = mgr._write_server_cfg(
                config_dir=str(cfg_dir),
                name="AllOffTest",
                track="monza",
                cars=["car_a"],
                udp_port=9600,
                tcp_port=9600,
                http_port=8080,
                race_laps=10,
                practice_time=5,
                qualy_time=10,
                max_clients=8,
                weather="15",
                practice_enabled=False,
                qualy_enabled=False,
                race_enabled=False,
                is_assettoserver=False,
                freeplay=False,
            )
            assert res_all_off is not None
            all_off_text = res_all_off
            self.assertIn("[PRACTICE]\nNAME=Practice\nTIME=120\nIS_OPEN=1", all_off_text)
            self.assertNotIn("INFINITE=1", all_off_text)
            self.assertNotIn("[QUALIFY]", all_off_text)
            self.assertNotIn("[RACE]", all_off_text)

            # 3) Normal traffic mode without freeplay preserves TIME=90 when practice_time=0
            res_tr = mgr._write_server_cfg(
                config_dir=str(cfg_dir),
                name="TrafficTest",
                track="monza",
                cars=["car_a"],
                udp_port=9600,
                tcp_port=9600,
                http_port=8080,
                race_laps=10,
                practice_time=0,
                qualy_time=0,
                max_clients=8,
                weather="15",
                practice_enabled=True,
                qualy_enabled=False,
                race_enabled=False,
                ai_mode="traffic",
                is_assettoserver=True,
                freeplay=False,
            )
            assert res_tr is not None
            self.assertIn("TIME=90", res_tr)

            # 4) Offline solo generate_race_ini(freeplay=True) writes 120-min Freeplay session
            stubs = TestDiscordDeduplication._ensure_framework_modules()
            with patch.dict(sys.modules, stubs):
                from apps.sled.launcher import generate_race_ini

                cfg = MagicMock()
                cfg.rig_id = "SR1"
                cfg.default_car = "car_a"
                cfg.local_ac_folder = tmpdir
                cfg.orchestrator_ip = "127.0.0.1"
                with patch.dict(os.environ, {"USERPROFILE": tmpdir}, clear=False):
                    ini_path = generate_race_ini(
                        cfg,
                        {
                            "use_server": False,
                            "track": "monza",
                            "car": "car_a",
                            "freeplay": True,
                            "race_laps": 10,
                            "race_time": 5,
                        },
                    )
                assert ini_path is not None
                solo_ini = Path(ini_path).read_text(encoding="utf-8")
                self.assertIn("NAME=Freeplay", solo_ini)
                self.assertIn("TYPE=1", solo_ini)
                self.assertIn("DURATION_MINUTES=120", solo_ini)
                self.assertIn("SPAWN_SET=PIT", solo_ini)

    def test_storage_cleanup_orchestrator_rig_and_stale_server_content(self) -> None:
        from shared.cleanup import cleanup_orchestrator_storage, cleanup_rig_storage

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            # Orchestrator cleanup: removes orphaned server dir, active results/*.bak, rotated logs, trims crash log
            servers_dir = root / "data" / "servers"
            active_dir = servers_dir / "active-grp"
            orphan_dir = servers_dir / "old-grp"
            (active_dir / "results").mkdir(parents=True)
            (active_dir / "results" / "old_session.json").write_text("{}", encoding="utf-8")
            (active_dir / "cfg").mkdir(parents=True)
            (active_dir / "cfg" / "server_cfg.ini").write_text("[SERVER]\n", encoding="utf-8")
            (active_dir / "cfg" / "server_cfg.ini.bak").write_text("bak", encoding="utf-8")
            (orphan_dir / "cfg").mkdir(parents=True)
            (orphan_dir / "cfg" / "server_cfg.ini").write_text("stale", encoding="utf-8")
            (root / "logs").mkdir(parents=True)
            (root / "logs" / "ridge.log").write_text("current", encoding="utf-8")
            (root / "logs" / "ridge.log.1").write_text("old1", encoding="utf-8")
            (root / "ridge_crash.log").write_bytes(b"X" * (600 * 1024))

            summary_orch = cleanup_orchestrator_storage(
                repo_root=root,
                active_group_ids={"active-grp"},
                servers_dir=servers_dir,
            )
            self.assertEqual(summary_orch["orphaned_servers_removed"], 1)
            self.assertFalse(orphan_dir.exists())
            self.assertTrue((active_dir / "cfg" / "server_cfg.ini").is_file())
            self.assertFalse((active_dir / "cfg" / "server_cfg.ini.bak").exists())
            self.assertFalse((active_dir / "results" / "old_session.json").exists())
            self.assertTrue((root / "logs" / "ridge.log").is_file())
            self.assertFalse((root / "logs" / "ridge.log.1").exists())
            self.assertLessEqual((root / "ridge_crash.log").stat().st_size, 32 * 1024)

            # Rig cleanup: prunes AC logs/out/replay temp/cr & cfg/*.bak, preserves cfg/*.ini & extension/ & saved replays
            rig_root = root / "rig_repo"
            (rig_root / "data" / "servers" / "stray").mkdir(parents=True)
            ac_docs = root / "ac_docs"
            (ac_docs / "logs").mkdir(parents=True)
            (ac_docs / "logs" / "log.txt").write_text("log", encoding="utf-8")
            (ac_docs / "logs" / "crash.dmp").write_bytes(b"dmp")
            (ac_docs / "out").mkdir(parents=True)
            (ac_docs / "out" / "race_out.json").write_text("{}", encoding="utf-8")
            (ac_docs / "replay" / "temp").mkdir(parents=True)
            (ac_docs / "replay" / "temp" / "AC_temp.acreplay").write_bytes(b"tmp")
            (ac_docs / "replay" / "cr").write_bytes(b"cr")
            (ac_docs / "replay" / "saved_keep.acreplay").write_bytes(b"keep")
            (ac_docs / "cfg" / "extension").mkdir(parents=True)
            (ac_docs / "cfg" / "race.ini").write_text("[RACE]\n", encoding="utf-8")
            (ac_docs / "cfg" / "video.ini").write_text("[VIDEO]\n", encoding="utf-8")
            (ac_docs / "cfg" / "race.ini.bak").write_text("bak", encoding="utf-8")
            (ac_docs / "cfg" / "controls.tmp").write_text("tmp", encoding="utf-8")
            (ac_docs / "cfg" / "extension" / "rain_fx.ini").write_text("[BASIC]\nENABLED=1\n", encoding="utf-8")

            cleanup_rig_storage(repo_root=rig_root, ac_docs_dir=ac_docs)
            self.assertFalse((rig_root / "data" / "servers").exists())
            self.assertFalse((ac_docs / "logs" / "log.txt").exists())
            self.assertFalse((ac_docs / "logs" / "crash.dmp").exists())
            self.assertFalse((ac_docs / "out" / "race_out.json").exists())
            self.assertFalse((ac_docs / "replay" / "temp" / "AC_temp.acreplay").exists())
            self.assertFalse((ac_docs / "replay" / "cr").exists())
            self.assertFalse((ac_docs / "cfg" / "race.ini.bak").exists())
            self.assertFalse((ac_docs / "cfg" / "controls.tmp").exists())
            self.assertTrue((ac_docs / "replay" / "saved_keep.acreplay").is_file())
            self.assertTrue((ac_docs / "cfg" / "race.ini").is_file())
            self.assertTrue((ac_docs / "cfg" / "video.ini").is_file())
            self.assertTrue((ac_docs / "cfg" / "extension" / "rain_fx.ini").is_file())

            # _sync_server_content prunes stale cars/tracks from previous launch
            ac_master = root / "ac_master"
            for cid in ("new_car", "old_car"):
                (ac_master / "content" / "cars" / cid / "data").mkdir(parents=True)
            for tid in ("monza", "spa"):
                (ac_master / "content" / "tracks" / tid / "data").mkdir(parents=True)
                (ac_master / "content" / "tracks" / tid / "data" / "surfaces.ini").write_text(
                    "[SURFACE_0]\nKEY=ROAD\n", encoding="utf-8"
                )
            state = MagicMock()
            state.settings.content_folder = str(ac_master)
            mgr = ACServerManager(state=state, ac_server_path=None)
            srv_dir = root / "srv"
            (srv_dir / "content" / "cars" / "old_car").mkdir(parents=True)
            (srv_dir / "content" / "tracks" / "spa").mkdir(parents=True)
            mgr._sync_server_content(str(srv_dir), ["new_car"], "monza", enable_csp=False)
            self.assertTrue((srv_dir / "content" / "cars" / "new_car").is_dir())
            self.assertFalse((srv_dir / "content" / "cars" / "old_car").exists())
            self.assertTrue((srv_dir / "content" / "tracks" / "monza").is_dir())
            self.assertFalse((srv_dir / "content" / "tracks" / "spa").exists())

    def test_overtake_leaderboard_db_and_wins_hall_of_fame(self) -> None:
        import sys
        import time
        from unittest.mock import patch

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        with patch.dict(sys.modules, stubs), tempfile.TemporaryDirectory() as tmpdir:
            from apps.orchestrator.services.leaderboard_db import LeaderboardDB
            from shared.models import LeaderboardEntry

            db = LeaderboardDB(Path(tmpdir) / "test.db")
            now = time.time()

            # Driver A wins 2 sessions; Driver B finishes P2 in 4 sessions -> A must rank above B
            for sid in ("s1", "s2"):
                db.upsert_session_best(
                    LeaderboardEntry(rig_id="SR1", driver_name="Alice", car="car_a", track="monza", lap=2, lap_time_ms=100_000, session_id=sid, timestamp=now)
                )
                db.upsert_session_best(
                    LeaderboardEntry(rig_id="SR2", driver_name="Bob", car="car_a", track="monza", lap=2, lap_time_ms=102_000, session_id=sid, timestamp=now)
                )
            for sid in ("s3", "s4"):
                db.upsert_session_best(
                    LeaderboardEntry(rig_id="SR3", driver_name="Carol", car="car_a", track="spa", lap=2, lap_time_ms=130_000, session_id=sid, timestamp=now)
                )
                db.upsert_session_best(
                    LeaderboardEntry(rig_id="SR2", driver_name="Bob", car="car_a", track="spa", lap=2, lap_time_ms=132_000, session_id=sid, timestamp=now)
                )

            hof = db.get_hall_of_fame(limit=5)
            self.assertEqual(hof[0]["wins"], 2)
            self.assertEqual(hof[0]["fastest_laps"], 2)
            self.assertEqual(hof[1]["wins"], 2)
            self.assertEqual(hof[2]["driver"], "Bob")
            self.assertEqual(hof[2]["wins"], 0)
            self.assertEqual(hof[2]["sessions_raced"], 4)

            # Overtake score persistence: upsert keeps MAX, today vs all-time filter works
            yesterday = now - 2 * 86400
            db.upsert_overtake_score("SR1", "ot-old", 50_000, driver_name="Alice", car="m4", track="srp", best_combo=8.5, overtakes=24, near_misses=12, timestamp=yesterday)
            db.upsert_overtake_score("SR1", "ot-now", 12_000, driver_name="Alice", car="m4", track="srp", best_combo=3.2, overtakes=9, near_misses=4, timestamp=now)
            db.upsert_overtake_score("SR1", "ot-now", 5_000, driver_name="Alice", car="m4", track="srp", best_combo=1.5, overtakes=2, near_misses=1, timestamp=now)
            db.upsert_overtake_score("SR2", "ot-now", 28_500, driver_name="Bob", car="gt3", track="srp", best_combo=6.4, overtakes=18, near_misses=9, timestamp=now)

            all_time = db.get_overtake_all_time(limit=10)
            today = db.get_overtake_today(limit=10)
            sess = db.get_overtake_session("ot-now", limit=10)
            self.assertEqual([r["score"] for r in all_time], [50_000, 28_500, 12_000])
            self.assertEqual([r["score"] for r in today], [28_500, 12_000])
            self.assertEqual([r["score"] for r in sess], [28_500, 12_000])

            # Delete single & clear all
            rec_id = int(today[0]["id"])  # type: ignore[arg-type]
            self.assertTrue(db.delete_overtake_record(rec_id))
            self.assertEqual(len(db.get_overtake_today()), 1)
            db.clear_overtake_scores()
            self.assertEqual(db.get_overtake_all_time(), [])

    def test_udp_car_update_map_info_and_server_overtake_fallback(self) -> None:
        import asyncio
        import struct
        import sys
        from unittest.mock import patch
        from apps.orchestrator.services.udp_plugin import (
            ACSP_CAR_UPDATE,
            ACSP_NEW_CONNECTION,
            ACServerUDPBridge,
            encode_utf32_string,
        )

        def _make_conn(car_id: int, name: str, model: str = "m4") -> bytes:
            model_b = model.encode("utf-8")
            skin_b = b"default"
            return (
                bytes([ACSP_NEW_CONNECTION])
                + encode_utf32_string(name)
                + encode_utf32_string(f"guid-{car_id}")
                + bytes([car_id, len(model_b)])
                + model_b
                + bytes([len(skin_b)])
                + skin_b
            )

        def _pack_car_update(car_id: int, px: float, py: float, pz: float, vx: float, vy: float, vz: float, gear_raw: int, rpm: int, norm: float) -> bytes:
            return struct.pack("<BBffffffBHf", ACSP_CAR_UPDATE, car_id, px, py, pz, vx, vy, vz, gear_raw, rpm, norm)

        with tempfile.TemporaryDirectory() as tmpdir:
            stubs = TestDiscordDeduplication._ensure_framework_modules()
            with patch.dict(sys.modules, stubs):
                from apps.orchestrator.routers.settings import create_router as create_settings_router
                from apps.orchestrator.state import AppState

                state = AppState(data_dir=tmpdir)
                grp = state.create_group(name="Highway", mode="multiplayer")
                state.upsert_rig("SR1", {"ip": "192.168.1.101", "driver_name": "Alex", "selected_car": "m4"})
                state.add_rig_to_group(grp.id, "SR1")

                bridge = ACServerUDPBridge(
                    group_id=grp.id,
                    group_name="Highway",
                    track="shuto_revival_project_beta",
                    track_layout=None,
                    weather="15",
                    server_plugin_port=12000,
                    listen_port=12001,
                    state=state,
                    ai_car_ids={2},
                    async_notifications=False,
                    overtake_enabled=True,
                    session_id="ot-sess-1",
                )
                bridge.handle_packet(_make_conn(0, "Alex"))
                bridge.handle_packet(_make_conn(1, "Spectator"))
                bridge.handle_packet(_make_conn(2, "Traffic Car 1"))
                bridge.handle_packet(_make_conn(3, "traffic13"))
                bridge.handle_packet(_make_conn(4, "traffic26"))

                # Traffic car ahead then passed closely (lat=2.0m, fwd=-2.0m) at high speed (55 m/s = 198 km/h)
                bridge.handle_packet(_pack_car_update(2, 2.0, 0.0, 20.0, 0.0, 0.0, 20.0, 4, 4200, 0.25))
                bridge.handle_packet(_pack_car_update(1, 5.0, 0.0, 5.0, 0.0, 0.0, 30.0, 4, 5000, 0.20))
                bridge.handle_packet(_pack_car_update(3, 12.0, 0.0, 12.0, 0.0, 0.0, 25.0, 4, 4000, 0.21))
                bridge.handle_packet(_pack_car_update(4, 15.0, 0.0, 15.0, 0.0, 0.0, 25.0, 4, 4000, 0.22))
                res = bridge.handle_packet(_pack_car_update(0, 0.0, 0.0, 22.0, 0.0, 0.0, 55.0, 5, 7100, 0.26))
                assert res is not None
                self.assertEqual(res["type"], "ACSP_CAR_UPDATE")
                self.assertEqual(res["gear"], 4)
                self.assertEqual(res["rpm"], 7100)
                self.assertAlmostEqual(float(res["speed_kph"]), 198.0, places=0)  # type: ignore[arg-type]

                # Human positions exclude AI car 2, traffic13/traffic26, and Spectator car 1
                humans = bridge.get_human_positions()
                self.assertEqual([h["driver_name"] for h in humans], ["Alex"])
                self.assertEqual(humans[0]["world_pos"], [0.0, 0.0, 22.0])

                # Server-side overtake fallback recorded close pass into live state & SQLite
                live_ot = state.get_live_overtake("SR1")
                self.assertIsNotNone(live_ot)
                assert live_ot is not None
                self.assertGreater(int(live_ot["best_score"]), 0)  # type: ignore[arg-type]
                self.assertEqual(live_ot["source"], "udp")
                self.assertGreaterEqual(int(live_ot["near_misses"]), 1)  # type: ignore[arg-type]
                db_rows = state.leaderboard_db.get_overtake_session("ot-sess-1")
                self.assertEqual(len(db_rows), 1)
                self.assertEqual(db_rows[0]["driver_name"], "Alex")

                # GET /tracks/{track_id}/map-info parses data/map.ini
                ac_root = Path(tmpdir) / "ac"
                track_data = ac_root / "content" / "tracks" / "monza" / "data"
                track_data.mkdir(parents=True)
                (ac_root / "content" / "tracks" / "monza" / "map.png").write_bytes(b"png")
                (track_data / "map.ini").write_text(
                    "[PARAMETERS]\nWIDTH=1200\nHEIGHT=800\nX_OFFSET=600.5\nZ_OFFSET=-400.25\nSCALE_FACTOR=1.5\nMARGIN=20\n",
                    encoding="utf-8",
                )
                state.settings.content_folder = str(ac_root)
                settings_router = create_settings_router(state)
                map_info_ep = settings_router.routes["/tracks/{track_id}/map-info"]
                info = asyncio.run(map_info_ep("monza"))
                self.assertTrue(info["has_map"])
                self.assertTrue(info["has_map_ini"])
                self.assertEqual(info["width"], 1200.0)
                self.assertEqual(info["height"], 800.0)
                self.assertEqual(info["x_offset"], 600.5)
                self.assertEqual(info["z_offset"], -400.25)
                self.assertEqual(info["scale_factor"], 1.5)
                self.assertEqual(info["margin"], 20.0)

    def test_lobby_endpoint_mock_race_and_nohesi_payload(self) -> None:
        import asyncio
        import sys
        import time
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmpdir:
            stubs = TestDiscordDeduplication._ensure_framework_modules()
            stubs["fastapi"].Query = lambda default=None, **_kw: default  # type: ignore[attr-defined]
            with patch.dict(sys.modules, stubs):
                from apps.orchestrator.routers.leaderboard import create_router as create_lb_router
                from apps.orchestrator.state import AppState
                from shared.models import LeaderboardEntry

                state = AppState(data_dir=tmpdir)
                grp_nh = state.create_group(name="No Hesi Night", mode="multiplayer")
                grp_nh.track = "shuto_revival_project_beta"
                grp_nh.overtake_enabled = True
                grp_nh.ai_mode = "traffic"

                state.upsert_rig("SR1", {"ip": "192.168.1.101", "driver_name": "Alex", "status": "racing", "selected_car": "bmw_m4", "telemetry": {"world_pos": [120.0, 2.0, -340.0], "velocity": [212.0, 0, 0], "normalized_pos": 0.42}})
                state.upsert_rig("SR2", {"ip": "192.168.1.102", "driver_name": "Mason", "status": "racing", "selected_car": "porsche_911", "telemetry": {"world_pos": [210.0, 2.0, -300.0], "velocity": [196.0, 0, 0], "normalized_pos": 0.49}})
                state.upsert_rig("SPEC", {"ip": "192.168.1.200", "driver_name": "Spectator", "status": "racing", "selected_car": "bmw_m4"})
                state.add_rig_to_group(grp_nh.id, "SR1")
                state.add_rig_to_group(grp_nh.id, "SR2")
                state.add_rig_to_group(grp_nh.id, "SPEC")

                state.start_race_session(
                    track=grp_nh.track,
                    group_name=grp_nh.name,
                    group_id=grp_nh.id,
                    rig_ids=["SR1", "SR2", "SPEC"],
                    session_id="nh-1",
                )
                state.leaderboard_db.upsert_session_best(
                    LeaderboardEntry(rig_id="SR1", driver_name="Alex", car="bmw_m4", track="monza", lap=3, lap_time_ms=108_450, session_id="race-prev", timestamp=time.time() - 3600)
                )

                router = create_lb_router(state)
                post_ot = router.method_routes[("POST", "/leaderboard/overtake")]
                get_ot = router.method_routes[("GET", "/leaderboard/overtake")]
                get_lobby = router.method_routes[("GET", "/lobby")]

                spec_res = asyncio.run(post_ot({"driver_name": "Spectator", "score": 999_999}))
                self.assertEqual(spec_res["status"], "ignored")
                bot_res = asyncio.run(post_ot({"driver_name": "traffic13", "score": 999_999}))
                self.assertEqual(bot_res["status"], "ignored")

                asyncio.run(post_ot({"rig_id": "SR1", "driver_name": "Alex", "session_id": "nh-1", "score": 48_250, "best_score": 64_100, "combo": 8.4, "overtakes": 22, "near_misses": 14, "track": "shuto_revival_project_beta", "car": "bmw_m4"}))
                asyncio.run(post_ot({"rig_id": "SR2", "driver_name": "Mason", "session_id": "nh-1", "score": 91_400, "best_score": 91_400, "combo": 11.2, "overtakes": 35, "near_misses": 19, "track": "shuto_revival_project_beta", "car": "porsche_911"}))

                ot_rows = asyncio.run(get_ot(view="today", track="shuto_revival_project_beta", session_id=None, limit=10))
                self.assertEqual([r["driver_name"] for r in ot_rows], ["Mason", "Alex"])

                lobby = asyncio.run(get_lobby())
                self.assertEqual(len(lobby["active_rigs"]), 2)  # type: ignore[arg-type]
                self.assertEqual(lobby["hall_of_fame"][0]["wins"], 1)  # type: ignore[index]
                self.assertEqual(lobby["overtake_today"][0]["driver_name"], "Mason")  # type: ignore[index]
                cur = lobby["current_session"]
                assert isinstance(cur, dict)
                self.assertTrue(cur["overtake_enabled"])
                drivers = cur["drivers"]
                assert isinstance(drivers, list)
                self.assertEqual([d["driver_name"] for d in drivers], ["Mason", "Alex"])
                self.assertEqual(drivers[0]["world_pos"], [210.0, 2.0, -300.0])
                self.assertEqual(drivers[0]["overtake_best"], 91_400)
                self.assertEqual(drivers[0]["color_index"], 1)
                self.assertNotIn("Spectator", [d["driver_name"] for d in drivers])

    def test_spectator_uses_server_car_and_director_lua_runtime(self) -> None:
        import re as _re
        import shutil
        import subprocess
        from unittest.mock import patch
        from apps.orchestrator.services.director_script import render_director_lua
        from apps.orchestrator.services.spectator import _generate_spectator_race_ini

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(os.environ, {"USERPROFILE": tmpdir}, clear=False):
                ini_path = _generate_spectator_race_ini(
                    server_ip="192.168.108.100",
                    server_port=9600,
                    server_http_port=8080,
                    track="shuto_revival_project_beta",
                    config_track="shibaura_pa",
                    car="bmw_m4_gt3",
                    sun_angle=48.0,
                    server_name="Highway",
                    use_csp_extended=True,
                )
            ini_text = Path(ini_path).read_text(encoding="utf-8")
            self.assertIn("MODEL=bmw_m4_gt3", ini_text)
            self.assertIn("REQUESTED_CAR=bmw_m4_gt3", ini_text)
            self.assertNotIn("abarth500", ini_text)
            self.assertIn("DRIVER_NAME=Spectator", ini_text)

        lua_code = render_director_lua(
            director_mode="auto",
            camera_mode="mix",
            switch_interval_sec=5,
            position_report_url="http://192.168.108.100:8000/api/leaderboard/position",
        )
        luac_bin = shutil.which("luac")
        if luac_bin:
            proc = subprocess.run([luac_bin, "-l", "-p", "-"], input=lua_code, text=True, capture_output=True, check=False)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            allowed = {"ac", "ipairs", "math", "pcall", "rgbm", "script", "string", "table", "tonumber", "tostring", "type", "ui", "vec2", "web"}
            used = set(_re.findall(r"(?:GETTABUP|SETTABUP)[^\n]*;\s*_ENV\s+\"([^\"]+)\"", proc.stdout))
            self.assertEqual(used - allowed, set(), msg=f"Unexpected globals in director lua: {sorted(used - allowed)}")

        lua_bin = shutil.which("lua")
        if not lua_bin:
            self.skipTest("lua interpreter not installed")

        def _run_case(self_driver: str) -> str:
            harness = f"""
local focused = {{}}
local cams = {{}}
local logs = {{}}
local posts = {{}}
function vec2(x, y) return {{ x = x or 0, y = y or 0 }} end
function rgbm(r, g, b, mult) return {{ r = r or 0, g = g or 0, b = b or 0, mult = mult or 1 }} end
local function strict(t, label)
    return setmetatable(t, {{ __index = function(_, k) error(label .. " missing " .. tostring(k)) end }})
end
local teams = {{
    [0] = "Ridge-Link",
    [1] = "Traffic",
    [2] = "Ridge-Link",
    [3] = "Ridge-Link",
    [4] = "",
    [5] = "",
    [6] = "Traffic",
}}
local cars = {{
    [0] = strict({{ isConnected = true, isAIControlled = false, speedKmh = 120, isInPit = false, racePosition = 1, position = {{ x = 120.5, y = 1.2, z = -340.8 }}, splinePosition = 0.42, gear = 3, driverName = "{self_driver}" }}, "car0"),
    [1] = strict({{ isConnected = true, isAIControlled = true, speedKmh = 95, isInPit = false, racePosition = 2, position = {{ x = 5, y = 0, z = 5 }}, gear = 3, driverName = "Traffic Car 1" }}, "car1"),
    [2] = strict({{ isConnected = true, isAIControlled = false, speedKmh = 210, isInPit = false, racePosition = 1, position = {{ x = 10, y = 0, z = 10 }}, gear = 5, driverName = "Mason" }}, "car2"),
    [3] = strict({{ isConnected = true, isAIControlled = false, speedKmh = 195, isInPit = false, racePosition = 2, position = {{ x = 14, y = 0, z = 14 }}, gear = 4, driverName = "Alex" }}, "car3"),
    [4] = strict({{ isConnected = true, isAIControlled = false, speedKmh = 105, isInPit = false, racePosition = 3, position = {{ x = 18, y = 0, z = 18 }}, gear = 4, driverName = "traffic13" }}, "car4"),
    [5] = strict({{ isConnected = true, isAIControlled = false, speedKmh = 100, isInPit = false, racePosition = 4, position = {{ x = 22, y = 0, z = 22 }}, gear = 4, driverName = "traffic26" }}, "car5"),
    [6] = strict({{ isConnected = true, isAIControlled = false, speedKmh = 90, isInPit = false, racePosition = 5, position = {{ x = 26, y = 0, z = 26 }}, gear = 3, driverName = "Civic Sedan" }}, "car6"),
}}
ac = {{
    CameraMode = {{ Track = 1, Drivable = 2, OnBoardFree = 3 }},
    getSim = function() return strict({{ carsCount = 7, isInMainMenu = false, isReplayActive = false }}, "sim") end,
    getCar = function(i) return cars[i] end,
    getDriverName = function(i) return cars[i] and cars[i].driverName or "" end,
    getDriverTeam = function(i) return teams[i] or "" end,
    getUI = function() return {{ windowSize = {{ x = 1920, y = 1080 }} }} end,
    focusCar = function(i) table.insert(focused, i) end,
    setCurrentCamera = function(m) table.insert(cams, m) end,
    log = function(msg) table.insert(logs, tostring(msg)) end,
}}
web = {{
    post = function(url, headers, body, cb) table.insert(posts, url .. "|" .. tostring(body)) end,
}}
ui = {{
    beginTransparentWindow = function() end,
    endTransparentWindow = function() end,
    drawRectFilled = function() end,
    drawRect = function() end,
    dwriteDrawText = function() end,
    pushDWriteFont = function() return true end,
    popDWriteFont = function() end,
}}
script = {{}}
"""
            runner = """
for i = 1, 25 do
    script.update(0.3)
end
script.drawUI()
assert(#logs == 0, "Unexpected log errors: " .. table.concat(logs, "; "))
local fStr = {}
for _, v in ipairs(focused) do table.insert(fStr, tostring(v)) end
print("FOCUSED=" .. table.concat(fStr, ",") .. " CAMS=" .. tostring(#cams) .. " POSTS=" .. tostring(#posts) .. " LAST=" .. (posts[#posts] or ""))
"""
            p = subprocess.run([lua_bin, "-"], input=harness + "\n" + lua_code + "\n" + runner, text=True, capture_output=True, check=False)
            self.assertEqual(p.returncode, 0, msg=f"Lua error ({self_driver}):\n{p.stdout}\n{p.stderr}")
            return p.stdout.strip()

        # Regular rig must never switch focus or cameras, and DOES post live map coordinates
        out_rig = _run_case("Mason")
        self.assertTrue(out_rig.startswith("FOCUSED= CAMS=0 POSTS="), msg=out_rig)
        self.assertIn('"world_pos":[120.50,1.20,-340.80]', out_rig)
        self.assertIn('"normalized_pos":0.4200', out_rig)
        self.assertNotIn("POSTS=0", out_rig)

        # Spectator focuses human cars (2 and 3) only, never AI/traffic cars 1, 4, 5, or 6, and never posts its own pos
        out_spec = _run_case("Spectator")
        focused_part = out_spec.split("CAMS=")[0]
        self.assertIn("2", focused_part)
        self.assertIn("3", focused_part)
        self.assertIn("POSTS=0", out_spec)
        for bot_idx in ("1", "4", "5", "6"):
            self.assertNotIn(bot_idx, focused_part)

    def test_overtake_session_id_mismatch_ip_match_and_running_server_lobby(self) -> None:
        import asyncio
        import sys
        import types
        from unittest.mock import MagicMock, patch

        with tempfile.TemporaryDirectory() as tmpdir:
            stubs = TestDiscordDeduplication._ensure_framework_modules()
            stubs["fastapi"].Query = lambda default=None, **_kw: default  # type: ignore[attr-defined]
            with patch.dict(sys.modules, stubs):
                from apps.orchestrator.routers.leaderboard import create_router as create_lb_router
                from apps.orchestrator.state import AppState

                state = AppState(data_dir=tmpdir)
                grp = state.create_group(name="Highway Live", mode="multiplayer")
                grp.track = "shuto_revival_project_beta"
                grp.overtake_enabled = True
                grp.ai_mode = "traffic"

                # Rig SR4 has no driver_name stored yet; request arrives from its LAN IP with suffix name & 8-hex Lua cache-buster SID
                state.upsert_rig(
                    "SR4",
                    {
                        "ip": "192.168.108.104",
                        "driver_name": None,
                        "status": "racing",
                        "selected_car": "bmw_m4",
                    },
                )
                state.add_rig_to_group(grp.id, "SR4")
                state.start_race_session(
                    track=grp.track,
                    group_name=grp.name,
                    group_id=grp.id,
                    rig_ids=["SR4"],
                    session_id="sess_real_999",
                )

                router = create_lb_router(state)
                post_ot = router.method_routes[("POST", "/leaderboard/overtake")]
                get_lobby = router.method_routes[("GET", "/lobby")]

                fake_req = types.SimpleNamespace(client=types.SimpleNamespace(host="192.168.108.104"))
                res_ot = asyncio.run(
                    post_ot(
                        {
                            "driver_name": "DeltaSR4",
                            "session_id": "9f3a12bc",  # Lua 8-hex cache-buster token != real session ID
                            "score": 18_450,
                            "best_score": 24_900,
                            "combo": 4.5,
                            "overtakes": 9,
                            "near_misses": 5,
                        },
                        fake_req,
                    )
                )
                self.assertEqual(res_ot["status"], "success")
                entry = res_ot["entry"]
                assert isinstance(entry, dict)
                self.assertEqual(entry["rig_id"], "SR4")
                self.assertEqual(entry["session_id"], "sess_real_999")
                self.assertEqual(entry["group_id"], grp.id)

                lobby = asyncio.run(get_lobby())
                cur = lobby["current_session"]
                assert isinstance(cur, dict)
                self.assertEqual(cur["session_id"], "sess_real_999")
                self.assertEqual(cur["status"], "racing")
                drv = cur["drivers"][0]  # type: ignore[index]
                self.assertEqual(drv["rig_id"], "SR4")
                self.assertEqual(drv["overtake_score"], 18_450)
                self.assertEqual(drv["overtake_best"], 24_900)
                self.assertEqual(lobby["overtake_today"][0]["score"], 24_900)  # type: ignore[index]

                # Running dedicated server with NO state._sessions entry still appears in /lobby as racing
                state2 = AppState(data_dir=str(Path(tmpdir) / "s2"))
                grp2 = state2.create_group(name="Open Server", mode="multiplayer")
                grp2.track = "shuto_revival_project_beta"
                grp2.overtake_enabled = True
                grp2.ai_mode = "traffic"
                state2.upsert_rig("SR1", {"ip": "192.168.108.101", "driver_name": "Alex", "selected_car": "m4"})
                state2.add_rig_to_group(grp2.id, "SR1")
                fake_proc = MagicMock()
                fake_proc.poll.return_value = None
                fake_srv = types.SimpleNamespace(
                    group_id=grp2.id,
                    group_name=grp2.name,
                    track=grp2.track,
                    track_layout="",
                    ai_mode="traffic",
                    port=9600,
                    http_port=8080,
                    process=fake_proc,
                    udp_bridge=None,
                )
                state2.ac_server_manager = types.SimpleNamespace(_servers={grp2.id: fake_srv})

                router2 = create_lb_router(state2)
                post_ot2 = router2.method_routes[("POST", "/leaderboard/overtake")]
                get_lobby2 = router2.method_routes[("GET", "/lobby")]
                asyncio.run(
                    post_ot2(
                        {
                            "driver_name": "Alex",
                            "session_id": "dead0001",
                            "score": 11_200,
                            "best_score": 15_600,
                            "combo": 3.0,
                            "overtakes": 6,
                            "near_misses": 2,
                        },
                        None,
                    )
                )
                lobby2 = asyncio.run(get_lobby2())
                self.assertEqual(len(lobby2["active_servers"]), 1)  # type: ignore[arg-type]
                self.assertEqual(lobby2["active_servers"][0]["group_id"], grp2.id)  # type: ignore[index]
                cur2 = lobby2["current_session"]
                assert isinstance(cur2, dict)
                self.assertEqual(cur2["status"], "racing")
                self.assertEqual(cur2["session_id"], f"srv_{grp2.id}")
                self.assertTrue(cur2["overtake_enabled"])
                self.assertEqual(cur2["drivers"][0]["driver_name"], "Alex")
                self.assertEqual(cur2["drivers"][0]["overtake_score"], 11_200)
                self.assertEqual(cur2["drivers"][0]["overtake_best"], 15_600)

    def test_live_map_dots_bom_map_ini_and_lua_position_pipeline(self) -> None:
        import asyncio
        import shutil
        import struct
        import subprocess
        import sys
        import types
        from unittest.mock import patch
        from apps.orchestrator.services.overtake_script import render_overtake_lua
        from apps.orchestrator.services.udp_plugin import (
            ACSP_CLIENT_LOADED,
            ACSP_NEW_CONNECTION,
            ACServerUDPBridge,
            encode_realtimepos_interval,
            encode_utf32_string,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            stubs = TestDiscordDeduplication._ensure_framework_modules()
            stubs["fastapi"].Query = lambda default=None, **_kw: default  # type: ignore[attr-defined]
            with patch.dict(sys.modules, stubs):
                from apps.orchestrator.routers.leaderboard import create_router as create_lb_router
                from apps.orchestrator.routers.settings import create_router as create_settings_router
                from apps.orchestrator.state import AppState

                state = AppState(data_dir=tmpdir)
                # 1) map-info parses UTF-8 BOM map.ini with inline comments, PNG IHDR fallback, and default scale=1.0
                ac_root = Path(tmpdir) / "ac"
                tdir = ac_root / "content" / "tracks" / "bom_track"
                (tdir / "data").mkdir(parents=True)
                ihdr_png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", 1024, 512)
                (tdir / "map.png").write_bytes(ihdr_png)
                (tdir / "data" / "map.ini").write_bytes(
                    "\ufeff[PARAMETERS]\nX_OFFSET = 512.0 ; center x\nZ_OFFSET = -256.5 # center z\nMARGIN=20 // pad\n".encode("utf-8")
                )
                state.settings.content_folder = str(ac_root)
                s_router = create_settings_router(state)
                info = asyncio.run(s_router.routes["/tracks/{track_id}/map-info"]("bom_track"))
                self.assertTrue(info["has_map"])
                self.assertTrue(info["has_map_ini"])
                self.assertEqual(info["width"], 1024.0)
                self.assertEqual(info["height"], 512.0)
                self.assertEqual(info["x_offset"], 512.0)
                self.assertEqual(info["z_offset"], -256.5)
                self.assertEqual(info["scale_factor"], 1.0)
                self.assertEqual(info["margin"], 20.0)

                # 2) POST /leaderboard/position (LAN IP match) & POST /leaderboard/overtake (score=0 + world_pos) feed /lobby
                grp = state.create_group(name="LiveDots", mode="multiplayer")
                grp.track = "bom_track"
                grp.overtake_enabled = True
                state.upsert_rig("SR1", {"ip": "192.168.108.101", "driver_name": None, "status": "racing"})
                state.upsert_rig("SR2", {"ip": "192.168.108.102", "driver_name": "Alex", "status": "racing"})
                state.add_rig_to_group(grp.id, "SR1")
                state.add_rig_to_group(grp.id, "SR2")
                state.start_race_session(track="bom_track", group_name=grp.name, group_id=grp.id, rig_ids=["SR1", "SR2"], session_id="dots-1")

                lb_router = create_lb_router(state)
                post_pos = lb_router.method_routes[("POST", "/leaderboard/position")]
                post_ot = lb_router.method_routes[("POST", "/leaderboard/overtake")]
                get_lobby = lb_router.method_routes[("GET", "/lobby")]

                res_pos = asyncio.run(
                    post_pos(
                        {"driver_name": "DriverOne", "world_pos": [10.5, 2.0, -44.2], "speed_kph": 165.4, "normalized_pos": 0.31},
                        types.SimpleNamespace(client=types.SimpleNamespace(host="192.168.108.101")),
                    )
                )
                self.assertEqual(res_pos["status"], "success")
                self.assertEqual(res_pos["rig_id"], "SR1")

                asyncio.run(
                    post_ot(
                        {
                            "driver_name": "Alex",
                            "score": 0,
                            "best_score": 0,
                            "world_pos": [125.5, 1.2, -310.4],
                            "speed_kph": 140.0,
                            "normalized_pos": 0.55,
                        },
                        None,
                    )
                )
                lobby = asyncio.run(get_lobby())
                drivers = {d["rig_id"]: d for d in lobby["current_session"]["drivers"]}  # type: ignore[index]
                self.assertEqual(drivers["SR1"]["world_pos"], [10.5, 2.0, -44.2])
                self.assertEqual(drivers["SR1"]["speed_kph"], 165.4)
                self.assertEqual(drivers["SR2"]["world_pos"], [125.5, 1.2, -310.4])
                self.assertEqual(drivers["SR2"]["normalized_pos"], 0.55)

                # 3) UDP bridge requests ACSP_REALTIMEPOS_INTERVAL(200) on connect, client loaded, and explicit request
                sent_packets: list[bytes] = []
                bridge = ACServerUDPBridge(
                    group_id=grp.id,
                    group_name="LiveDots",
                    track="bom_track",
                    track_layout=None,
                    weather="15",
                    server_plugin_port=13000,
                    listen_port=13001,
                    state=state,
                )
                with patch.object(bridge, "_send_packet", side_effect=lambda pkt: (sent_packets.append(pkt), True)[1]):
                    conn_pkt = (
                        bytes([ACSP_NEW_CONNECTION])
                        + encode_utf32_string("Alex")
                        + encode_utf32_string("guid-0")
                        + bytes([0, 2])
                        + b"m4"
                        + bytes([7])
                        + b"default"
                    )
                    bridge.handle_packet(conn_pkt)
                    bridge.handle_packet(bytes([ACSP_CLIENT_LOADED, 0]))
                    bridge.request_realtime_pos(200)
                expected = encode_realtimepos_interval(200)
                self.assertEqual(sent_packets, [expected, expected, expected])

        # 4) overtake_script.py reports world_pos even when score == 0
        lua_bin = shutil.which("lua")
        if lua_bin:
            ot_lua = render_overtake_lua(
                min_speed_kph=80,
                show_leaderboard=True,
                style="nohesi",
                penalties_enabled=False,
                session_id="abcd1234",
                report_url="http://192.168.108.100:8000/api/leaderboard/overtake",
            )
            harness = r"""
local posts = {}
local logs = {}
function vec2(x, y) return { x = x or 0, y = y or 0 } end
function rgbm(r, g, b, mult) return { r = r or 0, g = g or 0, b = b or 0, mult = mult or 1 } end
local player = {
    isInPit = false, isInPitlane = false, speedKmh = 90.0,
    collidedWith = -1, collisionDepth = 0.0, wheelsOutside = 0,
    position = { x = 88.25, y = 3.5, z = -199.75 },
    look = { x = 0.0, y = 0.0, z = 1.0 },
    aabbSize = { x = 1.85 }, splinePosition = 0.67, driverName = "Alex",
}
ac = {
    getSim = function() return { carsCount = 1, isInMainMenu = false, isPaused = false, isReplayActive = false, currentSessionIndex = 0, raceSessionType = 1, windowWidth = 1920 } end,
    getCar = function(i) return i == 0 and player or nil end,
    getDriverName = function() return "Alex" end,
    getDriverTeam = function() return "" end,
    log = function(m) table.insert(logs, tostring(m)) end,
    StructItem = { key = function(k) return k end, int32 = function() return "i32" end, int16 = function() return "i16" end },
    OnlineEvent = function() return function() end end,
}
web = { post = function(_, _, body) table.insert(posts, tostring(body)) end }
ui = {}
script = {}
"""
            runner = r"""
script.update(0.3)
script.update(0.3)
assert(#logs == 0, table.concat(logs, "; "))
assert(#posts > 0, "Expected world_pos post even at score 0")
assert(string.find(posts[#posts], '"world_pos":[88.25,3.50,-199.75]', 1, true), "Missing world_pos: " .. posts[#posts])
assert(string.find(posts[#posts], '"normalized_pos":0.6700', 1, true), "Missing normalized_pos: " .. posts[#posts])
print("OVERTAKE_POS_OK")
"""
            proc = subprocess.run([lua_bin, "-"], input=harness + "\n" + ot_lua + "\n" + runner, text=True, capture_output=True, check=False)
            self.assertEqual(proc.returncode, 0, msg=f"{proc.stdout}\n{proc.stderr}")
            self.assertIn("OVERTAKE_POS_OK", proc.stdout)


class TestAdminMumbleComms(unittest.TestCase):
    """Tests for shared Mumble client helpers, MumbleService admin comms, and routes."""

    @staticmethod
    def _make_fake_mumble():
        class _FakeChannel:
            def __init__(self, cid: int, name: str, parent: int = 0) -> None:
                self.cid = cid
                self.name = name
                self.parent = parent
                self.moves: list[int] = []

            def get(self, key: str, default: object = None) -> object:
                return getattr(self, key, default)

            def move_in(self, session_id: int) -> None:
                self.moves.append(session_id)
                owner = self._users.get(session_id)
                if owner is not None:
                    owner.channel_id = self.cid

        class _FakeUser:
            def __init__(self, sid: int, name: str, channel_id: int = 0) -> None:
                self.sid = sid
                self.name = name
                self.channel_id = channel_id
                self.mute_flag = False
                self.self_mute = False
                self.deaf = False
                self.self_deaf = False
                self.mute_calls = 0
                self.unmute_calls = 0

            def get(self, key: str, default: object = None) -> object:
                if key == "mute":
                    return self.mute_flag
                return getattr(self, key, default)

            def mute(self) -> None:
                self.mute_flag = True
                self.mute_calls += 1

            def unmute(self) -> None:
                self.mute_flag = False
                self.unmute_calls += 1

        class _FakeMumble:
            def __init__(self) -> None:
                self.users: dict[int, _FakeUser] = {}
                self.channels: dict[int, _FakeChannel] = {
                    0: _FakeChannel(0, "Root", 0),
                    1: _FakeChannel(1, "Ridge-Link", 0),
                    2: _FakeChannel(2, "Room 1", 1),
                    3: _FakeChannel(3, "Room 2", 1),
                }
                for ch in self.channels.values():
                    ch._users = self.users

            def add_user(self, sid: int, name: str, channel_id: int = 0) -> _FakeUser:
                u = _FakeUser(sid, name, channel_id)
                self.users[sid] = u
                return u

        return _FakeMumble()

    def _make_service(self, tmpdir: str):
        import sys
        from unittest import mock
        import shared.utils  # noqa: F401 — keep in sys.modules across patch.dict exit

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        with mock.patch.dict(sys.modules, stubs):
            from apps.orchestrator.services.mumble_service import MumbleService
            from apps.orchestrator.state import AppState

            state = AppState(data_dir=tmpdir)
            svc = MumbleService(state)
            return state, svc

    def test_build_mumble_url_and_username_sanitization(self) -> None:
        from shared.mumble_client import build_mumble_url, sanitize_mumble_username

        self.assertEqual(sanitize_mumble_username("  @:/#  "), "Admin")
        self.assertEqual(sanitize_mumble_username("Race@Control:1"), "RaceControl1")
        self.assertEqual(
            build_mumble_url("Admin", "127.0.0.1", 64738, "Room 1"),
            "mumble://Admin@127.0.0.1:64738/Ridge-Link/Room%201",
        )
        self.assertEqual(
            build_mumble_url("Admin", "192.168.108.100", 64738, "Ridge-Link"),
            "mumble://Admin@192.168.108.100:64738/Ridge-Link",
        )
        self.assertEqual(
            build_mumble_url("Race Control", "10.0.0.5", 64738, None),
            "mumble://Race%20Control@10.0.0.5:64738",
        )

    def test_trust_mumble_server_cert_upserts_hosts(self) -> None:
        import hashlib
        import sqlite3
        from unittest import mock
        from shared.mumble_client import trust_mumble_server_cert

        der_bytes_v1 = b"test-cert-v1"
        der_bytes_v2 = b"test-cert-v2"

        class _FakeSock:
            def __init__(self, cert_bytes: bytes) -> None:
                self._cert_bytes = cert_bytes

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

            def getpeercert(self, binary_form: bool = False):
                return self._cert_bytes if binary_form else {}

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "mumble.sqlite")
            for cert_bytes in (der_bytes_v1, der_bytes_v2):
                fake_ctx = mock.MagicMock()
                fake_ctx.wrap_socket.return_value = _FakeSock(cert_bytes)
                with mock.patch("shared.mumble_client.ssl.create_default_context", return_value=fake_ctx), \
                     mock.patch("shared.mumble_client.socket.create_connection", return_value=_FakeSock(cert_bytes)):
                    ok = trust_mumble_server_cert(
                        "127.0.0.1",
                        64738,
                        extra_hosts=["192.168.108.100", "127.0.0.1"],
                        db_path=db_path,
                    )
                    self.assertTrue(ok)

            conn = sqlite3.connect(db_path)
            rows = conn.execute("SELECT hostname, port, digest FROM cert ORDER BY hostname").fetchall()
            conn.close()
            expected_digest = hashlib.sha1(der_bytes_v2).hexdigest()
            self.assertEqual(
                rows,
                [
                    ("127.0.0.1", 64738, expected_digest),
                    ("192.168.108.100", 64738, expected_digest),
                ],
            )

    def test_join_when_client_missing_returns_not_installed(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmpdir:
            state, svc = self._make_service(tmpdir)
            svc._server_running = True
            with mock.patch("apps.orchestrator.services.mumble_service.find_mumble_client", return_value=None), \
                 mock.patch("apps.orchestrator.services.mumble_service.is_mumble_client_running", return_value=False), \
                 mock.patch("apps.orchestrator.services.mumble_service.get_local_ip", return_value="192.168.108.100"):
                resp = svc.join_admin_comms(channel="Room 2")

            self.assertEqual(resp["status"], "not_installed")
            self.assertIn("mumble://Admin@192.168.108.100:64738/Ridge-Link/Room%202", str(resp["mumble_url"]))
            self.assertEqual(resp["download_url"], "https://www.mumble.info/downloads/")
            self.assertEqual(state.get_mumble_assignments(), {})

    def test_join_move_mute_leave_and_no_redundant_moves(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmpdir:
            state, svc = self._make_service(tmpdir)
            svc._server_running = True
            svc._connected = True
            fake_mumble = self._make_fake_mumble()
            svc._mumble = fake_mumble
            fake_mumble.add_user(10, "SR1", channel_id=2)
            fake_mumble.add_user(11, "SR2", channel_id=2)

            fake_proc = mock.MagicMock()
            fake_proc.poll.return_value = None

            with mock.patch("apps.orchestrator.services.mumble_service.find_mumble_client", return_value=r"C:\Mumble\mumble.exe"), \
                 mock.patch("apps.orchestrator.services.mumble_service.trust_mumble_server_cert", return_value=True) as trust_mock, \
                 mock.patch("apps.orchestrator.services.mumble_service.subprocess.Popen", return_value=fake_proc) as popen_mock, \
                 mock.patch("apps.orchestrator.services.mumble_service.is_mumble_client_running", return_value=True), \
                 mock.patch("apps.orchestrator.services.mumble_service.get_local_ip", return_value="192.168.108.100"), \
                 mock.patch("apps.orchestrator.services.mumble_service.stop_mumble_client", return_value=True) as stop_mock:
                # 1. Join launches client and queues placement without polluting rig assignments
                resp = svc.join_admin_comms(channel="Room 2")
                self.assertEqual(resp["status"], "launching")
                trust_mock.assert_called_once()
                popen_mock.assert_called_once_with(
                    [r"C:\Mumble\mumble.exe", "mumble://Admin@127.0.0.1:64738/Ridge-Link/Room%202"]
                )
                self.assertTrue(svc._admin_move_pending)
                self.assertEqual(state.get_mumble_assignments(), {})

                # 2. Admin connects and pending placement moves Admin once into Room 2
                admin_user = fake_mumble.add_user(99, "Admin", channel_id=0)
                svc._apply_pending_assignments()
                self.assertEqual(admin_user.channel_id, 3)
                self.assertFalse(svc._admin_move_pending)
                self.assertEqual(fake_mumble.channels[3].moves, [99])

                # 3. Calling _move_user when already in Room 2 must NOT call move_in again
                self.assertTrue(svc._move_user("Admin", "Room 2"))
                self.assertEqual(fake_mumble.channels[3].moves, [99])

                # 4. Switching rooms & joining while already connected must NOT respawn client
                move_resp = svc.move_admin_comms("Room 1")
                self.assertEqual(move_resp["status"], "success")
                self.assertEqual(admin_user.channel_id, 2)
                join_again = svc.join_admin_comms("Lobby")
                self.assertEqual(join_again["status"], "connected")
                self.assertEqual(admin_user.channel_id, 1)
                self.assertEqual(popen_mock.call_count, 1)

                # 5. Mute/unmute toggles user state and status payload
                mute_resp = svc.set_admin_mute(True)
                self.assertEqual(mute_resp["status"], "success")
                self.assertTrue(mute_resp["admin_comms"]["is_muted"])
                self.assertEqual(admin_user.mute_calls, 1)

                unmute_resp = svc.set_admin_mute(False)
                self.assertEqual(unmute_resp["status"], "success")
                self.assertFalse(unmute_resp["admin_comms"]["is_muted"])
                self.assertEqual(admin_user.unmute_calls, 1)

                # Room counts exclude Admin and bot
                counts = unmute_resp["admin_comms"]["room_counts"]
                self.assertEqual(counts["Room 1"], 2)
                self.assertEqual(counts["Lobby"], 0)

                # 6. Leave stops client and clears state
                fake_mumble.users.pop(99)
                leave_resp = svc.leave_admin_comms()
                self.assertEqual(leave_resp["status"], "disconnected")
                stop_mock.assert_called_once_with(fake_proc)
                self.assertIsNone(svc._admin_target_channel)
                self.assertFalse(svc._admin_move_pending)

    def test_mumble_admin_routes_and_stream_snapshot(self) -> None:
        import asyncio
        import json
        import sys
        import types
        from unittest import mock

        import shared.utils  # noqa: F401 — keep in sys.modules across patch.dict exit

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        if "starlette.responses" not in sys.modules:
            starlette_mod = types.ModuleType("starlette")
            starlette_resp = types.ModuleType("starlette.responses")

            class _StreamingResponse:
                def __init__(self, body_iterator, media_type: str = "", headers=None) -> None:
                    self.body_iterator = body_iterator
                    self.media_type = media_type
                    self.headers = headers or {}

            starlette_resp.StreamingResponse = _StreamingResponse  # type: ignore[attr-defined]
            stubs["starlette"] = starlette_mod
            stubs["starlette.responses"] = starlette_resp

        with tempfile.TemporaryDirectory() as tmpdir, mock.patch.dict(sys.modules, stubs):
            from apps.orchestrator.routers import mumble as mumble_router_mod
            from apps.orchestrator.routers import stream as stream_router_mod
            from apps.orchestrator.services.mumble_service import MumbleService
            from apps.orchestrator.state import AppState

            state = AppState(data_dir=tmpdir)
            svc = MumbleService(state)
            svc._server_running = True
            svc._connected = True
            fake_mumble = self._make_fake_mumble()
            fake_mumble.add_user(42, "Admin", channel_id=2)
            svc._mumble = fake_mumble

            with mock.patch("apps.orchestrator.services.mumble_service.find_mumble_client", return_value=r"C:\Mumble\mumble.exe"), \
                 mock.patch("apps.orchestrator.services.mumble_service.is_mumble_client_running", return_value=True), \
                 mock.patch("apps.orchestrator.services.mumble_service.get_local_ip", return_value="192.168.108.100"), \
                 mock.patch("apps.orchestrator.services.mumble_service.stop_mumble_client", return_value=True):
                m_router = mumble_router_mod.create_router(state, svc)
                m_routes = m_router.method_routes

                status_data = asyncio.run(m_routes[("GET", "/mumble/status")]())
                self.assertIn("admin_comms", status_data)
                admin_status = asyncio.run(m_routes[("GET", "/mumble/admin/status")]())
                self.assertTrue(admin_status["connected"])
                self.assertEqual(admin_status["channel"], "Room 1")

                join_data = asyncio.run(m_routes[("POST", "/mumble/admin/join")](mumble_router_mod.AdminJoinRequest(channel="Room 2")))
                self.assertEqual(join_data["status"], "connected")
                self.assertEqual(join_data["channel"], "Room 2")

                ch_data = asyncio.run(m_routes[("POST", "/mumble/admin/channel")](mumble_router_mod.AdminChannelRequest(channel="Lobby")))
                self.assertEqual(ch_data["status"], "success")
                self.assertEqual(ch_data["channel"], "Lobby")

                mute_data = asyncio.run(m_routes[("POST", "/mumble/admin/mute")](mumble_router_mod.AdminMuteRequest(muted=True)))
                self.assertTrue(mute_data["muted"])

                # SSE stream snapshot includes admin_comms
                s_router = stream_router_mod.create_router(state, svc)
                s_routes = s_router.method_routes

                class _FakeReq:
                    async def is_disconnected(self) -> bool:
                        return False

                async def _read_first_event() -> str:
                    resp = await s_routes[("GET", "/stream/live")](_FakeReq())
                    return await resp.body_iterator.__anext__()

                raw_event = asyncio.run(_read_first_event())
                payload_line = [ln for ln in raw_event.splitlines() if ln.startswith("data: ")][0]
                snap = json.loads(payload_line[6:])
                self.assertIn("admin_comms", snap)
                self.assertEqual(snap["admin_comms"]["channel"], "Lobby")

                leave_data = asyncio.run(m_routes[("POST", "/mumble/admin/leave")]())
                self.assertEqual(leave_data["status"], "disconnected")


class TestSessionModesAndMapCategories(unittest.TestCase):
    """Tests for Racing/No Hesi modes, legacy migration, map categories, presets, and /lobby status."""

    def test_create_update_invariants_and_legacy_migration(self) -> None:
        import json
        import sys
        from unittest import mock
        import shared.utils  # noqa: F401

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        if "fastapi" in stubs and not hasattr(stubs["fastapi"], "Query"):
            stubs["fastapi"].Query = lambda default=None, **_kw: default  # type: ignore[attr-defined]
        with tempfile.TemporaryDirectory() as tmpdir, mock.patch.dict(sys.modules, stubs):
            # Seed legacy groups.json before creating AppState
            legacy_groups = [
                {"id": "g_mp_tr", "name": "Old SRP", "mode": "multiplayer", "ai_mode": "traffic"},
                {"id": "g_mp_rc", "name": "Old GT3", "mode": "multiplayer", "ai_mode": "race"},
                {"id": "g_solo", "name": "Old Solo", "mode": "solo", "ai_mode": "traffic"},
            ]
            with open(os.path.join(tmpdir, "groups.json"), "w", encoding="utf-8") as f:
                json.dump(legacy_groups, f)

            from apps.orchestrator.state import AppState

            state = AppState(data_dir=tmpdir)
            self.assertEqual(state.get_group("g_mp_tr").mode, "nohesi")
            self.assertEqual(state.get_group("g_mp_tr").ai_mode, "traffic")
            self.assertEqual(state.get_group("g_mp_rc").mode, "racing")
            self.assertEqual(state.get_group("g_mp_rc").ai_mode, "race")
            self.assertEqual(state.get_group("g_solo").mode, "racing")
            self.assertEqual(state.get_group("g_solo").ai_mode, "off")

            # Categorized default track selection
            state.map_categories = {
                "racing": ["spa", "monza", "spa"],
                "nohesi": ["shuto_revival_project_beta", "shuto_revival_project_beta"],
            }
            self.assertEqual(state.map_categories["racing"], ["spa", "monza"])
            self.assertEqual(state.map_categories["nohesi"], ["shuto_revival_project_beta"])

            nh = state.create_group("Highway", mode="nohesi")
            self.assertEqual(nh.mode, "nohesi")
            self.assertEqual(nh.ai_mode, "traffic")
            self.assertTrue(nh.overtake_enabled)
            self.assertTrue(nh.freeplay)
            self.assertEqual(nh.track, "shuto_revival_project_beta")

            rc = state.create_group("GT3 Cup", mode="racing")
            self.assertEqual(rc.mode, "racing")
            self.assertEqual(rc.ai_mode, "off")
            self.assertFalse(rc.overtake_enabled)
            self.assertEqual(rc.track, "spa")

            # Mode invariants on update_group
            state.update_group(nh.id, ai_mode="off")
            self.assertEqual(state.get_group(nh.id).ai_mode, "traffic")
            state.update_group(nh.id, ai_mode="race")
            self.assertEqual(state.get_group(nh.id).ai_mode, "traffic")
            state.update_group(rc.id, ai_mode="traffic")
            self.assertEqual(state.get_group(rc.id).ai_mode, "off")

    def test_map_categories_presets_and_server_dispatch(self) -> None:
        import asyncio
        import sys
        from unittest import mock
        import shared.utils  # noqa: F401

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        if "fastapi" in stubs and not hasattr(stubs["fastapi"], "Query"):
            stubs["fastapi"].Query = lambda default=None, **_kw: default  # type: ignore[attr-defined]
        with tempfile.TemporaryDirectory() as tmpdir, mock.patch.dict(sys.modules, stubs):
            from fastapi import BackgroundTasks
            from apps.orchestrator.routers import server as server_router
            from apps.orchestrator.routers.commands import create_router as create_commands_router
            from apps.orchestrator.routers.leaderboard import create_router as create_leaderboard_router
            from apps.orchestrator.routers.settings import create_router as create_settings_router
            from apps.orchestrator.state import AppState
            from shared.models import Command, MapCategoriesUpdate, Preset

            state = AppState(data_dir=tmpdir)
            s_router = create_settings_router(state)
            s_routes = s_router.method_routes

            res = asyncio.run(
                s_routes[("POST", "/map_categories")](
                    MapCategoriesUpdate(racing=["monza", "spa", "monza"], nohesi=["srp"])
                )
            )
            self.assertEqual(res["status"], "success")
            fetched = asyncio.run(s_routes[("GET", "/map_categories")]())
            self.assertEqual(fetched, {"racing": ["monza", "spa"], "nohesi": ["srp"]})

            # Extended Preset fields round-trip cleanly
            p = Preset(
                id="p1",
                name="SRP Heavy",
                mode="nohesi",
                track="srp",
                weather="15",
                practice_time=10,
                qualy_time=0,
                race_laps=10,
                race_time=30,
                allow_drs=True,
                car_pool=["car_a"],
                ai_mode="traffic",
                ai_count=36,
                traffic_density=14,
                traffic_max_speed_kph=110,
                traffic_aggression=0.6,
                overtake_enabled=True,
                freeplay=True,
            )
            asyncio.run(s_routes[("POST", "/presets")]([p]))
            saved = asyncio.run(s_routes[("GET", "/presets")]())
            self.assertEqual(saved[0].mode, "nohesi")
            self.assertEqual(saved[0].traffic_density, 14)
            self.assertTrue(saved[0].overtake_enabled)

            # Both racing and nohesi dispatch with use_server=True
            state.upsert_rig("SR1", {"ip": "10.0.0.10", "status": "idle", "selected_car": "abarth500"})
            cmd_router = create_commands_router(state)
            send_group_cmd = cmd_router.method_routes[("POST", "/command/group/{group_id}")]

            for mode in ("racing", "nohesi"):
                grp = state.create_group(f"Test {mode}", mode=mode)
                state.add_rig_to_group(grp.id, "SR1")
                bg = BackgroundTasks()
                with mock.patch("apps.orchestrator.routers.commands.dispatch_command") as mock_dispatch:
                    asyncio.run(send_group_cmd(grp.id, Command(rig_id="GROUP", action="LAUNCH_RACE"), bg))
                    bg.run_all()
                    payload = mock_dispatch.call_args[0][2]
                    self.assertTrue(payload["use_server"], msg=f"{mode} must use dedicated server")

            # GET /lobby reflects offline when no server processes are running (even if stale state says online)
            state.server_status = "online"
            prev_mgr = server_router._manager
            try:
                fake_mgr = mock.MagicMock()
                fake_mgr._servers = {}
                state.ac_server_manager = fake_mgr
                lb_router = create_leaderboard_router(state)
                lobby_data = asyncio.run(lb_router.method_routes[("GET", "/lobby")]())
                self.assertEqual(lobby_data["server_status"], "offline")
            finally:
                server_router._manager = prev_mgr

    def test_unregistered_rig_laps_and_overtakes_blocked_and_purged(self) -> None:
        import sqlite3
        import sys
        import time
        from unittest import mock
        import shared.utils  # noqa: F401

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        if "fastapi" in stubs and not hasattr(stubs["fastapi"], "Query"):
            stubs["fastapi"].Query = lambda default=None, **_kw: default  # type: ignore[attr-defined]
        with tempfile.TemporaryDirectory() as tmpdir, mock.patch.dict(sys.modules, stubs):
            from apps.orchestrator.services.leaderboard_db import LeaderboardDB, is_unregistered_rig_driver
            from apps.orchestrator.state import AppState
            from shared.models import LeaderboardEntry

            # Helper classification checks
            for bad in (None, "", "   ", "SR1", "SR2", "SR3", "SR4", "SR5", "SR6", "sr-3", "RIG-01", "Unassigned", "Driver"):
                self.assertTrue(is_unregistered_rig_driver(bad, "SR1"), msg=f"Expected blocked: {bad!r}")
            self.assertTrue(is_unregistered_rig_driver("CustomRigA", "CustomRigA"))
            for good in ("Alex", "Mason (Guest)", "Guest", "DeltaSR4", "Rig SR6"):
                self.assertFalse(is_unregistered_rig_driver(good, "SR1"), msg=f"Expected allowed: {good!r}")

            state = AppState(data_dir=tmpdir)
            db = state.leaderboard_db
            now = time.time()

            # Unregistered laps & overtake scores are NOT persisted or cached
            for rig_id, dname in (("SR1", None), ("SR2", ""), ("SR3", "SR3"), ("SR4", "sr4"), ("SR5", "Unassigned")):
                rec, prev = state.record_lap_atomic(
                    LeaderboardEntry(
                        rig_id=rig_id,
                        driver_name=dname,
                        car="bmw_m4",
                        track="monza",
                        lap=2,
                        lap_time_ms=101_000,
                        session_id="s-unreg",
                        timestamp=now,
                    )
                )
                self.assertFalse(rec)
                self.assertIsNone(prev)
                db.upsert_overtake_score(
                    rig_id, "ot-unreg", 55_000, driver_name=dname, car="bmw_m4", track="srp", timestamp=now
                )

            # Registered driver IS persisted
            rec_ok, _ = state.record_lap_atomic(
                LeaderboardEntry(
                    rig_id="SR1",
                    driver_name="Alex",
                    car="bmw_m4",
                    track="monza",
                    lap=2,
                    lap_time_ms=99_500,
                    session_id="s-reg",
                    timestamp=now,
                )
            )
            self.assertTrue(rec_ok)
            db.upsert_overtake_score(
                "SR1", "ot-reg", 88_000, driver_name="Alex", car="bmw_m4", track="srp", timestamp=now
            )

            self.assertEqual(len(state._leaderboard), 1)
            self.assertEqual([e.driver_name for e in db.get_session_best_all()], ["Alex"])
            self.assertEqual([r["driver_name"] for r in db.get_overtake_all_time()], ["Alex"])

            # Seed stale SR1-SR6 / NULL rows directly into SQLite and confirm auto-purge on startup
            db_path = os.path.join(tmpdir, "leaderboard.db")
            conn = sqlite3.connect(db_path)
            conn.execute(
                """INSERT INTO laps (rig_id, driver_name, car, track, lap, lap_time_ms, session_id, timestamp, is_valid)
                   VALUES ('SR4', 'SR4', 'car', 'monza', 1, 120000, 'old-s', ?, 1),
                          ('SR6', NULL, 'car', 'monza', 1, 121000, 'old-s', ?, 1)""",
                (now, now),
            )
            conn.execute(
                """INSERT INTO session_best (rig_id, driver_name, car, track, lap, lap_time_ms, session_id, timestamp)
                   VALUES ('SR4', 'SR4', 'car', 'monza', 1, 120000, 'old-s', ?),
                          ('SR6', NULL, 'car', 'monza', 1, 121000, 'old-s', ?)""",
                (now, now),
            )
            conn.execute(
                """INSERT INTO overtake_scores (rig_id, driver_name, car, track, session_id, score, timestamp)
                   VALUES ('SR2', 'SR2', 'car', 'srp', 'old-ot', 42000, ?),
                          ('SR5', '', 'car', 'srp', 'old-ot', 31000, ?)""",
                (now, now),
            )
            conn.commit()
            conn.close()

            reopened = LeaderboardDB(db_path)
            self.assertEqual([e.driver_name for e in reopened.get_raw_laps()], ["Alex"])
            self.assertEqual([e.driver_name for e in reopened.get_session_best_all()], ["Alex"])
            self.assertEqual([r["driver_name"] for r in reopened.get_overtake_all_time()], ["Alex"])

    def test_nohesi_session_completed_discord_embed_ranked_by_score(self) -> None:
        import asyncio
        import json
        import sys
        from unittest import mock
        import shared.utils  # noqa: F401

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        if "fastapi" in stubs and not hasattr(stubs["fastapi"], "Query"):
            stubs["fastapi"].Query = lambda default=None, **_kw: default  # type: ignore[attr-defined]
        with tempfile.TemporaryDirectory() as tmpdir, mock.patch.dict(sys.modules, stubs):
            from fastapi import BackgroundTasks
            from apps.orchestrator.routers.commands import create_router as create_commands_router
            from apps.orchestrator.services.discord import clear_webhook_dedup_cache, notify_session_podium
            from apps.orchestrator.state import AppState
            from shared.models import Command

            clear_webhook_dedup_cache()
            sent_payloads: list[dict[str, object]] = []

            class _FakeResp:
                status = 204
                def __enter__(self): return self
                def __exit__(self, *_a): return False

            def _fake_urlopen(req, timeout=5.0):  # noqa: ARG001
                sent_payloads.append(json.loads(req.data.decode("utf-8")))
                return _FakeResp()

            # 1) Direct notify_session_podium sorting & formatting check
            with mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
                notify_session_podium(
                    "https://discord.com/api/webhooks/test/nh-direct",
                    {
                        "session_id": "nh-direct",
                        "track": "shutoko_revival_project",
                        "group_name": "Night Cut-Up",
                        "mode": "nohesi",
                        "overtake_enabled": True,
                        "drivers": [
                            {"rig_id": "SR1", "driver_name": "Alex", "car": "bmw_m4", "score": 50_000, "best_combo": 5.2, "overtakes": 12, "near_misses": 6},
                            {"rig_id": "SR2", "driver_name": "Mason", "car": "porsche_911", "score": 145_500, "best_combo": 9.8, "overtakes": 34, "near_misses": 19},
                            {"rig_id": "SR3", "driver_name": "Jordan", "car": "gtr_r35", "score": 82_100, "best_combo": 6.4, "overtakes": 21, "near_misses": 10},
                            {"rig_id": "SR5", "driver_name": "Riley", "car": "supra_mk5", "score": 19_000, "best_combo": 3.0, "overtakes": 7, "near_misses": 3},
                        ],
                    },
                )
            self.assertEqual(len(sent_payloads), 1)
            embed = sent_payloads[0]["embeds"][0]  # type: ignore[index]
            self.assertEqual(embed["color"], 0x9333EA)
            self.assertIn("No Hesi", embed["description"])
            fields = embed["fields"]
            self.assertEqual(len(fields), 4)
            self.assertIn("Mason", fields[0]["name"])
            self.assertIn("1st Place", fields[0]["name"])
            self.assertIn("145,500 PTS", fields[0]["value"])
            self.assertIn("Jordan", fields[1]["name"])
            self.assertIn("Alex", fields[2]["name"])
            self.assertIn("#4 — Riley", fields[3]["name"])

            # 2) End-to-end group LAUNCH_RACE -> scores (incl. unnamed SR4) -> KILL_RACE twice -> 1 Discord embed
            clear_webhook_dedup_cache()
            sent_payloads.clear()
            state = AppState(data_dir=tmpdir)
            state.settings.discord_webhook_url = "https://discord.com/api/webhooks/test/nh-e2e"
            state.settings.discord_notify_podiums = True

            grp = state.create_group("SRP Lounge", mode="nohesi")
            for rid, ip, dname in (
                ("SR1", "10.0.0.11", "Alex"),
                ("SR2", "10.0.0.12", "Mason"),
                ("SR3", "10.0.0.13", "Jordan"),
                ("SR4", "10.0.0.14", None),
            ):
                state.upsert_rig(rid, {"ip": ip, "status": "idle", "driver_name": dname, "selected_car": "bmw_m4"})
                state.add_rig_to_group(grp.id, rid)

            cmd_router = create_commands_router(state)
            send_group_cmd = cmd_router.method_routes[("POST", "/command/group/{group_id}")]

            with mock.patch("apps.orchestrator.routers.commands.dispatch_command"), \
                 mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
                bg_start = BackgroundTasks()
                asyncio.run(send_group_cmd(grp.id, Command(rig_id="GROUP", action="LAUNCH_RACE"), bg_start))
                bg_start.run_all()
                sid = state.get_latest_session_id()
                self.assertIsNotNone(sid)
                assert sid is not None

                # Persist scores for Alex and Jordan, live-only score for Mason, and unnamed SR4 (must be excluded)
                state.leaderboard_db.upsert_overtake_score(
                    "SR1", sid, 60_000, driver_name="Alex", car="bmw_m4", track=grp.track, best_combo=5.0, overtakes=14, near_misses=7
                )
                state.leaderboard_db.upsert_overtake_score(
                    "SR3", sid, 25_000, driver_name="Jordan", car="gtr_r35", track=grp.track, best_combo=3.2, overtakes=8, near_misses=4
                )
                state.update_live_overtake(
                    "SR2", driver_name="Mason", group_id=grp.id, session_id=sid, score=90_000, best_score=110_000, combo=8.5, overtakes=28, near_misses=15, track=grp.track, car="porsche_911"
                )
                state.update_live_overtake(
                    "SR4", driver_name="SR4", group_id=grp.id, session_id=sid, score=999_999, best_score=999_999, combo=15.0, overtakes=99, near_misses=99, track=grp.track, car="bmw_m4"
                )

                bg_stop1 = BackgroundTasks()
                bg_stop2 = BackgroundTasks()
                asyncio.run(send_group_cmd(grp.id, Command(rig_id="GROUP", action="KILL_RACE"), bg_stop1))
                asyncio.run(send_group_cmd(grp.id, Command(rig_id="GROUP", action="KILL_RACE"), bg_stop2))
                bg_stop1.run_all()
                bg_stop2.run_all()

            self.assertEqual(len(sent_payloads), 1)
            e2e_embed = sent_payloads[0]["embeds"][0]  # type: ignore[index]
            e2e_fields = e2e_embed["fields"]
            self.assertEqual(len(e2e_fields), 3)
            self.assertIn("Mason", e2e_fields[0]["name"])
            self.assertIn("110,000 PTS", e2e_fields[0]["value"])
            self.assertIn("Alex", e2e_fields[1]["name"])
            self.assertIn("Jordan", e2e_fields[2]["name"])
            for f in e2e_fields:
                self.assertNotIn("SR4", f["name"])


class TestPurePPFilterSelection(unittest.TestCase):
    """Tests for Pure PP filter resolution (CDimagined default + pureHDR fallback)."""

    def test_resolve_pp_filter_rules(self) -> None:
        from shared.utils import resolve_pp_filter

        self.assertEqual(resolve_pp_filter(None), "CDimagined")

        with tempfile.TemporaryDirectory() as tmpdir:
            # Missing system/cfg/ppfilters directory defaults to CDimagined
            self.assertEqual(resolve_pp_filter(tmpdir), "CDimagined")

            pp_dir = Path(tmpdir) / "system" / "cfg" / "ppfilters"
            pp_dir.mkdir(parents=True)

            # Empty directory defaults to CDimagined
            self.assertEqual(resolve_pp_filter(tmpdir), "CDimagined")

            # Exact case-insensitive match preserves on-disk casing
            exact_file = pp_dir / "CDimagined.ini"
            exact_file.write_text("", encoding="utf-8")
            (pp_dir / "pureHDR.ini").write_text("", encoding="utf-8")
            self.assertEqual(resolve_pp_filter(tmpdir), "CDimagined")
            exact_file.unlink()

            lower_file = pp_dir / "cdimagined.ini"
            lower_file.write_text("", encoding="utf-8")
            self.assertEqual(resolve_pp_filter(tmpdir), "cdimagined")
            lower_file.unlink()

            # Prefix variant match prefers Pure variant over other variants
            (pp_dir / "CDimagined_Sol.ini").write_text("", encoding="utf-8")
            (pp_dir / "CDimagined_Pure.ini").write_text("", encoding="utf-8")
            self.assertEqual(resolve_pp_filter(tmpdir), "CDimagined_Pure")
            (pp_dir / "CDimagined_Sol.ini").unlink()
            (pp_dir / "CDimagined_Pure.ini").unlink()

            # Safe fallback to pureHDR when no CDimagined* file is installed
            self.assertEqual(resolve_pp_filter(tmpdir), "pureHDR")

            # Neither CDimagined* nor pureHDR installed returns preferred default
            (pp_dir / "pureHDR.ini").unlink()
            (pp_dir / "default.ini").write_text("", encoding="utf-8")
            self.assertEqual(resolve_pp_filter(tmpdir), "CDimagined")

    def test_launcher_ensure_pure_video_ini_uses_cdimagined_and_fallback(self) -> None:
        import sys
        from unittest.mock import patch

        import shared.utils  # noqa: F401 — ensure module loaded before patch.dict

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        with patch.dict(sys.modules, stubs), tempfile.TemporaryDirectory() as tmpdir:
            from apps.sled.launcher import _ensure_pure_video_ini

            ac_dir = Path(tmpdir) / "ac"
            pp_dir = ac_dir / "system" / "cfg" / "ppfilters"
            pp_dir.mkdir(parents=True)
            cfg_dir = Path(tmpdir) / "Documents" / "Assetto Corsa" / "cfg"
            cfg_dir.mkdir(parents=True)
            video_ini = cfg_dir / "video.ini"

            # 1) CDimagined.ini present -> switches FILTER=pureHDR to CDimagined, preserves [VIDEO] & extra key
            (pp_dir / "CDimagined.ini").write_text("", encoding="utf-8")
            (pp_dir / "pureHDR.ini").write_text("", encoding="utf-8")
            video_ini.write_text(
                "[VIDEO]\n"
                "WIDTH=2560\n"
                "HEIGHT=1440\n"
                "FULLSCREEN=1\n"
                "\n"
                "[POST_PROCESS]\n"
                "ENABLED=0\n"
                "FILTER=pureHDR\n"
                "CUSTOM_KEY=keep_me\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"USERPROFILE": tmpdir}, clear=False):
                chosen = _ensure_pure_video_ini(ac_dir=str(ac_dir))
            self.assertEqual(chosen, "CDimagined")
            text = video_ini.read_text(encoding="utf-8")
            self.assertIn("FILTER=CDimagined\n", text)
            self.assertIn("ENABLED=1\n", text)
            self.assertIn("CUSTOM_KEY=keep_me\n", text)
            self.assertIn("DISABLE_LEGACY_HDR=1\n", text)
            self.assertIn("WIDTH=2560\n", text)
            self.assertIn("HEIGHT=1440\n", text)
            self.assertIn("FULLSCREEN=1\n", text)

            # 2) Only pureHDR.ini present -> safe fallback to pureHDR
            (pp_dir / "CDimagined.ini").unlink()
            with patch.dict(os.environ, {"USERPROFILE": tmpdir}, clear=False):
                chosen_fb = _ensure_pure_video_ini(ac_dir=str(ac_dir))
            self.assertEqual(chosen_fb, "pureHDR")
            self.assertIn("FILTER=pureHDR\n", video_ini.read_text(encoding="utf-8"))

            # 3) Missing [POST_PROCESS] section is appended cleanly with FILTER=CDimagined
            (pp_dir / "CDimagined.ini").write_text("", encoding="utf-8")
            video_ini.write_text("[VIDEO]\nWIDTH=1920\nHEIGHT=1080", encoding="utf-8")
            with patch.dict(os.environ, {"USERPROFILE": tmpdir}, clear=False):
                chosen_new = _ensure_pure_video_ini(ac_dir=str(ac_dir))
            self.assertEqual(chosen_new, "CDimagined")
            appended = video_ini.read_text(encoding="utf-8")
            self.assertIn("DISABLE_LEGACY_HDR=1\n", appended)
            self.assertIn("[POST_PROCESS]\n", appended)
            self.assertIn("FILTER=CDimagined\n", appended)
            self.assertIn("WIDTH=1920\n", appended)

    def test_spectator_write_low_quality_video_ini_uses_cdimagined_and_fallback(self) -> None:
        from unittest.mock import patch

        from apps.orchestrator.services.spectator import _write_low_quality_video_ini

        with tempfile.TemporaryDirectory() as tmpdir:
            ac_dir = Path(tmpdir) / "ac"
            pp_dir = ac_dir / "system" / "cfg" / "ppfilters"
            pp_dir.mkdir(parents=True)
            cfg_dir = Path(tmpdir) / "Documents" / "Assetto Corsa" / "cfg"
            cfg_dir.mkdir(parents=True)
            video_ini = cfg_dir / "video.ini"
            video_ini.write_text(
                "[VIDEO]\n"
                "WIDTH=2560\n"
                "FULLSCREEN=1\n"
                "\n"
                "[POST_PROCESS]\n"
                "FILTER=pureHDR\n",
                encoding="utf-8",
            )

            # 1) CDimagined.ini present -> writes FILTER=CDimagined + spectator overrides + backup
            (pp_dir / "CDimagined.ini").write_text("", encoding="utf-8")
            (pp_dir / "pureHDR.ini").write_text("", encoding="utf-8")
            with patch.dict(os.environ, {"USERPROFILE": tmpdir}, clear=False):
                out = _write_low_quality_video_ini(str(ac_dir))
            self.assertEqual(out, str(video_ini))
            self.assertTrue((cfg_dir / "video.ini.spectator_backup").exists())
            text = video_ini.read_text(encoding="utf-8")
            self.assertIn("FILTER=CDimagined\n", text)
            self.assertIn("WIDTH=1920\n", text)
            self.assertIn("FULLSCREEN=0\n", text)
            self.assertIn("DISABLE_LEGACY_HDR=1\n", text)

            # 2) Only pureHDR.ini present -> safe fallback to pureHDR
            (pp_dir / "CDimagined.ini").unlink()
            with patch.dict(os.environ, {"USERPROFILE": tmpdir}, clear=False):
                out_fb = _write_low_quality_video_ini(str(ac_dir))
            self.assertEqual(out_fb, str(video_ini))
            self.assertIn("FILTER=pureHDR\n", video_ini.read_text(encoding="utf-8"))


class TestLobbyLiveLockAndServerLifecycle(unittest.TestCase):
    """Tests ensuring /lobby only locks onto hosted dedicated server sessions."""

    def test_lobby_ignores_local_rigs_and_reconciles_orphaned_sessions(self) -> None:
        import asyncio
        import sys
        import types
        from unittest import mock

        import shared.utils  # noqa: F401
        import shared.visual_preset  # noqa: F401

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        if "fastapi" in stubs and not hasattr(stubs["fastapi"], "Query"):
            stubs["fastapi"].Query = lambda default=None, **_kw: default  # type: ignore[attr-defined]
        with tempfile.TemporaryDirectory() as tmpdir, mock.patch.dict(sys.modules, stubs):
            from apps.orchestrator.routers import server as server_router
            from apps.orchestrator.routers.commands import create_router as create_commands_router
            from apps.orchestrator.routers.leaderboard import create_router as create_lb_router
            from apps.orchestrator.state import AppState
            from shared.models import Command

            BackgroundTasks = stubs["fastapi"].BackgroundTasks
            state = AppState(data_dir=tmpdir)
            grp = state.create_group("Hosted Race", mode="racing")
            state.upsert_rig("SR1", {"ip": "10.0.0.11", "status": "racing", "driver_name": "Alex", "selected_car": "bmw_m4"})
            state.add_rig_to_group(grp.id, "SR1")

            # Orphaned group session + unhosted local session while NO servers are running
            orphaned_sid = state.start_race_session(track="monza", group_name=grp.name, group_id=grp.id, rig_ids=["SR1"], session_id="orphaned-1")
            local_sid = state.start_race_session(track="monza", group_name="Solo (SR1)", group_id=None, rig_ids=["SR1"], session_id="local-1")
            state.server_status = "online"

            class _FakeServerMgr:
                def __init__(self) -> None:
                    self._servers: dict[str, object] = {}
                    self.stop_calls: list[str] = []
                    self.stop_all_calls = 0

                def get_servers(self) -> list[dict[str, object]]:
                    out: list[dict[str, object]] = []
                    for gid, srv in self._servers.items():
                        proc = getattr(srv, "process", None)
                        alive = proc is not None and proc.poll() is None
                        out.append({"group_id": gid, "status": "running" if alive else "stopped"})
                    return out

                def stop_server(self, gid: str) -> dict[str, str]:
                    self.stop_calls.append(gid)
                    self._servers.pop(gid, None)
                    return {"status": "success"}

                def stop_all(self) -> None:
                    self.stop_all_calls += 1
                    self._servers.clear()

            fake_mgr = _FakeServerMgr()
            prev_mgr = server_router._manager
            try:
                state.ac_server_manager = fake_mgr
                server_router._manager = fake_mgr
                lb_router = create_lb_router(state)
                get_lobby = lb_router.method_routes[("GET", "/lobby")]

                # 1) Local racing rig + orphaned sessions + 0 running servers => NOT live locked
                lobby = asyncio.run(get_lobby())
                self.assertFalse(lobby["has_live_session"])
                self.assertEqual(lobby["server_status"], "offline")
                self.assertEqual(lobby["active_servers"], [])
                sessions_by_id = {s["session_id"]: s for s in lobby["sessions"]}  # type: ignore[union-attr]
                self.assertEqual(sessions_by_id[orphaned_sid]["status"], "finished")
                self.assertEqual(sessions_by_id[local_sid]["status"], "finished")

                # 2) Active hosted server => live locked = True
                fake_proc = mock.MagicMock()
                fake_proc.poll.return_value = None
                fake_srv = types.SimpleNamespace(
                    group_id=grp.id,
                    group_name=grp.name,
                    track="monza",
                    track_layout="",
                    ai_mode="race",
                    port=9600,
                    http_port=8080,
                    process=fake_proc,
                    udp_bridge=None,
                )
                fake_mgr._servers[grp.id] = fake_srv
                state.start_race_session(track="monza", group_name=grp.name, group_id=grp.id, rig_ids=["SR1"], session_id="live-1")
                lobby_live = asyncio.run(get_lobby())
                self.assertTrue(lobby_live["has_live_session"])
                self.assertEqual(lobby_live["server_status"], "online")
                self.assertEqual(len(lobby_live["active_servers"]), 1)  # type: ignore[arg-type]

                # 3) POST /server/stop/{group_id} stops server and finishes session
                srv_router = server_router.create_router(state)
                state.ac_server_manager = fake_mgr
                server_router._manager = fake_mgr
                stop_server_fn = srv_router.method_routes[("POST", "/stop/{group_id}")]
                asyncio.run(stop_server_fn(grp.id))
                self.assertIn(grp.id, fake_mgr.stop_calls)
                lobby_after_stop = asyncio.run(get_lobby())
                self.assertFalse(lobby_after_stop["has_live_session"])
                self.assertEqual(lobby_after_stop["server_status"], "offline")

                # 4) Group KILL_RACE stops running group server and clears live lock
                fake_mgr._servers[grp.id] = fake_srv
                state.start_race_session(track="monza", group_name=grp.name, group_id=grp.id, rig_ids=["SR1"], session_id="live-2")
                cmd_router = create_commands_router(state)
                send_group_cmd = cmd_router.method_routes[("POST", "/command/group/{group_id}")]
                with mock.patch("apps.orchestrator.routers.commands.dispatch_command"):
                    bg = BackgroundTasks()
                    asyncio.run(send_group_cmd(grp.id, Command(rig_id="GROUP", action="KILL_RACE"), bg))
                    bg.run_all()
                self.assertNotIn(grp.id, fake_mgr._servers)
                lobby_after_kill = asyncio.run(get_lobby())
                self.assertFalse(lobby_after_kill["has_live_session"])

                # 5) Panic kill_all invokes stop_all and clears live lock
                fake_mgr._servers[grp.id] = fake_srv
                state.start_race_session(track="monza", group_name=grp.name, group_id=grp.id, rig_ids=["SR1"], session_id="live-3")
                kill_all_fn = cmd_router.method_routes[("POST", "/command/kill_all")]
                with mock.patch("apps.orchestrator.routers.commands.dispatch_command"):
                    bg2 = BackgroundTasks()
                    asyncio.run(kill_all_fn(bg2))
                    bg2.run_all()
                self.assertEqual(fake_mgr.stop_all_calls, 1)
                lobby_after_panic = asyncio.run(get_lobby())
                self.assertFalse(lobby_after_panic["has_live_session"])
            finally:
                server_router._manager = prev_mgr

    def test_lobby_tsx_uses_has_live_session_not_active_rigs(self) -> None:
        lobby_path = Path(__file__).resolve().parent.parent / "apps" / "orchestrator" / "frontend" / "src" / "Lobby.tsx"
        src = lobby_path.read_text(encoding="utf-8")
        self.assertIn("data?.has_live_session", src)
        block_start = src.index("const hasLiveActivity = useMemo")
        block_end = src.index("}, [", block_start) + 80
        live_block = src[block_start:block_end]
        self.assertNotIn("active_rigs", live_block)
        self.assertIn(".filter(s => s.status === 'racing')", src)


class TestVisualPresetDistribution(unittest.TestCase):
    """Tests for bundling, merging, applying, and transmitting Imagined_Visuals_(Ultra).cmpreset."""

    def test_bundled_preset_loads_and_applies_with_display_preservation(self) -> None:
        from shared.visual_preset import apply_visual_preset, load_visual_preset

        preset = load_visual_preset()
        self.assertIn("VideoData", preset)
        self.assertIn("GraphicsData", preset)
        self.assertIn("OculusData", preset)

        with tempfile.TemporaryDirectory() as tmpdir:
            ac_dir = Path(tmpdir) / "ac"
            pp_dir = ac_dir / "system" / "cfg" / "ppfilters"
            pp_dir.mkdir(parents=True)
            (pp_dir / "CDimagined.ini").write_text("", encoding="utf-8")
            (pp_dir / "pureHDR.ini").write_text("", encoding="utf-8")
            graphics_ini = ac_dir / "system" / "cfg" / "graphics.ini"
            graphics_ini.write_text("[HEADER]\nVERSION=1\n", encoding="utf-8")

            docs_cfg = Path(tmpdir) / "Documents" / "Assetto Corsa" / "cfg"
            docs_cfg.mkdir(parents=True)
            video_ini = docs_cfg / "video.ini"
            video_ini.write_text(
                "[CAMERA]\n"
                "MODE=TRIPLE\n"
                "\n"
                "[REFRESH]\n"
                "VALUE=165\n"
                "\n"
                "[VIDEO]\n"
                "WIDTH=3440\n"
                "HEIGHT=1440\n"
                "REFRESH=165\n"
                "INDEX=1\n"
                "FULLSCREEN=1\n"
                "ANISOTROPIC=4\n"
                "SHADOW_MAP_SIZE=1024\n"
                "VSYNC=1\n"
                "\n"
                "[POST_PROCESS]\n"
                "FILTER=pureHDR\n",
                encoding="utf-8",
            )
            oculus_ini = docs_cfg / "oculus.ini"
            oculus_ini.write_text("[SETTINGS]\nPIXEL_PER_DISPLAY=1.5\n", encoding="utf-8")

            res = apply_visual_preset(ac_dir=str(ac_dir), documents_dir=str(Path(tmpdir) / "Documents"))
            self.assertTrue(res["applied"])
            self.assertEqual(res["filter"], "CDimagined")
            self.assertTrue(res["video_ini"])
            self.assertTrue(res["graphics_ini"])
            self.assertTrue(res["oculus_ini"])

            video_txt = video_ini.read_text(encoding="utf-8")
            # Ultra quality keys enforced
            for expected in (
                "WORLD_DETAIL=5\n",
                "SIZE=2048\n",
                "FARPLANE=2500\n",
                "HQ=1\n",
                "AASAMPLES=4\n",
                "ANISOTROPIC=16\n",
                "SHADOW_MAP_SIZE=4096\n",
                "VSYNC=0\n",
                "FPS_CAP_MS=0\n",
                "DISABLE_LEGACY_HDR=1\n",
                "FILTER=CDimagined\n",
            ):
                self.assertIn(expected, video_txt)

            # Per-rig display layout keys preserved
            for preserved in (
                "WIDTH=3440\n",
                "HEIGHT=1440\n",
                "REFRESH=165\n",
                "INDEX=1\n",
                "FULLSCREEN=1\n",
                "VALUE=165\n",
                "MODE=TRIPLE\n",
            ):
                self.assertIn(preserved, video_txt)

            # DX11 graphics.ini updated without losing existing sections
            gfx_txt = graphics_ini.read_text(encoding="utf-8")
            self.assertIn("[HEADER]\nVERSION=1\n", gfx_txt)
            for expected_dx11 in (
                "MAXIMUM_FRAME_LATENCY=0\n",
                "MIP_LOD_BIAS=0\n",
                "SHADOW_MAP_BIAS_0=0.000002\n",
                "SHADOW_MAP_BIAS_1=0.000015\n",
                "SHADOW_MAP_BIAS_2=0.0003\n",
                "ALLOW_UNSUPPORTED_DX10=0\n",
                "SKYBOX_REFLECTION_GAIN=1\n",
            ):
                self.assertIn(expected_dx11, gfx_txt)

            # OculusData merged cleanly
            oc_txt = oculus_ini.read_text(encoding="utf-8")
            self.assertIn("PIXEL_PER_DISPLAY=1\n", oc_txt)
            self.assertIn("AUTOSELECT_RIFT_AUDIO_DEVICE=0\n", oc_txt)

            # Fallback to pureHDR when CDimagined.ini is absent
            (pp_dir / "CDimagined.ini").unlink()
            res_fb = apply_visual_preset(ac_dir=str(ac_dir), documents_dir=str(Path(tmpdir) / "Documents"))
            self.assertEqual(res_fb["filter"], "pureHDR")
            self.assertIn("FILTER=pureHDR\n", video_ini.read_text(encoding="utf-8"))

    def test_sync_visual_preset_route_launch_payload_and_command_handler(self) -> None:
        import asyncio
        import sys
        from unittest import mock

        import shared.utils  # noqa: F401
        import shared.visual_preset  # noqa: F401

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        with tempfile.TemporaryDirectory() as tmpdir, mock.patch.dict(sys.modules, stubs):
            from apps.orchestrator.routers.commands import create_router as create_commands_router
            from apps.orchestrator.routers.settings import create_router as create_settings_router
            from apps.orchestrator.state import AppState
            from apps.sled.command_handler import CommandHandler
            from shared.models import Command
            from shared.visual_preset import load_visual_preset

            BackgroundTasks = stubs["fastapi"].BackgroundTasks
            state = AppState(data_dir=tmpdir)
            state.upsert_rig("SR1", {"ip": "10.0.0.11", "status": "idle", "selected_car": "bmw_m4"})
            state.upsert_rig("SR2", {"ip": "10.0.0.12", "status": "idle", "selected_car": "bmw_m4"})

            # 1) POST /sync/visual-preset dispatches APPLY_VISUAL_PRESET with preset payload
            settings_router = create_settings_router(state)
            push_fn = settings_router.method_routes[("POST", "/sync/visual-preset")]
            dispatched: list[dict[str, object]] = []
            with mock.patch(
                "apps.orchestrator.routers.settings.dispatch_command",
                side_effect=lambda _ip, _port, p: dispatched.append(p),
            ):
                bg = BackgroundTasks()
                res = asyncio.run(push_fn(bg, {"rig_ids": ["SR1"], "sync_target_path": tmpdir}))
                bg.run_all()
            self.assertEqual(res["status"], "success")
            self.assertEqual(res["rigs_notified"], ["SR1"])
            self.assertEqual(len(dispatched), 1)
            self.assertEqual(dispatched[0]["action"], "APPLY_VISUAL_PRESET")
            self.assertIn("VideoData", dispatched[0]["visual_preset"])  # type: ignore[operator]

            # 2) CommandHandler._dispatch APPLY_VISUAL_PRESET applies preset to disk
            ac_dir = Path(tmpdir) / "ac"
            (ac_dir / "system" / "cfg" / "ppfilters").mkdir(parents=True)
            (ac_dir / "system" / "cfg" / "ppfilters" / "CDimagined.ini").write_text("", encoding="utf-8")
            docs_cfg = Path(tmpdir) / "Documents" / "Assetto Corsa" / "cfg"
            docs_cfg.mkdir(parents=True)
            (docs_cfg / "video.ini").write_text("[VIDEO]\nWIDTH=1920\nHEIGHT=1080\n", encoding="utf-8")

            agent = mock.MagicMock()
            agent.status = "idle"
            agent.selected_car = "bmw_m4"
            cfg = mock.MagicMock()
            cfg.command_port = 5000
            cfg.local_ac_folder = str(ac_dir)
            cfg.orchestrator_ip = "10.0.0.1"
            handler = CommandHandler(agent, cfg)
            with mock.patch.dict(os.environ, {"USERPROFILE": tmpdir}, clear=False):
                handler._dispatch({
                    "action": "APPLY_VISUAL_PRESET",
                    "sync_target_path": str(ac_dir),
                    "visual_preset": load_visual_preset(),
                })
            self.assertIn("FILTER=CDimagined\n", (docs_cfg / "video.ini").read_text(encoding="utf-8"))
            self.assertIn("SHADOW_MAP_BIAS_0=0.000002\n", (ac_dir / "system" / "cfg" / "graphics.ini").read_text(encoding="utf-8"))

            # 3) LAUNCH_RACE includes visual_preset and CommandHandler forwards it to launch_race
            cmd_router = create_commands_router(state)
            send_cmd = cmd_router.method_routes[("POST", "/command")]
            launch_dispatched: list[dict[str, object]] = []
            with mock.patch(
                "apps.orchestrator.routers.commands.dispatch_command",
                side_effect=lambda _ip, _port, p: launch_dispatched.append(p),
            ):
                bg_launch = BackgroundTasks()
                asyncio.run(send_cmd(Command(rig_id="SR1", action="LAUNCH_RACE", track="monza"), bg_launch))
                bg_launch.run_all()
            self.assertEqual(len(launch_dispatched), 1)
            self.assertIn("visual_preset", launch_dispatched[0])
            handler._dispatch(launch_dispatched[0])
            forwarded = agent.launch_race.call_args[0][0]
            self.assertIn("VideoData", forwarded["visual_preset"])


class TestRejoinWeatherAndTimeOfDay(unittest.TestCase):
    """Tests for single-rig detach/rejoin, consolidated weather, and accurate SUN_ANGLE time mapping."""

    def test_single_rig_remove_and_rejoin_live_group_session(self) -> None:
        import asyncio
        import sys
        import types
        from unittest import mock

        import shared.utils  # noqa: F401
        import shared.visual_preset  # noqa: F401

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        with tempfile.TemporaryDirectory() as tmpdir, mock.patch.dict(sys.modules, stubs):
            from apps.orchestrator.routers import server as server_router
            from apps.orchestrator.routers.commands import create_router as create_commands_router
            from apps.orchestrator.routers.groups import create_router as create_groups_router
            from apps.orchestrator.services.acserver import ACServerManager
            from apps.orchestrator.state import AppState
            from shared.models import Command, RigGroupAddRig

            BackgroundTasks = stubs["fastapi"].BackgroundTasks
            state = AppState(data_dir=tmpdir)
            state.settings.discord_webhook_url = "https://discord.com/api/webhooks/test/rejoin"
            state.settings.discord_notify_podiums = True

            grp = state.create_group("Live Rejoin Group", mode="racing")
            grp.track = "ks_silverstone"
            grp.track_layout = "gp"
            grp.weather = "16"
            grp.sun_angle = -16
            for rid, ip in (("SR1", "10.0.0.11"), ("SR2", "10.0.0.12"), ("SR3", "10.0.0.13")):
                state.upsert_rig(rid, {"ip": ip, "status": "idle", "selected_car": "ks_ferrari_488_gt3"})
                state.add_rig_to_group(grp.id, rid)

            fake_mgr = types.SimpleNamespace(
                _servers={grp.id: object()},
                get_server_connection_info=lambda gid: {
                    "ip": "192.168.108.100",
                    "port": 9602,
                    "http_port": 8082,
                    "server_name": "Ridge - Live Rejoin Group",
                    "backend": "assettoserver",
                    "is_assettoserver": True,
                    "track_layout": "gp",
                    "csp_features": ["WEATHERFX_V1", "SPECTATING_AWARE"],
                } if gid == grp.id else None,
                get_server_ip_port=lambda gid: ("192.168.108.100", 9602, 8082) if gid == grp.id else None,
                stop_server=lambda _gid: {"status": "success"},
                get_servers=lambda: [{"group_id": grp.id, "status": "running"}],
            )
            prev_mgr = server_router._manager
            try:
                state.ac_server_manager = fake_mgr
                server_router._manager = fake_mgr
                cmd_router = create_commands_router(state)
                grp_router = create_groups_router(state)
                send_cmd = cmd_router.method_routes[("POST", "/command")]
                send_group_cmd = cmd_router.method_routes[("POST", "/command/group/{group_id}")]
                add_rig_fn = grp_router.method_routes[("POST", "/{group_id}/rigs")]
                del_rig_fn = grp_router.method_routes[("DELETE", "/{group_id}/rigs/{rig_id}")]

                podium_calls: list[str] = []
                dispatched: list[tuple[str, dict[str, object]]] = []
                with mock.patch(
                    "apps.orchestrator.routers.commands.dispatch_command",
                    side_effect=lambda ip, _port, payload: dispatched.append((ip, payload)),
                ), mock.patch(
                    "apps.orchestrator.services.discord.notify_session_podium",
                    side_effect=lambda _url, st: podium_calls.append(str(st.get("session_id"))),
                ):
                    # 1) Start 3-rig group session
                    bg_start = BackgroundTasks()
                    asyncio.run(send_group_cmd(grp.id, Command(rig_id="GROUP", action="LAUNCH_RACE"), bg_start))
                    bg_start.run_all()
                    sid = state.get_latest_session_id()
                    self.assertIsNotNone(sid)
                    assert sid is not None

                    # 2) Remove SR2 mid-session (KILL_RACE + remove from group)
                    bg_rm = BackgroundTasks()
                    asyncio.run(send_cmd(Command(rig_id="SR2", action="KILL_RACE"), bg_rm))
                    bg_rm.run_all()
                    asyncio.run(del_rig_fn(grp.id, "SR2"))

                    sessions = state.get_all_sessions()
                    active = next(s for s in sessions if s["session_id"] == sid)
                    self.assertEqual(active["status"], "racing")
                    self.assertEqual(active["rig_ids"], ["SR1", "SR3"])
                    self.assertIsNone(state.get_rig("SR2")["current_session_id"])  # type: ignore[index]
                    self.assertEqual(state.get_rig("SR1")["current_session_id"], sid)  # type: ignore[index]
                    self.assertEqual(podium_calls, [])

                    # 3) Re-add SR2 and send single-rig LAUNCH_RACE -> rejoins SAME live session with server metadata
                    dispatched.clear()
                    asyncio.run(add_rig_fn(grp.id, RigGroupAddRig(rig_id="SR2")))
                    bg_join = BackgroundTasks()
                    asyncio.run(send_cmd(Command(rig_id="SR2", action="LAUNCH_RACE"), bg_join))
                    bg_join.run_all()

                    active_after = next(s for s in state.get_all_sessions() if s["session_id"] == sid)
                    self.assertEqual(active_after["status"], "racing")
                    self.assertIn("SR2", active_after["rig_ids"])  # type: ignore[operator]
                    self.assertEqual(state.get_rig("SR2")["current_session_id"], sid)  # type: ignore[index]
                    self.assertEqual(len(dispatched), 1)
                    _, join_payload = dispatched[0]
                    self.assertTrue(join_payload["use_server"])
                    self.assertEqual(join_payload["server_ip"], "192.168.108.100")
                    self.assertEqual(join_payload["server_port"], 9602)
                    self.assertEqual(join_payload["server_http_port"], 8082)
                    self.assertTrue(join_payload["use_csp_extended"])
                    self.assertEqual(join_payload["csp_features"], ["WEATHERFX_V1", "SPECTATING_AWARE"])
                    self.assertEqual(join_payload["track_layout"], "gp")
                    self.assertEqual(join_payload["sun_angle"], -16)
                    self.assertEqual(join_payload["weather"], "16")

                    # 4) KILL_RACE on SR1, SR3, then last rig SR2 finishes the session cleanly
                    bg_k1 = BackgroundTasks()
                    asyncio.run(send_cmd(Command(rig_id="SR1", action="KILL_RACE"), bg_k1))
                    bg_k1.run_all()
                    bg_k3 = BackgroundTasks()
                    asyncio.run(send_cmd(Command(rig_id="SR3", action="KILL_RACE"), bg_k3))
                    bg_k3.run_all()
                    self.assertEqual(next(s for s in state.get_all_sessions() if s["session_id"] == sid)["status"], "racing")
                    bg_k2 = BackgroundTasks()
                    asyncio.run(send_cmd(Command(rig_id="SR2", action="KILL_RACE"), bg_k2))
                    bg_k2.run_all()
                    self.assertEqual(next(s for s in state.get_all_sessions() if s["session_id"] == sid)["status"], "finished")

                # 5) server_cfg.ini sets CAN_JOIN=1 in Race-only mode and clean welcome.txt
                mgr = ACServerManager(state)
                cfg_dir = Path(tmpdir) / "srv_cfg"
                cfg_text = mgr._write_server_cfg(
                    config_dir=str(cfg_dir),
                    name="OpenRace",
                    track="monza",
                    cars=["ks_ferrari_488_gt3"],
                    udp_port=9600,
                    tcp_port=9600,
                    http_port=8080,
                    race_laps=5,
                    practice_time=0,
                    qualy_time=0,
                    max_clients=8,
                    weather="15",
                    practice_enabled=False,
                    qualy_enabled=False,
                    race_enabled=True,
                    write_to_disk=True,
                )
                assert cfg_text is not None
                self.assertIn("CAN_JOIN=1\n", cfg_text)
                welcome_text = (cfg_dir / "cfg" / "welcome.txt").read_text(encoding="utf-8")
                self.assertEqual(welcome_text, "Welcome to Ridge - OpenRace!")
                self.assertNotIn("For testing, rain", welcome_text)
            finally:
                server_router._manager = prev_mgr

    def test_consolidated_weather_options_and_normalization(self) -> None:
        from shared.constants import WEATHER_OPTIONS, normalize_weather_id

        expected_ids = ["15", "16", "17", "19", "20", "6", "7", "8", "1"]
        actual_ids = [w.id for w in WEATHER_OPTIONS]
        self.assertEqual(actual_ids, expected_ids)
        names_lower = {w.name.lower() for w in WEATHER_OPTIONS}
        for removed in ("none", "snow", "sleet", "tornado", "hurricane", "sand", "dust"):
            self.assertNotIn(removed, names_lower)

        # Legacy / extended IDs map cleanly onto the 9 consolidated IDs
        self.assertEqual(normalize_weather_id("0"), "1")
        self.assertEqual(normalize_weather_id("4"), "6")
        self.assertEqual(normalize_weather_id("18"), "17")
        self.assertEqual(normalize_weather_id("21"), "20")
        self.assertEqual(normalize_weather_id("27"), "8")
        self.assertEqual(normalize_weather_id("None"), "15")
        self.assertEqual(normalize_weather_id("3_clear"), "15")
        self.assertEqual(normalize_weather_id("6_heavy_clouds"), "19")
        self.assertEqual(normalize_weather_id(None), "15")

    def test_sun_angle_to_seconds_consistency_across_stack(self) -> None:
        import sys
        from unittest import mock

        import shared.utils  # noqa: F401
        import shared.visual_preset  # noqa: F401

        expected_cases = [
            (-112, 21600),  # 06:00 Dawn
            (-88, 27000),   # 07:30 Sunrise
            (-64, 32400),   # 09:00 Morning
            (-16, 43200),   # 12:00 Midday
            (0, 46800),     # 13:00 Early Afternoon
            (32, 54000),    # 15:00 Afternoon
            (88, 66600),    # 18:30 Sunset
            (152, 81000),   # 22:30 Night
            (176, 0),       # 00:00 Midnight
        ]

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        with tempfile.TemporaryDirectory() as tmpdir, mock.patch.dict(sys.modules, stubs):
            from apps.orchestrator.services.acserver import ACServerManager
            from apps.orchestrator.services.spectator import _generate_spectator_race_ini
            from apps.orchestrator.state import AppState
            from apps.sled.launcher import _sun_angle_to_seconds
            from shared.utils import sun_angle_to_seconds

            state = AppState(data_dir=tmpdir)
            mgr = ACServerManager(state)

            for angle, expected_sec in expected_cases:
                self.assertEqual(sun_angle_to_seconds(angle), expected_sec, msg=f"shared angle={angle}")
                self.assertEqual(_sun_angle_to_seconds(angle), expected_sec, msg=f"launcher angle={angle}")

                # Kunos server_cfg.ini __CM_WFX_TIME matches exact AC formula
                cfg_text = mgr._write_server_cfg(
                    config_dir=tmpdir,
                    name="TimeTest",
                    track="monza",
                    cars=["ks_ferrari_488_gt3"],
                    udp_port=9600,
                    tcp_port=9600,
                    http_port=8080,
                    race_laps=5,
                    practice_time=0,
                    qualy_time=0,
                    max_clients=6,
                    weather="15",
                    sun_angle=angle,
                    enable_csp=True,
                    is_assettoserver=False,
                    write_to_disk=False,
                )
                assert cfg_text is not None
                self.assertIn(f"SUN_ANGLE={angle}\n", cfg_text)
                self.assertIn(f"__CM_WFX_TIME={expected_sec}\n", cfg_text)

                # Spectator race.ini [TIME] TIME= matches exact AC formula
                with mock.patch.dict(os.environ, {"USERPROFILE": tmpdir}, clear=False):
                    spec_ini = _generate_spectator_race_ini(
                        "192.168.108.100", 9600, 8080, "monza", "", "ks_ferrari_488_gt3", float(angle)
                    )
                    spec_text = Path(spec_ini).read_text(encoding="utf-8")
                    self.assertIn(f"SUN_ANGLE={float(angle):.2f}\n", spec_text)
                    self.assertIn(f"TIME={expected_sec}\n", spec_text)

        # Verify GroupManager.tsx TIME_STEPS labels & angles match AC formula
        gm_path = Path(__file__).resolve().parent.parent / "apps" / "orchestrator" / "frontend" / "src" / "components" / "GroupManager.tsx"
        gm_src = gm_path.read_text(encoding="utf-8")
        self.assertIn("{ angle: -112, label: 'Dawn (6:00 AM)' }", gm_src)
        self.assertIn("{ angle: -16,  label: 'Midday (12:00 PM)' }", gm_src)
        self.assertIn("{ angle: 88,   label: 'Sunset (6:30 PM)' }", gm_src)
        self.assertIn("{ angle: 152,  label: 'Night (10:30 PM)' }", gm_src)

    def test_temp_grip_wiring_traffic_presets_and_cleanup(self) -> None:
        import sys
        from unittest import mock

        import shared.utils  # noqa: F401
        import shared.visual_preset  # noqa: F401

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        with tempfile.TemporaryDirectory() as tmpdir, mock.patch.dict(sys.modules, stubs):
            from apps.orchestrator.services.acserver import ACServerManager
            from apps.orchestrator.state import AppState

            state = AppState(data_dir=tmpdir)
            mgr = ACServerManager(state)
            cfg_text = mgr._write_server_cfg(
                config_dir=tmpdir,
                name="EnvTest",
                track="monza",
                cars=["ks_ferrari_488_gt3"],
                udp_port=9600,
                tcp_port=9600,
                http_port=8080,
                race_laps=5,
                practice_time=0,
                qualy_time=0,
                max_clients=6,
                weather="15",
                ambient_temp=34,
                track_grip=88,
                write_to_disk=False,
            )
            assert cfg_text is not None
            self.assertIn("SESSION_START=88\n", cfg_text)
            self.assertIn("BASE_TEMPERATURE_AMBIENT=34\n", cfg_text)
            self.assertIn("BASE_TEMPERATURE_ROAD=31\n", cfg_text)

            # Clamping bounds check
            clamped_cfg = mgr._write_server_cfg(
                config_dir=tmpdir,
                name="ClampTest",
                track="monza",
                cars=["ks_ferrari_488_gt3"],
                udp_port=9600,
                tcp_port=9600,
                http_port=8080,
                race_laps=5,
                practice_time=0,
                qualy_time=0,
                max_clients=6,
                weather="15",
                ambient_temp=99,
                track_grip=10,
                write_to_disk=False,
            )
            assert clamped_cfg is not None
            self.assertIn("SESSION_START=50\n", clamped_cfg)
            self.assertIn("BASE_TEMPERATURE_AMBIENT=45\n", clamped_cfg)
            self.assertIn("BASE_TEMPERATURE_ROAD=42\n", clamped_cfg)

            # preview_group_configs wires group ambient_temp and track_grip
            grp = state.create_group("PreviewEnv", mode="racing")
            grp.ambient_temp = 29
            grp.track_grip = 93
            preview = mgr.preview_group_configs(grp.id)
            self.assertIn("SESSION_START=93\n", str(preview.get("config", "")))
            self.assertIn("BASE_TEMPERATURE_AMBIENT=29\n", str(preview.get("config", "")))
            self.assertIn("BASE_TEMPERATURE_ROAD=26\n", str(preview.get("config", "")))

        repo_root = Path(__file__).resolve().parent.parent
        # Verify shared harder traffic presets & imports
        presets_src = (
            repo_root / "apps" / "orchestrator" / "frontend" / "src" / "utils" / "trafficPresets.ts"
        ).read_text(encoding="utf-8")
        for expected in (
            "density: 10,",
            "pool: 20,",
            "maxSpeed: 110,",
            "aggression: 0.50,",
            "density: 16,",
            "pool: 30,",
            "maxSpeed: 120,",
            "aggression: 0.75,",
            "density: 24,",
            "pool: 40,",
            "maxSpeed: 125,",
            "aggression: 0.95,",
            "density: 32,",
            "pool: 50,",
            "maxSpeed: 135,",
            "aggression: 1.00,",
        ):
            self.assertIn(expected, presets_src)

        gm_src = (repo_root / "apps" / "orchestrator" / "frontend" / "src" / "components" / "GroupManager.tsx").read_text(encoding="utf-8")
        groups_mod_src = (repo_root / "apps" / "orchestrator" / "frontend" / "src" / "components" / "modules" / "GroupsModule.tsx").read_text(encoding="utf-8")
        self.assertIn("from '../utils/trafficPresets'", gm_src)
        self.assertIn("from '../../utils/trafficPresets'", groups_mod_src)
        self.assertNotIn("CUSTOM_TRAFFIC_PRESETS", groups_mod_src)
        self.assertNotIn("mode !== 'solo'", gm_src)

        # Verify stale files removed
        for rel in (
            "logs.txt",
            "assists.ini",
            "controls.ini",
            "ff_post_process.ini",
            "oculus.ini",
            "race.ini",
            "video.ini",
            "apps/orchestrator/frontend/vite.config.ts.timestamp-1774566879141-404bed4c6a453.mjs",
            "scripts/add_test_lap.py",
            "scripts/clear_test_laps.py",
            "scripts/test_directx_input.py",
            "scripts/test_inputs.py",
        ):
            self.assertFalse((repo_root / rel).exists(), msg=f"Expected stale file removed: {rel}")

        # Verify Dashboard / Reports / ContentSync / Settings polish
        dash_src = (repo_root / "apps" / "orchestrator" / "frontend" / "src" / "components" / "modules" / "DashboardModule.tsx").read_text(encoding="utf-8")
        self.assertNotIn(".size || 1", dash_src)
        self.assertNotIn("serverStatus === 'offline' && activeRigs.length > 0", dash_src)
        self.assertIn("formatLapTime(top10Today[0].lap_time_ms)", dash_src)

        reports_src = (repo_root / "apps" / "orchestrator" / "frontend" / "src" / "components" / "modules" / "ReportsModule.tsx").read_text(encoding="utf-8")
        self.assertIn("entry.wins ?? entry.fastest_laps", reports_src)
        self.assertIn("formatCatalogName(c.car)", reports_src)
        self.assertIn("formatCatalogName(t.track)", reports_src)

        sync_src = (repo_root / "apps" / "orchestrator" / "frontend" / "src" / "components" / "modules" / "ContentSyncModule.tsx").read_text(encoding="utf-8")
        self.assertNotIn("/MT:8 /Z", sync_src)

        settings_src = (repo_root / "apps" / "orchestrator" / "frontend" / "src" / "components" / "modules" / "SettingsModule.tsx").read_text(encoding="utf-8")
        self.assertNotIn("Allow Drag Reduction System", settings_src)
        self.assertIn("Rig Kiosk Branding & Media", settings_src)
        self.assertIn("Advanced Engine Options", settings_src)


class TestReliableRobocopySync(unittest.TestCase):
    def test_sync_mods_uses_fast_safe_robocopy_flags_and_handles_timeout(self) -> None:
        import subprocess
        import sys
        from unittest.mock import patch

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        with patch.dict(sys.modules, stubs), tempfile.TemporaryDirectory() as tmpdir:
            from apps.sled.config import SledConfig
            from apps.sled.launcher import sync_mods

            src = Path(tmpdir) / "admin_ac"
            dst = Path(tmpdir) / "rig_ac"
            (src / "content" / "cars" / "demo_car").mkdir(parents=True)
            (src / "content" / "tracks" / "demo_track").mkdir(parents=True)
            (src / "extension").mkdir(parents=True)
            (src / "extension" / "config.ini").write_text("", encoding="utf-8")
            (src / "dwrite.dll").write_bytes(b"dll")

            cfg = SledConfig(admin_shared_folder=str(src), local_ac_folder=str(dst))
            fake_ok = MagicMock(
                returncode=1,
                stdout="   Dirs :  10  0  10  0  0  0\n   Files :  42  3  39  0  0  0\n   Bytes :  1.2 g  100 m  1.1 g  0  0  0\n",
                stderr="",
            )

            with patch("apps.sled.launcher.IS_WINDOWS", True), patch(
                "apps.sled.launcher.subprocess.run", return_value=fake_ok
            ) as mock_run:
                ok = sync_mods(
                    cfg,
                    sync_cars=True,
                    sync_tracks=True,
                    sync_csp=True,
                    sync_weather=False,
                )

            self.assertTrue(ok)
            self.assertEqual(mock_run.call_count, 4)
            for call in mock_run.call_args_list:
                cmd = call.args[0]
                kwargs = call.kwargs
                self.assertNotIn("/Z", cmd)
                self.assertNotIn("/XO", cmd)
                for flag in ("/FFT", "/DST", "/NP", "/NFL", "/NDL"):
                    self.assertIn(flag, cmd)
                self.assertIs(kwargs.get("stdin"), subprocess.DEVNULL)
                self.assertIs(kwargs.get("stdout"), subprocess.PIPE)
                self.assertIs(kwargs.get("stderr"), subprocess.PIPE)
                self.assertIsNotNone(kwargs.get("timeout"))
                if cmd[3] == "dwrite.dll":
                    self.assertEqual(kwargs.get("timeout"), 120)
                else:
                    for flag in ("/E", "/XJ", "/MT:4"):
                        self.assertIn(flag, cmd)

            with patch("apps.sled.launcher.IS_WINDOWS", True), patch(
                "apps.sled.launcher.subprocess.run",
                side_effect=subprocess.TimeoutExpired(cmd="robocopy", timeout=1800),
            ):
                ok_timeout = sync_mods(cfg, sync_cars=True, sync_tracks=False, sync_csp=False)
            self.assertFalse(ok_timeout)

    def test_command_handler_sync_mods_is_nonblocking_deduped_and_recovers_status(self) -> None:
        import sys
        import threading
        from unittest.mock import patch

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        with patch.dict(sys.modules, stubs):
            from apps.sled.command_handler import CommandHandler
            from apps.sled.config import SledConfig

            agent = MagicMock()
            agent.status = "racing"
            cfg = SledConfig(admin_shared_folder=r"\\ADMIN-PC\ac", local_ac_folder=r"C:\AC")
            handler = CommandHandler(agent, cfg)

            started = threading.Event()
            release = threading.Event()
            call_count = 0

            def fake_sync_mods(*args, **kwargs):
                nonlocal call_count
                call_count += 1
                started.set()
                release.wait(timeout=5)
                return True

            with patch("apps.sled.launcher.sync_mods", side_effect=fake_sync_mods):
                handler._dispatch({"action": "SYNC_MODS", "sync_csp": True, "sync_weather": False})
                self.assertTrue(started.wait(timeout=2))
                # Handler returned immediately while sync is still running, status is syncing
                self.assertEqual(agent.status, "syncing")
                # Duplicate SYNC_MODS while running is ignored
                handler._dispatch({"action": "SYNC_MODS", "sync_csp": True, "sync_weather": False})
                release.set()
                assert handler._sync_thread is not None
                handler._sync_thread.join(timeout=2)

            self.assertEqual(call_count, 1)
            agent.kill_race.assert_called_once()
            self.assertEqual(agent.status, "idle")
            self.assertFalse(handler._sync_in_progress)

            # Exception inside sync_mods still resets status and in-progress flag
            with patch("apps.sled.launcher.sync_mods", side_effect=RuntimeError("boom")):
                handler._dispatch({"action": "SYNC_MODS", "sync_cars": True, "sync_weather": False})
                assert handler._sync_thread is not None
                handler._sync_thread.join(timeout=2)

            self.assertEqual(agent.status, "idle")
            self.assertFalse(handler._sync_in_progress)

    def test_sync_router_skips_already_syncing_rigs(self) -> None:
        import asyncio
        import sys
        from unittest.mock import patch

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        with patch.dict(sys.modules, stubs):
            from apps.orchestrator.routers.settings import create_router

            fake_state = MagicMock()
            fake_state.settings.content_folder = r"\\ADMIN-PC\ac"
            fake_state.settings.sync_source_path = r"\\ADMIN-PC\ac"
            fake_state.settings.sync_target_path = r"C:\AC"
            fake_state.get_rigs.return_value = [
                {"rig_id": "SR1", "ip": "192.168.1.101", "status": "syncing"},
                {"rig_id": "SR2", "ip": "192.168.1.102", "status": "idle"},
                {"rig_id": "SR3", "ip": "192.168.1.103", "status": "syncing"},
            ]

            router = create_router(fake_state)
            sync_fn = router.routes["/sync"]
            bg = stubs["fastapi"].BackgroundTasks()  # type: ignore[attr-defined]
            res = asyncio.run(
                sync_fn(
                    bg,
                    {
                        "sync_cars": True,
                        "sync_tracks": True,
                        "rig_ids": ["SR1", "SR2"],
                    },
                )
            )
            self.assertEqual(res["status"], "success")
            self.assertEqual(res["synced_rigs"], ["SR2"])
            self.assertEqual(res["skipped_syncing"], ["SR1"])
            self.assertEqual(len(bg.tasks), 1)
            self.assertEqual(bg.tasks[0][1][2]["rig_id"], "SR2")


class TestSessionAttributionNoHesiAndRidgeSync(unittest.TestCase):
    @staticmethod
    def _drain_bg(bg: object) -> None:
        if hasattr(bg, "run_all"):
            bg.run_all()  # type: ignore[attr-defined]
        else:
            for task in getattr(bg, "tasks", []):
                if isinstance(task, tuple):
                    task[0](*task[1], **task[2])
                else:
                    task.func(*task.args, **task.kwargs)

    @staticmethod
    def _fake_request(host: str = "127.0.0.1") -> object:
        req = MagicMock()
        req.headers = {}
        req.client = MagicMock()
        req.client.host = host
        return req

    def test_moving_racing_rig_preserves_session_track_and_stopping_old_group_kills_it(self) -> None:
        import asyncio
        import sys
        from unittest.mock import patch

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        with patch.dict(sys.modules, stubs):
            from fastapi import BackgroundTasks

            from apps.orchestrator.routers.commands import create_router as create_commands_router
            from apps.orchestrator.routers.rigs import create_router as create_rigs_router
            from apps.orchestrator.state import AppState
            from shared.models import Command, RigStatusUpdate

            with tempfile.TemporaryDirectory() as tmpdir:
                state = AppState(data_dir=tmpdir)
                grp_a = state.create_group("Caleb & Joshua", mode="racing")
                state.update_group(grp_a.id, track="ks_nurburgring", track_layout="gp")
                grp_b = state.create_group("CJ Hesi", mode="nohesi")
                state.update_group(grp_b.id, track="shuto_revival_project_beta", track_layout="daishi_pa")

                state.upsert_rig(
                    "SR1",
                    {
                        "ip": "10.0.0.101",
                        "status": "racing",
                        "driver_name": "Bob",
                        "selected_car": "ks_porsche_918_spyder",
                        "race_armed": True,
                        "last_lap_count": 0,
                    },
                )
                state.upsert_rig(
                    "SR3",
                    {
                        "ip": "10.0.0.103",
                        "status": "racing",
                        "driver_name": "John",
                        "selected_car": "ks_lamborghini_sesto_elemento",
                        "race_armed": True,
                        "last_lap_count": 0,
                    },
                )
                state.add_rig_to_group(grp_a.id, "SR1")
                state.add_rig_to_group(grp_a.id, "SR3")
                sid_a = state.start_race_session(
                    track="ks_nurburgring",
                    track_layout="gp",
                    mode="racing",
                    group_name="Caleb & Joshua",
                    group_id=grp_a.id,
                    rig_ids=["SR1", "SR3"],
                )

                # Move both rigs into the No Hesi group while Group A's session is still active
                state.add_rig_to_group(grp_b.id, "SR1")
                state.add_rig_to_group(grp_b.id, "SR3")

                rigs_router = create_rigs_router(state)
                update_rig_status = rigs_router.routes["/rigs/{rig_id}/status"]
                bg1 = BackgroundTasks()
                asyncio.run(
                    update_rig_status(
                        "SR3",
                        RigStatusUpdate(
                            status="racing",
                            telemetry={"completed_laps": 1, "last_lap_time": 411508, "last_lap_valid": True},
                        ),
                        self._fake_request("10.0.0.103"),
                        bg1,
                    )
                )
                self._drain_bg(bg1)

                laps_a = state.leaderboard_db.get_by_session(sid_a)
                self.assertEqual(len(laps_a), 1)
                self.assertEqual(laps_a[0].track, "ks_nurburgring")
                self.assertEqual(laps_a[0].track_layout, "gp")
                self.assertEqual(laps_a[0].group_name, "Caleb & Joshua")

                # Launch SR1 into a brand-new active session on Group B; SR3 remains on Group A's session
                sid_b = state.start_race_session(
                    track="shuto_revival_project_beta",
                    track_layout="daishi_pa",
                    mode="nohesi",
                    group_name="CJ Hesi",
                    group_id=grp_b.id,
                    rig_ids=["SR1"],
                )
                self.assertEqual(state.get_active_session_rigs(grp_a.id), ["SR3"])

                # Stopping Group A must KILL SR3 and finish sid_a WITHOUT killing SR1 or ending sid_b
                cmds_router = create_commands_router(state)
                send_group_cmd = cmds_router.routes["/command/group/{group_id}"]
                bg_stop = BackgroundTasks()
                dispatched: list[tuple[str, int, dict[str, object]]] = []
                with patch(
                    "apps.orchestrator.routers.commands.dispatch_command",
                    side_effect=lambda ip, port, payload: dispatched.append((ip, port, payload)),
                ):
                    asyncio.run(
                        send_group_cmd(
                            grp_a.id,
                            Command(rig_id="GROUP", action="KILL_RACE"),
                            bg_stop,
                        )
                    )
                    self._drain_bg(bg_stop)

                self.assertEqual([d[0] for d in dispatched], ["10.0.0.103"])
                self.assertEqual(dispatched[0][2]["action"], "KILL_RACE")
                self.assertEqual(state.get_session(sid_a)["status"], "finished")  # type: ignore[index]
                self.assertEqual(state.get_session(sid_b)["status"], "racing")  # type: ignore[index]
                self.assertEqual(state.get_rig("SR1")["current_session_id"], sid_b)  # type: ignore[index]

                # Stray post-stop lap on SR3 is ignored (not tagged onto finished sid_a or shuto)
                bg_late = BackgroundTasks()
                asyncio.run(
                    update_rig_status(
                        "SR3",
                        RigStatusUpdate(
                            status="racing",
                            telemetry={"completed_laps": 2, "last_lap_time": 412000, "last_lap_valid": True},
                        ),
                        self._fake_request("10.0.0.103"),
                        bg_late,
                    )
                )
                self._drain_bg(bg_late)
                self.assertEqual(len(state.leaderboard_db.get_raw_laps()), 1)

    def test_nohesi_sessions_skip_lap_leaderboard_and_ridge_lap_sync(self) -> None:
        import asyncio
        import sys
        from unittest.mock import patch

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        with patch.dict(sys.modules, stubs):
            from fastapi import BackgroundTasks

            from apps.orchestrator.routers.rigs import create_router as create_rigs_router
            from apps.orchestrator.state import AppState
            from shared.models import RigStatusUpdate

            with tempfile.TemporaryDirectory() as tmpdir:
                state = AppState(data_dir=tmpdir)
                s = state.settings
                s.ridge_auto_sync = True
                s.ridge_api_key = "test-api-key"
                state.settings = s

                ridge_mock = MagicMock()
                state.ridge_service = ridge_mock  # type: ignore[attr-defined]

                grp = state.create_group("CJ Hesi", mode="nohesi")
                state.update_group(grp.id, track="shuto_revival_project_beta", track_layout="daishi_pa")
                state.upsert_rig(
                    "SR3",
                    {
                        "ip": "10.0.0.103",
                        "status": "racing",
                        "driver_name": "John",
                        "selected_car": "ks_lamborghini_sesto_elemento",
                        "race_armed": True,
                        "last_lap_count": 0,
                    },
                )
                state.add_rig_to_group(grp.id, "SR3")
                sid = state.start_race_session(
                    track="shuto_revival_project_beta",
                    track_layout="daishi_pa",
                    mode="nohesi",
                    group_name="CJ Hesi",
                    group_id=grp.id,
                    rig_ids=["SR3"],
                )

                rigs_router = create_rigs_router(state)
                update_rig_status = rigs_router.routes["/rigs/{rig_id}/status"]
                bg = BackgroundTasks()
                asyncio.run(
                    update_rig_status(
                        "SR3",
                        RigStatusUpdate(
                            status="racing",
                            telemetry={"completed_laps": 1, "last_lap_time": 411508, "last_lap_valid": True},
                        ),
                        self._fake_request(),
                        bg,
                    )
                )
                self._drain_bg(bg)

                bridge = ACServerUDPBridge(
                    group_id=grp.id,
                    group_name="CJ Hesi",
                    track="shuto_revival_project_beta",
                    track_layout="daishi_pa",
                    weather="15",
                    server_plugin_port=11000,
                    listen_port=11001,
                    state=state,
                    async_notifications=False,
                    overtake_enabled=True,
                    session_id=sid,
                    mode="nohesi",
                )
                conn_pkt = (
                    bytes([ACSP_NEW_CONNECTION])
                    + encode_utf32_string("John")
                    + encode_utf32_string("76561198000000003")
                    + bytes([0])
                    + _encode_ascii("ks_lamborghini_sesto_elemento")
                    + _encode_ascii("red")
                )
                bridge.handle_packet(conn_pkt)
                bridge.handle_packet(bytes([ACSP_LAP_COMPLETED, 0]) + struct.pack("<IBB", 411508, 0, 0))

                self.assertEqual(len(state.leaderboard_db.get_raw_laps()), 0)
                ridge_mock.sync_session_laps.assert_not_called()

    def test_ridge_sync_quarantines_invalid_lap_and_syncs_remaining_valid_laps(self) -> None:
        import sys
        from unittest.mock import patch

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        with patch.dict(sys.modules, stubs):
            from apps.orchestrator.services.ridge_api import RidgeApiService
            from apps.orchestrator.state import AppState
            from shared.models import LeaderboardEntry

            with tempfile.TemporaryDirectory() as tmpdir:
                state = AppState(data_dir=tmpdir)
                s = state.settings
                s.ridge_api_key = "test-api-key"
                state.settings = s

                sid = "sess_quarantine_1"
                state.leaderboard_db.upsert_ridge_session(
                    session_id=sid,
                    track="spa",
                    track_layout="gp",
                    status="registered",
                )
                state.leaderboard_db.upsert_ridge_checkin(sid, "SR1", "chk_" + "a" * 32, status="claimed")

                # 1) Bogus short lap (< 5000ms) skipped before calling API
                state.leaderboard_db.insert(
                    LeaderboardEntry(
                        rig_id="SR1",
                        driver_name="Alice",
                        car="ks_ferrari_488_gt3",
                        track="spa",
                        track_layout="gp",
                        lap=1,
                        lap_time_ms=1200,
                        session_id=sid,
                        is_valid=True,
                    )
                )
                # 2) Bad lap rejected by VPS with invalid_lap index=0
                state.leaderboard_db.insert(
                    LeaderboardEntry(
                        rig_id="SR1",
                        driver_name="Alice",
                        car="None",
                        track="spa",
                        track_layout="gp",
                        lap=2,
                        lap_time_ms=95000,
                        session_id=sid,
                        is_valid=False,
                    )
                )
                # 3) Good valid lap queued behind it
                state.leaderboard_db.insert(
                    LeaderboardEntry(
                        rig_id="SR1",
                        driver_name="Alice",
                        car="ks_ferrari_488_gt3",
                        track="spa",
                        track_layout="gp",
                        lap=3,
                        lap_time_ms=135000,
                        session_id=sid,
                        is_valid=True,
                    )
                )

                svc = RidgeApiService(state)
                sent_batches: list[list[dict[str, object]]] = []

                def fake_request(method, route, query_params=None, json_body=None, require_auth=True, **kwargs):
                    if route == "api/session-checkins":
                        return 200, {"checkins": []}
                    if route == "api/sync-session":
                        laps = list((json_body or {}).get("laps", []))
                        sent_batches.append(laps)
                        if len(sent_batches) == 1:
                            return 400, {"success": False, "error": "invalid_lap", "index": 0}
                        return 200, {
                            "success": True,
                            "inserted_laps": len(laps),
                            "duplicate_laps": 0,
                            "session_status": "receiving",
                        }
                    return 404, {"error": "not_found"}

                with patch.object(svc, "_request", side_effect=fake_request):
                    res = svc.sync_session_laps(sid, finalize=False)

                self.assertEqual(res["status"], "success")
                self.assertEqual(res["inserted_laps"], 1)
                self.assertEqual(res["quarantined_invalid_laps"], 1)
                self.assertEqual(len(res["quarantined_details"]), 1)
                self.assertIn("car=unknown", res["quarantined_details"][0])
                self.assertEqual(len(sent_batches), 2)
                self.assertEqual(len(sent_batches[0]), 2)
                self.assertEqual(sent_batches[0][0]["car"], "unknown")
                self.assertEqual(len(sent_batches[1]), 1)
                self.assertEqual(sent_batches[1][0]["lap_time_ms"], 135000)
                self.assertEqual(state.leaderboard_db.get_unsynced_laps(sid), [])

                # Single rejected lap is quarantined so a follow-up sync sends 0 batches
                state.leaderboard_db.insert(
                    LeaderboardEntry(
                        rig_id="SR1",
                        driver_name="Alice",
                        car="ks_ferrari_488_gt3",
                        track="spa",
                        track_layout="gp",
                        lap=4,
                        lap_time_ms=99999,
                        session_id=sid,
                        is_valid=False,
                    )
                )
                sent_batches_2: list[list[dict[str, object]]] = []

                def fake_always_invalid(method, route, query_params=None, json_body=None, require_auth=True, **kwargs):
                    if route == "api/session-checkins":
                        return 200, {"checkins": []}
                    if route == "api/sync-session":
                        sent_batches_2.append(list((json_body or {}).get("laps", [])))
                        return 400, {"success": False, "error": "invalid_lap", "index": 0}
                    return 404, {"error": "not_found"}

                with patch.object(svc, "_request", side_effect=fake_always_invalid):
                    res2 = svc.sync_session_laps(sid, finalize=False)
                    self.assertEqual(res2["status"], "partial")
                    self.assertEqual(res2["quarantined_invalid_laps"], 1)
                    self.assertEqual(len(sent_batches_2), 1)
                    res3 = svc.sync_session_laps(sid, finalize=False)
                    self.assertEqual(res3["batches_sent"], 0)
                    self.assertEqual(len(sent_batches_2), 1)

    def test_rigs_lap_entry_never_stores_literal_none_car(self) -> None:
        import asyncio
        import sys
        from unittest.mock import patch

        stubs = TestDiscordDeduplication._ensure_framework_modules()
        with patch.dict(sys.modules, stubs):
            from fastapi import BackgroundTasks

            from apps.orchestrator.routers.rigs import create_router as create_rigs_router
            from apps.orchestrator.services.ridge_api import RidgeApiService
            from apps.orchestrator.state import AppState
            from shared.models import RigStatusUpdate

            with tempfile.TemporaryDirectory() as tmpdir:
                state = AppState(data_dir=tmpdir)
                s = state.settings
                s.ridge_api_key = "test-api-key"
                state.settings = s

                grp = state.create_group("GT Track", mode="racing")
                state.update_group(grp.id, track="monza")
                state.upsert_rig(
                    "SR2",
                    {
                        "ip": "10.0.0.102",
                        "status": "racing",
                        "driver_name": "Alex",
                        "selected_car": None,
                        "race_armed": True,
                        "last_lap_count": 0,
                    },
                )
                state.add_rig_to_group(grp.id, "SR2")
                sid = state.start_race_session(
                    track="monza",
                    mode="racing",
                    group_name="GT Track",
                    group_id=grp.id,
                    rig_ids=["SR2"],
                )
                state.leaderboard_db.upsert_ridge_session(session_id=sid, track="monza", status="registered")
                state.leaderboard_db.upsert_ridge_checkin(sid, "SR2", "chk_" + "b" * 32, status="claimed")

                rigs_router = create_rigs_router(state)
                update_rig_status = rigs_router.routes["/rigs/{rig_id}/status"]
                bg = BackgroundTasks()
                asyncio.run(
                    update_rig_status(
                        "SR2",
                        RigStatusUpdate(
                            status="racing",
                            telemetry={"completed_laps": 1, "last_lap_time": 112345, "last_lap_valid": True},
                        ),
                        self._fake_request(),
                        bg,
                    )
                )
                self._drain_bg(bg)

                laps = state.leaderboard_db.get_by_session(sid)
                self.assertEqual(len(laps), 1)
                self.assertEqual(laps[0].car, "")

                svc = RidgeApiService(state)
                captured_cars: list[str] = []

                def fake_req(method, route, query_params=None, json_body=None, require_auth=True, **kwargs):
                    if route == "api/session-checkins":
                        return 200, {"checkins": []}
                    if route == "api/sync-session":
                        for lap in (json_body or {}).get("laps", []):
                            captured_cars.append(str(lap.get("car")))
                        return 200, {
                            "success": True,
                            "inserted_laps": 1,
                            "duplicate_laps": 0,
                            "session_status": "receiving",
                        }
                    return 404, {"error": "not_found"}

                with patch.object(svc, "_request", side_effect=fake_req):
                    sync_res = svc.sync_session_laps(sid, finalize=False)
                self.assertEqual(sync_res["status"], "success")
                self.assertEqual(captured_cars, ["unknown"])


if __name__ == "__main__":
    unittest.main()
