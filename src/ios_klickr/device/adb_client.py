"""Android ADB device discovery, screenshot capture, touch injection, and foreground app query."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
import shutil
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
    """DeviceDriver implementation for Android devices over ADB."""

    def __init__(self, serial: str, adb_path: Optional[str] = None) -> None:
        self.serial = serial
        self._adb_path = adb_path or shutil.which("adb") or "adb"
        self._pixel_size: tuple[int, int] = (0, 0)
        self._frame_lock = threading.Lock()
        self._latest_frame: Optional[np.ndarray] = None
        self._active_app_ts: float = 0.0
        self._active_app_pkg: Optional[str] = None

    @property
    def screen_size(self) -> tuple[int, int]:
        return self._pixel_size

    def connect(self) -> None:
        """Verify device reachability and cache screen resolution."""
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
        try:
            img = self.screenshot()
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
            img = self.screenshot()
        if self._pixel_size == (0, 0):
            self._pixel_size = (img.shape[1], img.shape[0])

    def screenshot(self) -> np.ndarray:
        """Capture current Android screen via `adb exec-out screencap -p`."""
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
        return img

    def force_refresh(self) -> np.ndarray:
        """Capture a fresh screenshot immediately."""
        return self.screenshot()

    def tap(self, x: int, y: int, duration_ms: int = 50) -> None:
        """Inject tap (or long-press swipe when duration_ms > 120) via ADB."""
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
        """Inject swipe gesture via ADB."""
        dur = max(50, int(duration_ms))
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
        """No persistent background stream to tear down."""
        return

