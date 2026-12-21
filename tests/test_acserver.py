"""Unit tests for ACServerManager."""

import tempfile
from pathlib import Path
from unittest.mock import MagicMock

from apps.orchestrator.services.acserver import ACServerManager


def test_write_server_cfg_generation():
    state_mock = MagicMock()
    state_mock.settings.content_folder = "/mock/content"

    with tempfile.TemporaryDirectory() as tmpdir:
        manager = ACServerManager(state=state_mock, ac_server_path="")
        cfg = manager._write_server_cfg(
            config_dir=tmpdir,
            name="TestServer",
            track="monza",
            cars=["ks_ferrari_488_gt3"],
            udp_port=9600,
            tcp_port=9600,
            http_port=8080,
            race_laps=10,
            practice_time=15,
            qualy_time=10,
            max_clients=10,
            weather="3_clear",
            sun_angle=48,
            enable_csp=True,
            write_to_disk=True,
        )

        assert cfg is not None
        # Check generated INI config contents
        assert "[SERVER]" in cfg
        assert "monza" in cfg
        assert "CARS=ks_ferrari_488_gt3" in cfg
        assert "UDP_PORT=9600" in cfg
        assert "TCP_PORT=9600" in cfg
        assert "HTTP_PORT=8080" in cfg
        assert "MAX_CLIENTS=10" in cfg
        assert "REAL_CONDITIONS_PARAMS=" in cfg

        # Verify it wrote file to disk
        cfg_file = Path(tmpdir) / "cfg" / "server_cfg.ini"
        assert cfg_file.exists()
        assert "[SERVER]" in cfg_file.read_text()


def test_write_extra_cfg_yml_traffic_and_weatherfx():
    state_mock = MagicMock()
    state_mock.settings.content_folder = "/mock/content"

    with tempfile.TemporaryDirectory() as tmpdir:
        manager = ACServerManager(state=state_mock, ac_server_path="")
        yml = manager._write_extra_cfg_yml(
            tmpdir,
            ai_mode="traffic",
            ai_count=12,
            ai_difficulty=80,
            traffic_density=10,
            traffic_max_speed_kph=110,
            traffic_aggression=0.6,
            traffic_two_way=True,
            weather_fx_enabled=True,
            rain_grip_reduction=0.2,
            dynamic_weather=True,
            write_to_disk=True,
        )

        assert "EnableAi: true" in yml
        assert "MaxAiTargetCount: 12" in yml
        assert "AiPerPlayerTargetCount: 10" in yml
        assert "MaxSpeedKph: 110" in yml
        assert "TwoWayTraffic: true" in yml
        assert "EnableWeatherFx: true" in yml
        assert "MinimumCSPVersion: 1937" in yml
        assert "RandomWeatherPlugin" in yml
        for forbidden in ("RainTrackGripReductionPercent", "Aggression", "Consistency", "MinRacingSkill", "MaxRacingSkill"):
            assert forbidden not in yml
        assert (Path(tmpdir) / "cfg" / "extra_cfg.yml").exists()
        assert (Path(tmpdir) / "cfg" / "plugin_random_weather_cfg.yml").exists()


def test_write_entry_list_assettoserver_roles():
    state_mock = MagicMock()
    state_mock.get_rig.return_value = {"selected_car": "ks_ferrari_488_gt3", "driver_name": "Driver 1"}

    with tempfile.TemporaryDirectory() as tmpdir:
        manager = ACServerManager(state=state_mock, ac_server_path="")
        ai_ids = manager._write_entry_list(
            tmpdir,
            rig_ids=["rig-1"],
            cars=["ks_ferrari_488_gt3"],
            ai_count=2,
            ai_difficulty=80,
            total_slots=4,
            is_assettoserver=True,
            ai_mode="traffic",
            traffic_cars=["abarth500"],
        )

        assert ai_ids == [1, 2]
        entry_text = (Path(tmpdir) / "cfg" / "entry_list.ini").read_text()
        assert "[CAR_0]" in entry_text
        assert "AI=none" in entry_text
        assert "MODEL=abarth500" in entry_text
        assert "AI=fixed" in entry_text


def test_write_server_cfg_udp_plugin_and_traffic_practice():
    state_mock = MagicMock()

    with tempfile.TemporaryDirectory() as tmpdir:
        manager = ACServerManager(state=state_mock, ac_server_path="")
        cfg = manager._write_server_cfg(
            config_dir=tmpdir,
            name="TrafficGroup",
            track="shuto_revival_project_beta",
            cars=["ks_mazda_mx5_cup"],
            udp_port=9600,
            tcp_port=9600,
            http_port=8080,
            race_laps=0,
            practice_time=0,
            qualy_time=0,
            max_clients=12,
            weather="7",
            udp_plugin_local_port=11000,
            udp_plugin_address="127.0.0.1:11001",
            ai_mode="traffic",
            practice_enabled=False,
            write_to_disk=False,
        )

        assert cfg is not None
        assert "UDP_PLUGIN_LOCAL_PORT=11000" in cfg
        assert "UDP_PLUGIN_ADDRESS=127.0.0.1:11001" in cfg
        assert "[PRACTICE]" in cfg
        assert "__CM_WFX_TYPE=7" in cfg
