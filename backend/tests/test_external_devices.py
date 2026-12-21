import asyncio
import json
import time
from ipaddress import IPv4Interface
from unittest.mock import Mock

import numpy as np
import pytest
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.testclient import TestClient
from pi_jukebox.config import Settings
from pi_jukebox.external.analysis import RESOLUTIONS, DisplayAnalysis
from pi_jukebox.external.network import Lan, Network, detect_lan
from pi_jukebox.external.protocol import Command, DeviceHub
from pi_jukebox.main import create_app
from pi_jukebox.visualiser.service import VisualiserService


def test_stereo_fft_and_decibels():
    settings = Settings(_env_file=None)
    analyser = DisplayAnalysis(settings)
    for i in range(16):
        offset = np.arange(1024) + i * 1024
        tone = np.sin(2 * np.pi * 1500 * offset / 48000)
        result = analyser.analyse(np.column_stack((0.5 * tone, -0.25 * tone)), i * 21)
    assert result["left"]["rms"] == pytest.approx(0.5 / np.sqrt(2), abs=1e-5)
    assert result["left"]["peak_dbfs"] == pytest.approx(-6.02, abs=0.01)
    assert result["right"]["peak"] == 0.25
    assert result["right"]["rms_dbfs"] == pytest.approx(-15.05, abs=0.01)
    for count in RESOLUTIONS:
        values = result["spectrum"][count]
        edges = np.geomspace(45, 16000, count + 1)
        assert len(values) == count and 0 <= min(values) <= max(values) <= 1
        assert np.argmax(values) == np.searchsorted(edges, 1500) - 1
    assert result["bpm"] is None
    silent = analyser.analyse(np.zeros(1024), 5000)
    assert silent["left"] is silent["right"] is None
    assert silent["mix"]["rms_dbfs"] == -120
    assert not any(silent["spectrum"][64])


def test_onset_silence_and_tempo_change():
    analyser = DisplayAnalysis(Settings(_env_file=None))
    for i in range(600):
        period = 24 if i < 240 else 31
        samples = np.full((1024, 2), 0.5 if (i if i < 240 else i - 240) % period == 0 else 0)
        result = analyser.analyse(samples, i * 21)
        if i in (216, 550):
            assert result["bpm"] == pytest.approx(60 * 48000 / 1024 / period, abs=0.2)
            assert result["confidence"] > 0.9
            assert result["onset_ms"] == i * 21
    for i in range(600, 710):
        result = analyser.analyse(np.zeros((1024, 2)), i * 21)
    assert result["bpm"] is result["onset_ms"] is None
    assert result["confidence"] == 0


def test_discovery_rejects_public_addresses_and_other_subnets(monkeypatch):
    links = [{"ifindex": 1, "ifname": "eth0", "addr_info": [{"local": "8.8.8.8", "prefixlen": 24}]}]
    monkeypatch.setattr("subprocess.run", lambda *a, **kw: Mock(stdout=json.dumps(links)))
    assert detect_lan() is None
    links.append(
        {"ifindex": 2, "ifname": "wlan0", "addr_info": [{"local": "192.168.4.5", "prefixlen": 24}]}
    )
    lan = detect_lan()
    assert lan.index == 2 and lan.allows("192.168.4.23")
    assert not lan.allows("192.168.3.23")
    assert not lan.allows("8.8.8.8")


@pytest.mark.parametrize(
    "name,value",
    [
        ("seek", -1),
        ("volume", 1.5),
        ("volume", True),
        ("volume", "1"),
        ("volume", float("nan")),
        ("source", "radio"),
        ("next", 1),
        ("erase", None),
    ],
)
def test_reject_invalid_commands(name, value):
    with pytest.raises(ValueError):
        Command(type="command", id="a", name=name, value=value)


def test_management_is_local_and_lan_has_no_admin_api(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, data_directory=tmp_path, update_check_enabled=False)

    async def offline(self):
        await asyncio.Event().wait()

    monkeypatch.setattr(Network, "run", offline)
    app = create_app(settings)
    url = "http://127.0.0.1:5173"
    headers = {"Origin": url, "X-Jukebox": "touchscreen"}
    with TestClient(app, base_url=url, client=("127.0.0.1", 1234)) as kiosk:
        assert kiosk.post("/api/devices/status").status_code == 403
        assert (
            kiosk.post(
                "/api/devices/status", headers={**headers, "Origin": "http://other"}
            ).status_code
            == 403
        )
        assert not kiosk.post("/api/devices/status", headers=headers).json()["enabled"]
        secret = kiosk.post("/api/devices/enable", headers=headers).json()["token"]
        assert (
            secret and secret == kiosk.post("/api/devices/enable", headers=headers).json()["token"]
        )
    with TestClient(app, base_url=url, client=("127.0.0.1", 1234)) as kiosk:
        assert kiosk.post("/api/devices/status", headers=headers).json()["token"] == secret
        devices = app.state.devices
        devices.network.lan = Lan(1, IPv4Interface("192.168.1.3/24"))
        with TestClient(devices.network.app, client=("192.168.1.4", 4567)) as lan:
            assert "Device simulator" in lan.get("/").text
            assert lan.get("/api/queue").status_code == 404
            assert lan.post("/api/devices/status", headers=headers).status_code == 404
            assert lan.get("/v1/artwork/4").status_code == 401
            with (
                pytest.raises(WebSocketDisconnect),
                lan.websocket_connect("/v1/ws", headers={"origin": "http://other"}),
            ):
                pytest.fail("cross-origin session accepted")
            with lan.websocket_connect("/v1/ws") as socket:
                socket.send_json({"type": "auth", "v": 1, "token": secret})
                assert socket.receive_json()["type"] == "hello"
                assert socket.receive_json()["type"] == "subscribed"
                assert socket.receive_json()["data"]["online"] is False
                socket.send_json({"type": "command", "name": "next", "id": "a"})
                assert socket.receive_json()["code"] == "player_offline"
        assert kiosk.post("/api/devices/rotate", headers=headers).json()["token"] != secret
        assert kiosk.post("/api/devices/disable", headers=headers).json()["token"] is None
        assert not devices.path.exists()


