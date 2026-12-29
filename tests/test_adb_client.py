"""Tests for Android ADBConnector and ADBClient."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from ios_klickr.device.adb_client import ADBClient, ADBConnector, ADBError


def _fake_png(width: int = 1080, height: int = 2400) -> bytes:
    img = np.zeros((height, width, 3), dtype=np.uint8)
    img[10:20, 10:20] = (0, 200, 100)
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def test_adb_connector_lists_usb_and_enables_wifi(monkeypatch, tmp_path) -> None:
    calls: list[list[str]] = []

    def _fake_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[1:3] == ["devices", "-l"]:
            out = (
                "List of devices attached\n"
                "R5CT123456A            device usb:1-2 product:b0q model:SM_S9080 device:b0q\n"
                "10.10.52.88:5555       device product:b0q model:SM_S9080\n"
            )
            return type("R", (), {"returncode": 0, "stdout": out, "stderr": ""})()
        if "wlan0" in cmd:
            return type("R", (), {"returncode": 0, "stdout": "    inet 10.10.52.88/24 brd 10.10.52.255", "stderr": ""})()
        if "tcpip" in cmd:
            return type("R", (), {"returncode": 0, "stdout": "restarting in TCP mode port: 5555", "stderr": ""})()
        if "connect" in cmd:
            if "10.10.52.99:5555" in cmd:
                return type("R", (), {"returncode": 0, "stdout": "cannot connect to 10.10.52.99:5555: Connection refused", "stderr": ""})()
            return type("R", (), {"returncode": 0, "stdout": "connected to 10.10.52.88:5555", "stderr": ""})()
        return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr("ios_klickr.device.adb_client.subprocess.run", _fake_run)
    conn = ADBConnector(adb_path="/usr/bin/adb", known_devices_path=tmp_path / "android.json")
    monkeypatch.setattr(conn, "is_available", lambda: True)

    devs = conn.list_devices()
    assert len(devs) == 2
    assert devs[0].serial == "R5CT123456A" and devs[0].is_wifi is False and devs[0].model == "SM S9080"
    assert devs[1].serial == "10.10.52.88:5555" and devs[1].is_wifi is True

    ip = conn.prepare_usb_wifi(devs[0])
    assert ip == "10.10.52.88"
    assert any("wait-for-device" in c for c in calls)
    assert conn.get_remembered_wifi_targets() == [("SM S9080", "10.10.52.88")]

    assert conn.connect_wifi("10.10.52.88") == "10.10.52.88:5555"
    with pytest.raises(ADBError):
        conn.connect_wifi("10.10.52.99")


def test_adb_client_screenshot_actions_and_active_app(monkeypatch) -> None:
    png_bytes = _fake_png(1080, 2400)
    calls: list[list[str]] = []
    state = {"focus_fail": False}

    def _fake_run(cmd, **kwargs):
        calls.append(cmd)
        if "wm" in cmd and "size" in cmd:
            return type("R", (), {"returncode": 0, "stdout": "Physical size: 1080x2400\n", "stderr": ""})()
        if "screencap" in cmd:
            return type("R", (), {"returncode": 0, "stdout": png_bytes, "stderr": b""})()
        if "dumpsys" in cmd:
            if state["focus_fail"]:
                return type("R", (), {"returncode": 1, "stdout": "", "stderr": "err"})()
            out = "  mCurrentFocus=Window{abc u0 com.nianticlabs.monsterhunter/com.unity3d.player.UnityPlayerActivity}\n"
            return type("R", (), {"returncode": 0, "stdout": out, "stderr": ""})()
        return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr("ios_klickr.device.adb_client.subprocess.run", _fake_run)
    # Test monitor_only=True blocks tap/swipe, and default monitor_only=False allows them
    mon = ADBClient("R5CT123456A", adb_path="/usr/bin/adb", enable_stream=False, monitor_only=True)
    mon.connect()
    assert mon.monitor_only is True
    calls_before = len(calls)
    mon.tap(100, 100)
    mon.swipe(10, 10, 20, 20)
    assert len(calls) == calls_before

    client = ADBClient("R5CT123456A", adb_path="/usr/bin/adb", enable_stream=False)
    client.connect()
    assert client.screen_size == (1080, 2400)

    client.tap(300, 500, duration_ms=50)
    assert calls[-1][-4:] == ["input", "tap", "300", "500"]

    client.tap(300, 500, duration_ms=300)
    assert calls[-1][-7:] == ["input", "swipe", "300", "500", "300", "500", "300"]

    client.swipe(100, 200, 400, 600, duration_ms=250)
    assert calls[-1][-7:] == ["input", "swipe", "100", "200", "400", "600", "250"]

    assert client.active_app_bundle_id() == "com.nianticlabs.monsterhunter"
    state["focus_fail"] = True
    assert client.active_app_bundle_id(max_age_s=0.0) is None

    # Verify scrcpy binary touch packet uses POINTER_ID_GENERIC_FINGER (0xFFFFFFFFFFFFFFFE)
    import struct

    sent_packets: list[bytes] = []

    class _FakeSock:
        def sendall(self, data: bytes) -> None:
            sent_packets.append(data)

    client._ctrl_sock = _FakeSock()  # type: ignore[assignment]
    client.tap(300, 500, duration_ms=20)
    assert len(sent_packets) == 2
    t, act, pid, x, y, w, h, press, act_btn, btns = struct.unpack(">BBQiiHHHII", sent_packets[0])
    assert (t, act, pid, x, y, w, h, press, act_btn, btns) == (
        2,
        0,
        0xFFFFFFFFFFFFFFFE,
        300,
        500,
        1080,
        2400,
        0xFFFF,
        0,
        0,
    )
    _, act_up, _, _, _, _, _, press_up, _, _ = struct.unpack(">BBQiiHHHII", sent_packets[1])
    assert (act_up, press_up) == (1, 0)

