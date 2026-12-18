"""WebDriverAgent (WDA) HTTP client implementing DeviceDriver."""

from __future__ import annotations

import base64
import threading
import time
from typing import Any, Optional

import cv2
import numpy as np
import requests

from .base import DeviceDriver


class WDAError(RuntimeError):
    """Raised when WebDriverAgent communication fails."""


class WDAClient(DeviceDriver):
    """Controls an iOS device over WebDriverAgent's HTTP JSON / W3C Actions API.

    WDA screenshots are in physical pixels while W3C touch actions expect
    logical points. This client automatically queries the device scale factor
    and converts incoming pixel coordinates into logical points.
    """

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8100",
        mjpeg_url: str = "http://127.0.0.1:9100",
        timeout: float = 5.0,
        session: Optional[requests.Session] = None,
        enable_mjpeg: bool = True,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.mjpeg_url = mjpeg_url.rstrip("/")
        self.timeout = timeout
        self._owns_http = session is None
        self._http = session or requests.Session()
        self._enable_mjpeg = enable_mjpeg and (session is None)
        self._session_id: Optional[str] = None
        self._scale: float = 1.0
        self._pixel_size: tuple[int, int] = (0, 0)

        self._frame_lock = threading.Lock()
        self._latest_jpeg: Optional[bytes] = None
        self._latest_frame: Optional[np.ndarray] = None
        self._latest_frame_ts: float = 0.0
        self._mjpeg_connected: bool = False
        self._mjpeg_stop = threading.Event()
        self._mjpeg_thread: Optional[threading.Thread] = None
        self._active_app_ts: float = 0.0
        self._active_app_bundle: Optional[str] = None

    def connect(self) -> None:
        """Verify WDA health, create a WebDriver session, and cache screen metrics."""
        self._session_id = None
        self.status()
        self._ensure_session()
        self._refresh_screen_metrics()
        if self._enable_mjpeg:
            self._configure_mjpeg_settings()
            self.start_mjpeg_stream()

    def _configure_mjpeg_settings(self, fps: int = 45) -> None:
        """Tune WDA MJPEG server framerate and quality for low-latency streaming."""
        sid = self._ensure_session()
        try:
            self._request(
                "POST",
                f"/session/{sid}/appium/settings",
                json={
                    "settings": {
                        "mjpegServerFramerate": int(fps),
                        "mjpegServerScreenshotQuality": 75,
                        "mjpegScalingFactor": 50,
                    }
                },
            )
        except WDAError:
            pass

    def set_stream_fps(self, fps: int) -> None:
        """Dynamically adjust WDA MJPEG framerate (e.g. 12 for power-saving, 45 for smooth preview)."""
        if self._session_id:
            self._configure_mjpeg_settings(fps=fps)

    def start_mjpeg_stream(self) -> None:
        """Start background thread reading latest JPEG frames from WDA MJPEG server."""
        if self._mjpeg_thread and self._mjpeg_thread.is_alive():
            return
        self._mjpeg_stop.clear()
        self._mjpeg_thread = threading.Thread(target=self._mjpeg_loop, daemon=True)
        self._mjpeg_thread.start()

    def stop_mjpeg_stream(self) -> None:
        """Stop background MJPEG stream thread."""
        self._mjpeg_stop.set()
        if self._mjpeg_thread and self._mjpeg_thread.is_alive():
            self._mjpeg_thread.join(timeout=1.5)
        self._mjpeg_thread = None

    def close(self) -> None:
        """Release MJPEG background stream and HTTP resources."""
        self.stop_mjpeg_stream()

    def _mjpeg_loop(self) -> None:
        while not self._mjpeg_stop.is_set():
            try:
                with requests.get(
                    f"{self.mjpeg_url}/", stream=True, timeout=(2.0, 10.0)
                ) as resp:
                    self._mjpeg_connected = True
                    buf = bytearray()
                    for chunk in resp.iter_content(chunk_size=8192):
                        if self._mjpeg_stop.is_set():
                            return
                        if not chunk:
                            continue
                        buf.extend(chunk)
                        # Keep only the most recent complete JPEG frame in buffer
                        last_frame: Optional[bytes] = None
                        while True:
                            s = buf.find(b"\xff\xd8")
                            if s == -1:
                                buf.clear()
                                break
                            e = buf.find(b"\xff\xd9", s + 2)
                            if e == -1:
                                if s > 0:
                                    del buf[:s]
                                break
                            last_frame = bytes(buf[s : e + 2])
                            del buf[: e + 2]
                        if last_frame is not None:
                            with self._frame_lock:
                                self._latest_jpeg = last_frame
                                self._latest_frame = None
                                self._latest_frame_ts = time.monotonic()
            except requests.RequestException:
                self._mjpeg_connected = False
                if not self._mjpeg_stop.is_set():
                    time.sleep(0.3)
            finally:
                self._mjpeg_connected = False

    def status(self) -> dict[str, Any]:
        """Query WDA /status endpoint."""
        resp = self._request("GET", "/status")
        return resp.get("value", resp)

    def _ensure_session(self) -> str:
        if self._session_id:
            return self._session_id
        payload = {"capabilities": {"alwaysMatch": {}, "firstMatch": [{}]}}
        resp = self._request("POST", "/session", json=payload)
        sid = resp.get("sessionId") or resp.get("value", {}).get("sessionId")
        if not sid:
            raise WDAError(f"Failed to obtain WDA sessionId from response: {resp}")
        self._session_id = sid
        return sid

    def _refresh_screen_metrics(self) -> None:
        sid = self._ensure_session()
        win = self._request("GET", f"/session/{sid}/window/size").get("value", {})
        logical_w = int(win.get("width", 0))
        logical_h = int(win.get("height", 0))

        # Query actual screenshot dimensions to derive exact pixel scale factor
        img = self.screenshot()
        px_h, px_w = img.shape[:2]
        self._pixel_size = (px_w, px_h)
        if logical_w > 0:
            self._scale = px_w / logical_w
        else:
            self._scale = 1.0
        with self._frame_lock:
            self._latest_frame = img
            self._latest_frame_ts = time.monotonic()

    @property
    def scale(self) -> float:
        """Return physical-pixel to logical-point scale factor."""
        return self._scale

    @property
    def screen_size(self) -> tuple[int, int]:
        """Return physical pixel dimensions (width, height)."""
        if self._pixel_size == (0, 0):
            self._refresh_screen_metrics()
        return self._pixel_size

    def _to_logical(self, x: int, y: int) -> tuple[int, int]:
        scale = self._scale if self._scale > 0 else 1.0
        return (int(round(x / scale)), int(round(y / scale)))

    def latest_frame_timestamp(self) -> float:
        """Return monotonic timestamp of the latest received stream frame."""
        with self._frame_lock:
            return self._latest_frame_ts

    def get_latest_frame(self, copy: bool = True) -> Optional[np.ndarray]:
        """Lazily decode and return the latest MJPEG frame if stream is connected or fresh."""
        with self._frame_lock:
            if not (self._mjpeg_connected or (time.monotonic() - self._latest_frame_ts) < 8.0):
                return None
            if self._latest_frame is None and self._latest_jpeg is not None:
                arr = np.frombuffer(self._latest_jpeg, dtype=np.uint8)
                self._latest_frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if self._latest_frame is None:
                return None
            return self._latest_frame.copy() if copy else self._latest_frame

    def _fetch_png_screenshot(self) -> np.ndarray:
        resp = self._request("GET", "/screenshot", timeout=6.0)
        b64_png = resp.get("value")
        if not b64_png:
            raise WDAError("Empty screenshot payload from WDA")
        raw = base64.b64decode(b64_png)
        arr = np.frombuffer(raw, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            raise WDAError("Failed to decode PNG screenshot from WDA")
        self._pixel_size = (img.shape[1], img.shape[0])
        return img

    def screenshot(self) -> np.ndarray:
        """Return latest MJPEG frame if stream is connected/fresh, else fallback to HTTP /screenshot."""
        cached = self.get_latest_frame(copy=True)
        if cached is not None:
            return cached
        return self._fetch_png_screenshot()

    def force_refresh(self) -> np.ndarray:
        """Bypass MJPEG cache, fetch a fresh PNG screenshot, and restart stalled MJPEG stream."""
        stale = (time.monotonic() - self.latest_frame_timestamp()) > 3.0
        img = self._fetch_png_screenshot()
        with self._frame_lock:
            self._latest_jpeg = None
            self._latest_frame = img
            self._latest_frame_ts = time.monotonic()
        if self._enable_mjpeg and stale:
            self.stop_mjpeg_stream()
            self.start_mjpeg_stream()
        return img.copy()

    def active_app_bundle_id(self, max_age_s: float = 0.35) -> Optional[str]:
        """Query WDA /wda/activeAppInfo with short TTL cache; returns None on failure (fail-safe)."""
        now = time.monotonic()
        if self._active_app_bundle and (now - self._active_app_ts) < max_age_s:
            return self._active_app_bundle
        try:
            resp = self._request("GET", "/wda/activeAppInfo", timeout=1.5)
        except Exception:
            self._active_app_bundle = None
            return None
        val = resp.get("value") if isinstance(resp, dict) else None
        bid = val.get("bundleId") if isinstance(val, dict) else None
        if isinstance(bid, str) and bid.strip():
            self._active_app_bundle = bid.strip()
            self._active_app_ts = now
            return self._active_app_bundle
        self._active_app_bundle = None
        return None

    def tap(self, x: int, y: int, duration_ms: int = 50) -> None:
        """Perform a W3C touch tap at physical pixel coordinates (x, y)."""
        lx, ly = self._to_logical(x, y)
        hold_ms = max(10, int(duration_ms))
        actions = [
            {
                "type": "pointer",
                "id": "finger1",
                "parameters": {"pointerType": "touch"},
                "actions": [
                    {"type": "pointerMove", "duration": 0, "x": lx, "y": ly},
                    {"type": "pointerDown", "button": 0},
                    {"type": "pause", "duration": hold_ms},
                    {"type": "pointerUp", "button": 0},
                ],
            }
        ]
        self._send_actions(actions)

    def swipe(
        self,
        from_x: int,
        from_y: int,
        to_x: int,
        to_y: int,
        duration_ms: int = 300,
    ) -> None:
        """Perform a W3C touch swipe between physical pixel coordinates."""
        fx, fy = self._to_logical(from_x, from_y)
        tx, ty = self._to_logical(to_x, to_y)
        move_ms = max(50, int(duration_ms))
        actions = [
            {
                "type": "pointer",
                "id": "finger1",
                "parameters": {"pointerType": "touch"},
                "actions": [
                    {"type": "pointerMove", "duration": 0, "x": fx, "y": fy},
                    {"type": "pointerDown", "button": 0},
                    {"type": "pointerMove", "duration": move_ms, "x": tx, "y": ty},
                    {"type": "pointerUp", "button": 0},
                ],
            }
        ]
        self._send_actions(actions)

    def _send_actions(self, actions: list[dict[str, Any]]) -> None:
        sid = self._ensure_session()
        try:
            self._request("POST", f"/session/{sid}/actions", json={"actions": actions})
        except WDAError:
            # Session may have expired; recreate once and retry
            self._session_id = None
            sid = self._ensure_session()
            self._request("POST", f"/session/{sid}/actions", json={"actions": actions})

    def _request(self, method: str, path: str, timeout: Optional[float] = None, **kwargs: Any) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        req_timeout = timeout if timeout is not None else self.timeout
        last_exc: Optional[Exception] = None
        attempts = 2 if self._owns_http else 1
        for attempt in range(attempts):
            try:
                resp = self._http.request(method, url, timeout=req_timeout, **kwargs)
                break
            except requests.ConnectionError as exc:
                last_exc = exc
                if attempt + 1 < attempts:
                    self._http.close()
                    self._http = requests.Session()
                    continue
                raise WDAError(f"WDA request error on {method} {url}: {exc}") from exc
            except requests.RequestException as exc:
                raise WDAError(f"WDA request error on {method} {url}: {exc}") from exc
        else:
            raise WDAError(f"WDA request error on {method} {url}: {last_exc}")

        if resp.status_code >= 400:
            raise WDAError(f"WDA HTTP {resp.status_code} on {method} {url}: {resp.text[:300]}")

        try:
            return resp.json()
        except ValueError as exc:
            raise WDAError(f"Invalid JSON from WDA {url}") from exc

