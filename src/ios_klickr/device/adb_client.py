"""Android ADB device discovery, screenshot capture, touch injection, and foreground app query."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
import shutil
import socket
import struct
import subprocess
import threading
import time
from typing import Callable, Optional

import cv2
import numpy as np

from .base import DeviceDriver


class ADBError(RuntimeError):
    """Raised when an ADB command or device operation fails."""


@dataclass
class ADBDeviceInfo:
    """Represents a connected Android device discovered via ADB."""

    serial: str
    model: str = ""
    is_wifi: bool = False


class ADBConnector:
    """Manages Android ADB device discovery, USB-to-Wi-Fi tcpip setup, and remembered IPs."""

    def __init__(
        self,
        adb_path: Optional[str] = None,
        known_devices_path: Optional[Path] = None,
    ) -> None:
        self._adb_path = adb_path or shutil.which("adb") or "adb"
        self._known_devices_path = known_devices_path or (
            Path.home() / ".config" / "ios_klickr" / "known_android_devices.json"
        )

    def is_available(self) -> bool:
        """Return True if the adb executable is available."""
        return bool(shutil.which(self._adb_path) or Path(self._adb_path).is_file())

    def _run_adb(self, *args: str, timeout: float = 8.0) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [self._adb_path, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    def _load_known(self) -> dict[str, dict[str, str]]:
        try:
            if self._known_devices_path.is_file():
                data = json.loads(self._known_devices_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return {str(k): dict(v) for k, v in data.items() if isinstance(v, dict)}
        except Exception:  # noqa: BLE001
            pass
        return {}

    def record_device(self, serial: str, model: str = "", ip: str = "") -> None:
        """Persist a USB/Wi-Fi Android device and its last known Wi-Fi IP."""
        if not serial:
            return
        known = self._load_known()
        entry = known.get(serial, {})
        if model:
            entry["model"] = model
        if ip:
            entry["ip"] = ip
        known[serial] = entry
        try:
            self._known_devices_path.parent.mkdir(parents=True, exist_ok=True)
            self._known_devices_path.write_text(
                json.dumps(known, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception:  # noqa: BLE001
            pass

    def get_remembered_wifi_targets(self) -> list[tuple[str, str]]:
        """Return [(label, ip), ...] for previously connected Android devices with a saved IP."""
        targets: list[tuple[str, str]] = []
        seen_ips: set[str] = set()
        for serial, info in self._load_known().items():
            ip = str(info.get("ip", "")).strip()
            if ip and ip not in seen_ips:
                seen_ips.add(ip)
                model = str(info.get("model", "")).strip() or serial
                targets.append((model, ip))
        return targets

    def list_devices(self) -> list[ADBDeviceInfo]:
        """Return online Android devices from `adb devices -l`."""
        if not self.is_available():
            return []
        proc = self._run_adb("devices", "-l", timeout=5.0)
        if proc.returncode != 0:
            return []
        devices: list[ADBDeviceInfo] = []
        for line in proc.stdout.splitlines()[1:]:
            line = line.strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) < 2 or parts[1] != "device":
                continue
            serial = parts[0]
            model = ""
            for token in parts[2:]:
                if token.startswith("model:"):
                    model = token.split(":", 1)[1].replace("_", " ")
                    break
            is_wifi = ":" in serial
            dev = ADBDeviceInfo(serial=serial, model=model or serial, is_wifi=is_wifi)
            if not is_wifi:
                self.record_device(serial, model=dev.model)
            devices.append(dev)
        return devices

    def get_device_wifi_ip(self, serial: str) -> Optional[str]:
        """Query the Android device's wlan0 IPv4 address via ADB."""
        proc = self._run_adb("-s", serial, "shell", "ip", "-f", "inet", "addr", "show", "wlan0", timeout=5.0)
        m = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)/", proc.stdout)
        if m:
            return m.group(1)
        proc2 = self._run_adb("-s", serial, "shell", "ip", "route", timeout=5.0)
        m2 = re.search(r"\bsrc\s+(\d+\.\d+\.\d+\.\d+)\b", proc2.stdout)
        return m2.group(1) if m2 else None

    def prepare_usb_wifi(
        self,
        device: ADBDeviceInfo,
        port: int = 5555,
        on_progress: Optional[Callable[[int, str], None]] = None,
    ) -> Optional[str]:
        """Enable `adb tcpip <port>` on USB device, wait for adbd restart, and save its Wi-Fi IP."""
        if on_progress:
            on_progress(35, f"讀取 {device.model} Wi-Fi IP 與開啟無線 ADB...")
        ip = self.get_device_wifi_ip(device.serial)
        self._run_adb("-s", device.serial, "tcpip", str(port), timeout=6.0)
        if on_progress:
            on_progress(55, "等待手機端 ADB 重新就緒...")
        self._run_adb("-s", device.serial, "wait-for-device", timeout=8.0)
        time.sleep(0.4)
        if ip:
            self.record_device(device.serial, model=device.model, ip=ip)
        return ip

    def connect_wifi(self, ip: str, port: int = 5555) -> str:
        """Connect to Android wireless ADB at ip:port and return the resulting serial."""
        target = f"{ip}:{port}" if ":" not in ip else ip
        proc = self._run_adb("connect", target, timeout=8.0)
        combined = (proc.stdout + "\n" + proc.stderr).strip()
        if proc.returncode != 0 or any(
            err in combined.lower() for err in ("failed", "cannot", "unable", "refused")
        ):
            raise ADBError(f"無法連線 Android Wi-Fi ADB ({target})：\n{combined}")
        return target