def harness(analysis=False):
    app = FastAPI()
    service = VisualiserService(Settings(_env_file=None))
    hub = DeviceHub(service, analysis)
    hub.token = "test-key"

    @app.websocket("/player")
    async def player(ws: WebSocket):
        await hub.kiosk(ws)

    @app.websocket("/device")
    async def connect(ws: WebSocket):
        await hub.connect(ws)

    return TestClient(app), hub


def login(ws):
    ws.send_json({"type": "auth", "v": 1, "token": "test-key"})
    assert ws.receive_json()["type"] == "hello"
    assert ws.receive_json()["type"] == "subscribed"
    return ws.receive_json()["data"]


def test_unauthorized_invalid_disabled_and_limits():
    client, hub = harness()
    with client, client.websocket_connect("/device") as ws:
        ws.send_json({"type": "auth", "v": 1, "token": "invalid"})
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4401
    with client, client.websocket_connect("/device") as ws:
        login(ws)
        ws.send_text("{bad")
        assert ws.receive_json()["code"] == "invalid_request"
        ws.send_json({"type": "subscribe", "topics": ["beat"], "hz": 31})
        assert ws.receive_json()["code"] == "invalid_request"
        ws.send_json({"type": "subscribe", "topics": ["beat"]})
        assert ws.receive_json()["type"] == "subscribed"
        assert ws.receive_json()["data"] == {"online": False}
        assert ws.receive_json()["status"] == "disabled"
        assert not hub.visualiser.running
        for _ in range(18):
            ws.send_json({"type": "ping"})
            response = ws.receive_json()
            if response["type"] == "error":
                break
        assert response["code"] == "rate_limit"


def test_two_devices_commands_reconnect_and_player_loss():
    client, hub = harness()
    state = {
        "type": "state",
        "playback": {"controls": ["volume"], "volume": 0.2},
        "bluetooth": None,
        "queue": None,
        "speaker": None,
    }
    with client, client.websocket_connect("/device") as first:
        assert not login(first)["online"]
        with client.websocket_connect("/player") as player:
            assert player.receive_json()["active"]
            player.send_json(state)
            assert first.receive_json()["data"]["playback"]["volume"] == 0.2
            with client.websocket_connect("/device") as second:
                assert login(second)["playback"]["volume"] == 0.2
                assert hub.clients == 2 and not hub.visualiser.running
                second.send_json({"type": "subscribe", "topics": ["bluetooth"]})
                assert second.receive_json()["type"] == "subscribed"
                assert "playback" not in second.receive_json()["data"]
                first.send_json({"type": "command", "name": "pause", "id": "no"})
                assert first.receive_json()["code"] == "unsupported"
                first.send_json({"type": "command", "name": "volume", "value": 0.3, "id": "yes"})
                command = player.receive_json()
                assert command["id"] != "yes" and command["value"] == 0.3
                player.send_json({"type": "result", "id": command["id"], "error": None})
                assert first.receive_json()["id"] == "yes"
                state["playback"]["volume"] = 0.3
                state["bluetooth"] = {"name": "Turntable"}
                player.send_json(state)
                assert first.receive_json()["data"]["playback"]["volume"] == 0.3
                assert second.receive_json()["data"] == {"bluetooth": {"name": "Turntable"}}
            with client.websocket_connect("/device") as again:
                assert login(again)["playback"]["volume"] == 0.3
        assert not first.receive_json()["data"]["online"]


def test_monitor_shared_and_released():
    class Capture:
        sink_name = "test"

        def open(self):
            pass

        def close(self):
            pass

        def read(self, n):
            time.sleep(0.01)
            return np.ones((n, 2), dtype=np.float32) * 0.2

    client, hub = harness(True)
    hub.visualiser = VisualiserService(Settings(_env_file=None), Capture)
    with client, client.websocket_connect("/device") as ws:
        login(ws)
        ws.send_json({"type": "subscribe", "topics": ["spectrum", "levels"], "bands": 32})
        ws.receive_json()
        ws.receive_json()
        frame = ws.receive_json()
        if frame["status"] != "ready":
            frame = ws.receive_json()
        assert len(frame["spectrum"]) == 32 and frame["levels"]["left"]["peak"] == 0.2
        assert "beat" not in frame and "samples" not in frame
        assert hub.visualiser.subscriber_count == 1
        ws.send_json({"type": "subscribe", "topics": []})
        while ws.receive_json()["type"] != "subscribed":
            pass
        assert not hub.visualiser.running
