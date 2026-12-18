"""Tests for WDAClient coordinate scaling, screenshot decoding, and actions."""

from __future__ import annotations

import base64
import cv2
import numpy as np
import pytest

from ios_klickr.device.wda_client import WDAClient, WDAError


class _FakeResponse:
    def __init__(self, status_code: int, payload: dict) -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = str(payload)

    def json(self) -> dict:
        return self._payload


class _FakeHTTPSession:
    def __init__(self, width_px: int = 1179, height_px: int = 2556, scale: int = 3) -> None:
        self.calls: list[tuple[str, str, dict | None]] = []
        self.width_px = width_px
        self.height_px = height_px
        self.scale = scale

        img = np.zeros((height_px, width_px, 3), dtype=np.uint8)
        ok, buf = cv2.imencode(".png", img)
        assert ok
        self._png_b64 = base64.b64encode(buf.tobytes()).decode("ascii")

    def request(self, method: str, url: str, timeout: float = 5.0, **kwargs) -> _FakeResponse:
        self.calls.append((method, url, kwargs.get("json")))
        if url.endswith("/status"):
            return _FakeResponse(200, {"value": {"ready": True}})
        if url.endswith("/session"):
            return _FakeResponse(200, {"sessionId": "sid-123"})
        if url.endswith("/window/size"):
            return _FakeResponse(
                200,
                {"value": {"width": self.width_px // self.scale, "height": self.height_px // self.scale}},
            )
        if url.endswith("/screenshot"):
            return _FakeResponse(200, {"value": self._png_b64})
        if url.endswith("/actions"):
            return _FakeResponse(200, {"value": None})
        if url.endswith("/wda/activeAppInfo"):
            if getattr(self, "fail_active_app", False):
                return _FakeResponse(500, {"error": "busy"})
            return _FakeResponse(200, {"value": {"bundleId": getattr(self, "bundle_id", "com.nianticlabs.monsterhunter")}})
        return _FakeResponse(404, {"error": "not found"})


def test_wda_client_scales_pixel_coords_to_logical_points() -> None:
    http = _FakeHTTPSession(width_px=1179, height_px=2556, scale=3)
    client = WDAClient(base_url="http://127.0.0.1:8100", session=http)  # type: ignore[arg-type]
    client.connect()

    assert client.scale == pytest.approx(3.0)
    assert client.screen_size == (1179, 2556)

    client.tap(300, 900, duration_ms=120)
    _, url, payload = http.calls[-1]
    assert url.endswith("/session/sid-123/actions")
    pointer_actions = payload["actions"][0]["actions"]
    assert pointer_actions[0]["x"] == 100
    assert pointer_actions[0]["y"] == 300
    assert pointer_actions[2]["duration"] == 120


def test_wda_client_swipe_sends_logical_start_and_end() -> None:
    http = _FakeHTTPSession(width_px=1170, height_px=2532, scale=3)
    client = WDAClient(session=http)  # type: ignore[arg-type]
    client.connect()

    client.swipe(600, 1500, 600, 900, duration_ms=350)
    _, _, payload = http.calls[-1]
    pointer_actions = payload["actions"][0]["actions"]
    assert pointer_actions[0]["x"] == 200
    assert pointer_actions[0]["y"] == 500
    assert pointer_actions[2]["x"] == 200
    assert pointer_actions[2]["y"] == 300
    assert pointer_actions[2]["duration"] == 350


def test_wda_client_raises_on_http_error() -> None:
    class _ErrSession(_FakeHTTPSession):
        def request(self, method: str, url: str, timeout: float = 5.0, **kwargs):
            return _FakeResponse(500, {"error": "boom"})

    client = WDAClient(session=_ErrSession())  # type: ignore[arg-type]
    with pytest.raises(WDAError):
        client.status()


def test_ios_connector_ensure_wda_running_restarts_after_replug(monkeypatch) -> None:
    from ios_klickr.device.ios_connector import ConnectedDevice, IOSConnector

    conn = IOSConnector()
    dev = ConnectedDevice(udid="00008130-TEST", name="iPhone", ios_version="27.2")

    ready_checks = [False, False, True]
    launched_cmds: list[list[str]] = []

    class _FakeProc:
        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            pass

    monkeypatch.setattr(conn, "start_port_forward", lambda udid=None: True)
    monkeypatch.setattr(conn, "is_wda_ready", lambda: ready_checks.pop(0) if ready_checks else True)
    monkeypatch.setattr(conn, "_wait_usb_tunnel", lambda udid, timeout_s=5.0: True)
    monkeypatch.setattr(conn, "find_wda_bundle_id", lambda udid: "com.facebook.WebDriverAgentRunner.xctrunner.TEST")
    monkeypatch.setattr(
        "ios_klickr.device.ios_connector.subprocess.run",
        lambda *args, **kwargs: type("R", (), {"stdout": "[\"/img\"]", "returncode": 0})(),
    )
    monkeypatch.setattr(
        "ios_klickr.device.ios_connector.subprocess.Popen",
        lambda cmd, **kwargs: launched_cmds.append(cmd) or _FakeProc(),
    )

    assert conn.ensure_wda_running(dev, timeout_s=3.0) is True
    assert len(launched_cmds) == 1
    assert "xcuitest" in launched_cmds[0]
    assert "--tunnel" in launched_cmds[0]
    conn.stop_all()


def test_ios_connector_discover_wifi_device(monkeypatch, tmp_path) -> None:
    from ios_klickr.device.ios_connector import IOSConnector

    class _FakeResp:
        def json(self):
            return {
                "00008130-001A64A234C0001C": [
                    {"interface": "mobdev2-00008130-001A64A234C0001C-10.10.52.64"}
                ],
                "STRANGER-UDID-999": [
                    {"interface": "mobdev2-STRANGER-UDID-999-10.10.52.50"}
                ],
            }

    monkeypatch.setattr("ios_klickr.device.ios_connector.requests.get", lambda *a, **kw: _FakeResp())
    conn = IOSConnector(known_devices_path=tmp_path / "known.json", lockdown_dir=tmp_path / "lockdown")
    assert conn.discover_wifi_device() is None
    conn.record_usb_device("00008130-001A64A234C0001C", "My iPhone")
    assert conn.discover_wifi_device() == ("00008130-001A64A234C0001C", "10.10.52.64")


def test_wda_client_set_stream_fps() -> None:
    class _SettingsSession(_FakeHTTPSession):
        def request(self, method: str, url: str, timeout: float = 5.0, **kwargs):
            if url.endswith("/appium/settings"):
                self.calls.append((method, url, kwargs.get("json")))
                return _FakeResponse(200, {"value": {}})
            return super().request(method, url, timeout=timeout, **kwargs)

    http = _SettingsSession()
    client = WDAClient(session=http)  # type: ignore[arg-type]
    client.connect()
    client.set_stream_fps(12)
    _, url, payload = http.calls[-1]
    assert url.endswith("/appium/settings")
    assert payload["settings"]["mjpegServerFramerate"] == 12


def test_build_pmd3_cmd_handles_frozen_and_normal_modes(monkeypatch) -> None:
    import sys
    from ios_klickr.device.ios_connector import build_pmd3_cmd

    monkeypatch.delattr(sys, "frozen", raising=False)
    assert build_pmd3_cmd("remote", "tunneld") == [sys.executable, "-m", "pymobiledevice3", "remote", "tunneld"]

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert build_pmd3_cmd("remote", "tunneld") == [sys.executable, "--pmd3", "remote", "tunneld"]


def test_wda_client_force_refresh_bypasses_stale_cache() -> None:
    import time

    http = _FakeHTTPSession(width_px=600, height_px=800, scale=2)
    client = WDAClient(session=http)  # type: ignore[arg-type]
    client.connect()
    # Pretend MJPEG is connected with an old dummy frame
    with client._frame_lock:
        client._mjpeg_connected = True
        client._latest_frame = np.zeros((800, 600, 3), dtype=np.uint8)
        client._latest_frame[0, 0] = [123, 45, 67]
        client._latest_frame_ts = time.monotonic() - 5.0

    # Regular screenshot uses cached frame
    cached = client.screenshot()
    assert tuple(cached[0, 0]) == (123, 45, 67)

    # force_refresh hits /screenshot and updates cache with fresh frame (zeros)
    fresh = client.force_refresh()
    assert tuple(fresh[0, 0]) == (0, 0, 0)


def test_wda_client_active_app_bundle_id_and_failsafe() -> None:
    http = _FakeHTTPSession()
    client = WDAClient(session=http)  # type: ignore[arg-type]
    assert client.active_app_bundle_id() == "com.nianticlabs.monsterhunter"

    # Fail-safe: returns None when WDA request fails
    http.fail_active_app = True  # type: ignore[attr-defined]
    assert client.active_app_bundle_id(max_age_s=0.0) is None


def test_ios_connector_list_devices_handles_async_api(monkeypatch) -> None:
    import sys
    import types
    from ios_klickr.device.ios_connector import IOSConnector

    class _FakeUsbDev:
        connection_type = "USB"
        serial = "UDID-ASYNC-1"

    class _FakeLockdown:
        all_values = {
            "DeviceName": "Test iPhone",
            "ProductType": "iPhone12,1",
            "ProductVersion": "26.6.1",
        }

    async def _async_list_devices():
        return [_FakeUsbDev()]

    async def _async_create_using_usbmux(serial: str):
        assert serial == "UDID-ASYNC-1"
        return _FakeLockdown()

    fake_usbmux = types.ModuleType("pymobiledevice3.usbmux")
    fake_usbmux.list_devices = _async_list_devices  # type: ignore[attr-defined]
    fake_lockdown = types.ModuleType("pymobiledevice3.lockdown")
    fake_lockdown.create_using_usbmux = _async_create_using_usbmux  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pymobiledevice3.usbmux", fake_usbmux)
    monkeypatch.setitem(sys.modules, "pymobiledevice3.lockdown", fake_lockdown)

    devs = IOSConnector().list_devices()
    assert len(devs) == 1
    assert devs[0].udid == "UDID-ASYNC-1"
    assert devs[0].name == "Test iPhone"


def test_ios_connector_discover_multiple_wifi_devices_and_prepare_usb(monkeypatch, tmp_path) -> None:
    from ios_klickr.device.ios_connector import IOSConnector

    class _FakeResp:
        def json(self):
            return {
                "UDID-1": [{"interface": "mobdev2-UDID-1-10.10.52.64"}],
                "UDID-2": [{"interface": "mobdev2-UDID-2-10.10.52.88"}],
                "UDID-STRANGER": [{"interface": "mobdev2-UDID-STRANGER-10.10.52.50"}],
            }

    monkeypatch.setattr("ios_klickr.device.ios_connector.requests.get", lambda *a, **kw: _FakeResp())
    lockdown_dir = tmp_path / "lockdown"
    lockdown_dir.mkdir()
    (lockdown_dir / "UDID-1.plist").write_text("plist", encoding="utf-8")
    (lockdown_dir / "SystemConfiguration.plist").write_text("sys", encoding="utf-8")

    conn = IOSConnector(known_devices_path=tmp_path / "known.json", lockdown_dir=lockdown_dir)
    # Only UDID-1 is in lockdown; UDID-2 not yet recorded, UDID-STRANGER ignored
    assert conn.discover_wifi_devices() == [("UDID-1", "10.10.52.64")]

    ran_cmds: list[list[str]] = []

    def _fake_run(cmd, **kwargs):
        ran_cmds.append(cmd)
        if "mounter" in cmd and "list" in cmd:
            return type("R", (), {"stdout": "[]", "stderr": "", "returncode": 0})()
        return type("R", (), {"stdout": "com.facebook.WebDriverAgentRunner.xctrunner.TEST", "stderr": "", "returncode": 0})()

    monkeypatch.setattr("ios_klickr.device.ios_connector.subprocess.run", _fake_run)
    monkeypatch.setattr(conn, "_wait_usb_tunnel", lambda udid, timeout_s=5.0: True)

    conn.prepare_usb_device("UDID-2", is_ios17_plus=True)
    assert any("wifi-connections" in c and "on" in c for c in ran_cmds)
    assert any("auto-mount" in c for c in ran_cmds)
    assert conn.has_wda_installed("UDID-2") is True
    # Now both UDID-1 (lockdown) and UDID-2 (USB-recorded) appear, stranger still excluded
    assert conn.discover_wifi_devices() == [("UDID-1", "10.10.52.64"), ("UDID-2", "10.10.52.88")]