class ADBClient(DeviceDriver):
    """DeviceDriver implementation for Android devices over ADB + scrcpy H.264 stream."""

    def __init__(
        self,
        serial: str,
        adb_path: Optional[str] = None,
        enable_stream: bool = True,
        monitor_only: bool = False,
    ) -> None:
        self.serial = serial
        self._adb_path = adb_path or shutil.which("adb") or "adb"
        self._enable_stream = enable_stream
        self.monitor_only = monitor_only
        self._pixel_size: tuple[int, int] = (0, 0)
        self._frame_lock = threading.Lock()
        self._latest_frame: Optional[np.ndarray] = None
        self._latest_frame_ts: float = 0.0
        self._stream_connected: bool = False
        self._stream_stop = threading.Event()
        self._stream_thread: Optional[threading.Thread] = None
        self._srv_proc: Optional[subprocess.Popen[bytes]] = None
        self._forward_port: Optional[int] = None
        self._ctrl_lock = threading.Lock()
        self._ctrl_sock: Optional[socket.socket] = None
        self._active_app_ts: float = 0.0
        self._active_app_pkg: Optional[str] = None

    @property
    def screen_size(self) -> tuple[int, int]:
        return self._pixel_size

    @property
    def stream_connected(self) -> bool:
        return self._stream_connected

    def latest_frame_timestamp(self) -> float:
        """Return monotonic timestamp of the latest decoded stream frame."""
        with self._frame_lock:
            return self._latest_frame_ts

    def get_latest_frame(self, copy: bool = True) -> Optional[np.ndarray]:
        """Return latest decoded stream frame if stream is connected or fresh."""
        with self._frame_lock:
            if self._latest_frame is None:
                return None
            if not (self._stream_connected or (time.monotonic() - self._latest_frame_ts) < 5.0):
                return None
            return self._latest_frame.copy() if copy else self._latest_frame

    @staticmethod
    def _find_scrcpy_server() -> Optional[Path]:
        candidate = Path(__file__).resolve().parents[3] / "tools" / "scrcpy-server"
        return candidate if candidate.is_file() else None

    @staticmethod
    def _find_free_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            return int(s.getsockname()[1])

    def start_scrcpy_stream(self) -> bool:
        """Start background scrcpy 5.2 H.264 stream decoded via PyAV for 30 FPS preview & matching."""
        if self._stream_thread and self._stream_thread.is_alive():
            return self._stream_connected
        server_jar = self._find_scrcpy_server()
        if server_jar is None:
            return False
        try:
            import av  # noqa: F401
        except ImportError:
            return False

        self._stream_stop.clear()
        self._stream_thread = threading.Thread(
            target=self._scrcpy_loop, args=(server_jar,), daemon=True
        )
        self._stream_thread.start()
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline:
            if self._stream_connected and self._latest_frame is not None:
                return True
            if self._stream_stop.is_set():
                break
            time.sleep(0.05)
        return self._stream_connected

    def stop_scrcpy_stream(self) -> None:
        """Stop background scrcpy stream and clean up adb forward/server."""
        self._stream_stop.set()
        self._stream_connected = False
        with self._ctrl_lock:
            if self._ctrl_sock is not None:
                try:
                    self._ctrl_sock.close()
                except OSError:
                    pass
                self._ctrl_sock = None
        if self._srv_proc and self._srv_proc.poll() is None:
            self._srv_proc.terminate()
            try:
                self._srv_proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                self._srv_proc.kill()
        self._srv_proc = None
        if self._forward_port is not None:
            subprocess.run(
                [self._adb_path, "-s", self.serial, "forward", "--remove", f"tcp:{self._forward_port}"],
                capture_output=True,
                timeout=3.0,
                check=False,
            )
            self._forward_port = None
        if self._stream_thread and self._stream_thread.is_alive():
            self._stream_thread.join(timeout=1.5)
        self._stream_thread = None

    def _scrcpy_loop(self, server_jar: Path) -> None:
        while not self._stream_stop.is_set():
            self._run_scrcpy_session(server_jar)
            if not self._stream_stop.is_set():
                time.sleep(0.8)

    def _run_scrcpy_session(self, server_jar: Path) -> None:
        import av

        sock: Optional[socket.socket] = None
        try:
            subprocess.run(
                [self._adb_path, "-s", self.serial, "shell", "pkill", "-f", "com.genymobile.scrcpy.Server"],
                capture_output=True,
                timeout=3.0,
                check=False,
            )
            subprocess.run(
                [self._adb_path, "-s", self.serial, "push", str(server_jar), "/data/local/tmp/scrcpy-server.jar"],
                capture_output=True,
                timeout=10.0,
                check=True,
            )
            port = self._find_free_port()
            self._forward_port = port
            subprocess.run(
                [self._adb_path, "-s", self.serial, "forward", f"tcp:{port}", "localabstract:scrcpy"],
                capture_output=True,
                timeout=4.0,
                check=True,
            )
            self._srv_proc = subprocess.Popen(
                [
                    self._adb_path,
                    "-s",
                    self.serial,
                    "shell",
                    "CLASSPATH=/data/local/tmp/scrcpy-server.jar",
                    "app_process",
                    "/",
                    "com.genymobile.scrcpy.Server",
                    "5.2",
                    "log_level=warn",
                    "max_size=960",
                    "video_bit_rate=2500000",
                    "max_fps=30",
                    "tunnel_forward=true",
                    "audio=false",
                    "control=true",
                    "cleanup=false",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            time.sleep(0.6)
            sock = socket.create_connection(("127.0.0.1", port), timeout=4.0)
            sock.settimeout(5.0)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            ctrl = socket.create_connection(("127.0.0.1", port), timeout=4.0)
            ctrl.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            with self._ctrl_lock:
                self._ctrl_sock = ctrl

            def _drain_ctrl() -> None:
                while not self._stream_stop.is_set():
                    try:
                        if not ctrl.recv(4096):
                            break
                    except OSError:
                        break

            threading.Thread(target=_drain_ctrl, daemon=True).start()

            def _recv_exact(n: int) -> Optional[bytes]:
                buf = bytearray()
                while len(buf) < n and not self._stream_stop.is_set():
                    try:
                        chunk = sock.recv(n - len(buf))
                    except socket.timeout:
                        continue
                    if not chunk:
                        return None
                    buf.extend(chunk)
                return bytes(buf) if len(buf) == n else None

            if _recv_exact(81) is None:
                return
            codec = av.CodecContext.create("h264", "r")
            codec.flags |= av.codec.context.Flags.low_delay
            codec.thread_type = "SLICE"
            cfg = b""
            self._stream_connected = True
            while not self._stream_stop.is_set():
                meta = _recv_exact(12)
                if not meta:
                    break
                pts, sz = struct.unpack(">QI", meta)
                if sz <= 0 or sz > 16_000_000:
                    break
                pkt = _recv_exact(sz)
                if not pkt:
                    break
                if pts & (1 << 62):
                    cfg = pkt
                    continue
                if cfg:
                    pkt = cfg + pkt
                    cfg = b""
                for frame in codec.decode(av.Packet(pkt)):
                    arr = frame.to_ndarray(format="bgr24")
                    with self._frame_lock:
                        self._latest_frame = arr
                        self._latest_frame_ts = time.monotonic()
        except Exception:  # noqa: BLE001
            pass
        finally:
            self._stream_connected = False
            with self._ctrl_lock:
                if self._ctrl_sock is not None:
                    try:
                        self._ctrl_sock.close()
                    except OSError:
                        pass
                    self._ctrl_sock = None
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
            if self._srv_proc and self._srv_proc.poll() is None:
                self._srv_proc.terminate()
            self._srv_proc = None
            if self._forward_port is not None:
                subprocess.run(
                    [self._adb_path, "-s", self.serial, "forward", "--remove", f"tcp:{self._forward_port}"],
                    capture_output=True,
                    timeout=3.0,
                    check=False,
                )
                self._forward_port = None

    def connect(self) -> None:
        """Verify device reachability, cache screen resolution, and start scrcpy stream if available."""
        proc = subprocess.run(
            [self._adb_path, "-s", self.serial, "shell", "wm", "size"],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
        m = re.search(r"Override size:\s*(\d+)x(\d+)", proc.stdout) or re.search(
            r"Physical size:\s*(\d+)x(\d+)", proc.stdout
        )
        if m:
            self._pixel_size = (int(m.group(1)), int(m.group(2)))
        if self._enable_stream:
            self.start_scrcpy_stream()
        if self._pixel_size == (0, 0) or self._latest_frame is None:
            try:
                img = self._capture_screencap()
            except ADBError as exc:
                if not any(k in str(exc).lower() for k in ("not found", "offline")):
                    raise
                subprocess.run(
                    [self._adb_path, "-s", self.serial, "wait-for-device"],
                    capture_output=True,
                    timeout=6.0,
                    check=False,
                )
                time.sleep(0.5)
                img = self._capture_screencap()
            if self._pixel_size == (0, 0):
                self._pixel_size = (img.shape[1], img.shape[0])

    def _capture_screencap(self) -> np.ndarray:
        """Capture screenshot via RAW `adb exec-out screencap` (2x faster than PNG), fallback to PNG."""
        raw_proc = subprocess.run(
            [self._adb_path, "-s", self.serial, "exec-out", "screencap"],
            capture_output=True,
            timeout=6.0,
            check=False,
        )
        if raw_proc.returncode == 0 and len(raw_proc.stdout) >= 16:
            w, h, _fmt = struct.unpack_from("<III", raw_proc.stdout, 0)
            expected = w * h * 4
            if w > 0 and h > 0 and len(raw_proc.stdout) >= 12 + expected:
                rgba = np.frombuffer(raw_proc.stdout, dtype=np.uint8, count=expected, offset=12).reshape((h, w, 4))
                bgr = cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGR)
                self._pixel_size = (w, h)
                with self._frame_lock:
                    self._latest_frame = bgr
                    self._latest_frame_ts = time.monotonic()
                return bgr

        proc = subprocess.run(
            [self._adb_path, "-s", self.serial, "exec-out", "screencap", "-p"],
            capture_output=True,
            timeout=8.0,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            raise ADBError(f"ADB 擷取畫面失敗 ({self.serial})：{err or 'empty output'}")
        arr = np.frombuffer(proc.stdout, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            raise ADBError("ADB 畫面解碼失敗 (screencap PNG decode failed)")
        self._pixel_size = (img.shape[1], img.shape[0])
        with self._frame_lock:
            self._latest_frame = img
            self._latest_frame_ts = time.monotonic()
        return img

    def screenshot(self) -> np.ndarray:
        """Return latest scrcpy stream frame if connected/fresh, else fallback to fast RAW screencap."""
        cached = self.get_latest_frame(copy=True)
        if cached is not None:
            return cached
        return self._capture_screencap()

    def force_refresh(self) -> np.ndarray:
        """Capture a fresh screenshot immediately and restart stalled scrcpy stream if needed."""
        stale = (time.monotonic() - self.latest_frame_timestamp()) > 3.0
        img = self._capture_screencap()
        if self._enable_stream and stale and not self._stream_connected:
            self.start_scrcpy_stream()
        return img.copy()

    def _send_scrcpy_touch(self, action: int, x: int, y: int) -> bool:
        """Send binary INJECT_TOUCH_EVENT (type=2) via scrcpy control socket for <2ms sync."""
        w, h = self._pixel_size
        if w <= 0 or h <= 0:
            return False
        cx = max(0, min(w - 1, int(x)))
        cy = max(0, min(h - 1, int(y)))
        pressure = 0xFFFF if action in (0, 2) else 0
        # POINTER_ID_GENERIC_FINGER = -2 (0xFFFFFFFFFFFFFFFE) with actionButton=0, buttons=0
        # ensures Android treats it as a real touchscreen finger rather than a mouse pointer.
        payload = struct.pack(
            ">BBQiiHHHII", 2, action, 0xFFFFFFFFFFFFFFFE, cx, cy, w, h, pressure, 0, 0
        )
        with self._ctrl_lock:
            if self._ctrl_sock is None:
                return False
            try:
                self._ctrl_sock.sendall(payload)
                return True
            except OSError:
                try:
                    self._ctrl_sock.close()
                except OSError:
                    pass
                self._ctrl_sock = None
                return False

    def tap(self, x: int, y: int, duration_ms: int = 50) -> None:
        """Inject tap via instant scrcpy control socket (fallback to ADB input)."""
        if self.monitor_only:
            return
        if self._send_scrcpy_touch(0, x, y):
            time.sleep(max(0.015, duration_ms / 1000.0))
            self._send_scrcpy_touch(1, x, y)
            return
        if duration_ms > 120:
            cmd = [
                self._adb_path,
                "-s",
                self.serial,
                "shell",
                "input",
                "swipe",
                str(int(x)),
                str(int(y)),
                str(int(x)),
                str(int(y)),
                str(int(duration_ms)),
            ]
        else:
            cmd = [
                self._adb_path,
                "-s",
                self.serial,
                "shell",
                "input",
                "tap",
                str(int(x)),
                str(int(y)),
            ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=6.0, check=False)
        if proc.returncode != 0:
            raise ADBError(f"ADB 點擊失敗：{proc.stderr.strip()}")

    def swipe(
        self,
        from_x: int,
        from_y: int,
        to_x: int,
        to_y: int,
        duration_ms: int = 300,
    ) -> None:
        """Inject swipe via instant scrcpy control socket (fallback to ADB input)."""
        if self.monitor_only:
            return
        dur = max(50, int(duration_ms))
        if self._send_scrcpy_touch(0, from_x, from_y):
            steps = max(4, min(20, dur // 20))
            step_sleep = (dur / 1000.0) / steps
            for i in range(1, steps + 1):
                t = i / steps
                mx = int(round(from_x + (to_x - from_x) * t))
                my = int(round(from_y + (to_y - from_y) * t))
                time.sleep(step_sleep)
                self._send_scrcpy_touch(2, mx, my)
            self._send_scrcpy_touch(1, to_x, to_y)
            return
        proc = subprocess.run(
            [
                self._adb_path,
                "-s",
                self.serial,
                "shell",
                "input",
                "swipe",
                str(int(from_x)),
                str(int(from_y)),
                str(int(to_x)),
                str(int(to_y)),
                str(dur),
            ],
            capture_output=True,
            text=True,
            timeout=max(6.0, dur / 1000.0 + 3.0),
            check=False,
        )
        if proc.returncode != 0:
            raise ADBError(f"ADB 滑動失敗：{proc.stderr.strip()}")

    def active_app_bundle_id(self, max_age_s: float = 0.35) -> Optional[str]:
        """Return foreground Android package name via `dumpsys window`, or None on failure (fail-safe)."""
        now = time.monotonic()
        if self._active_app_pkg and (now - self._active_app_ts) < max_age_s:
            return self._active_app_pkg
        try:
            proc = subprocess.run(
                [self._adb_path, "-s", self.serial, "shell", "dumpsys", "window"],
                capture_output=True,
                text=True,
                timeout=2.5,
                check=False,
            )
            if proc.returncode != 0:
                self._active_app_pkg = None
                return None
            for line in proc.stdout.splitlines():
                if "mCurrentFocus" in line or "mFocusedApp" in line:
                    m = re.search(r"\b([a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+)+)/", line)
                    if m:
                        self._active_app_pkg = m.group(1)
                        self._active_app_ts = now
                        return self._active_app_pkg
        except Exception:  # noqa: BLE001
            pass
        self._active_app_pkg = None
        return None

    def close(self) -> None:
        """Tear down scrcpy background stream and port forwarding."""
        self.stop_scrcpy_stream()

