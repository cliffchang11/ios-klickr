"""Cross-platform iPhone USB/Wi-Fi discovery, port forwarding, and WDA launch helper."""

from __future__ import annotations

from dataclasses import dataclass
import re
import shutil
import socket
import subprocess
import sys
import time
from typing import Optional

import psutil
import requests


@dataclass
class ConnectedDevice:
    """Metadata for a USB-connected iOS device."""

    udid: str
    name: str = "iPhone"
    product_type: str = ""
    ios_version: str = ""

    @property
    def is_ios17_plus(self) -> bool:
        """Return True if iOS major version is 17 or newer."""
        if not self.ios_version:
            return False
        try:
            major = int(self.ios_version.split(".")[0])
            return major >= 17
        except ValueError:
            return False


def build_pmd3_cmd(*args: str) -> list[str]:
    """Build cross-platform command to invoke pymobiledevice3 (works in PyInstaller too)."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--pmd3", *args]
    return [sys.executable, "-m", "pymobiledevice3", *args]


class IOSConnector:
    """Manages USB/Wi-Fi device discovery, port forwarding, and WDA startup."""

    def __init__(self, wda_port: int = 8100, mjpeg_port: int = 9100) -> None:
        self.wda_port = wda_port
        self.mjpeg_port = mjpeg_port
        self._forward_procs: list[subprocess.Popen[bytes]] = []
        self._wda_proc: Optional[subprocess.Popen[bytes]] = None

    def list_devices(self) -> list[ConnectedDevice]:
        """Discover USB-connected iOS devices using pymobiledevice3 (cross-platform)."""
        try:
            from pymobiledevice3.lockdown import create_using_usbmux
            from pymobiledevice3.usbmux import list_devices as usbmux_list_devices

            usb_devs = [d for d in usbmux_list_devices() if d.connection_type == "USB"]
            result: list[ConnectedDevice] = []
            for d in usb_devs:
                info = ConnectedDevice(udid=d.serial)
                try:
                    ld = create_using_usbmux(serial=d.serial)
                    info.name = str(ld.all_values.get("DeviceName", "iPhone"))
                    info.product_type = str(ld.all_values.get("ProductType", ""))
                    info.ios_version = str(ld.all_values.get("ProductVersion", ""))
                except Exception:  # noqa: BLE001
                    pass
                result.append(info)
            return result
        except Exception:  # noqa: BLE001
            return []

    def _spawn_forward(self, port: int, udid: Optional[str]) -> None:
        if shutil.which("iproxy"):
            cmd = ["iproxy", str(port), str(port)]
            if udid:
                cmd.extend(["-u", udid])
        else:
            args = ["usbmux", "forward", str(port), str(port)]
            if udid:
                args.extend(["--udid", udid])
            cmd = build_pmd3_cmd(*args)
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._forward_procs.append(proc)

    def start_port_forward(self, udid: Optional[str] = None) -> bool:
        """Start local port forwarding for both WDA (8100) and MJPEG stream (9100)."""
        self.stop_port_forward()
        self._spawn_forward(self.wda_port, udid)
        self._spawn_forward(self.mjpeg_port, udid)
        self._wait_port_ready(self.mjpeg_port, timeout_s=1.5)
        return self._wait_port_ready(self.wda_port, timeout_s=3.0)

    @staticmethod
    def _wait_port_ready(port: int, timeout_s: float = 3.0) -> bool:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(0.2)
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    return True
            time.sleep(0.1)
        return False

    def stop_port_forward(self) -> None:
        """Terminate active port forwarding subprocesses if running."""
        for proc in self._forward_procs:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
        self._forward_procs.clear()

    def stop_wda(self) -> None:
        """Terminate WDA xcuitest subprocess and any stale xcuitest runners (cross-platform)."""
        if self._wda_proc and self._wda_proc.poll() is None:
            self._wda_proc.terminate()
            try:
                self._wda_proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._wda_proc.kill()
        self._wda_proc = None

        for proc in psutil.process_iter(["cmdline"]):
            try:
                cmdline = " ".join(proc.info.get("cmdline") or [])
                if "developer" in cmdline and "xcuitest" in cmdline and "pymobiledevice3" in cmdline:
                    proc.terminate()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

    def stop_all(self) -> None:
        """Stop both WDA runner and port forwarding subprocesses."""
        self.stop_wda()
        self.stop_port_forward()

    def is_wda_ready(self, host: str = "127.0.0.1") -> bool:
        """Return True if WDA HTTP /status responds ready on the given host."""
        try:
            resp = requests.get(f"http://{host}:{self.wda_port}/status", timeout=0.8)
            return resp.status_code == 200 and bool(resp.json().get("value", {}).get("ready", True))
        except Exception:  # noqa: BLE001
            return False

    def find_wda_bundle_id(self, udid: str) -> str:
        """Discover installed WebDriverAgentRunner bundle ID on the device."""
        proc = subprocess.run(
            build_pmd3_cmd("apps", "list", "--udid", udid),
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        m = re.search(r'com\.facebook\.WebDriverAgentRunner\.xctrunner[^"\s]*', proc.stdout)
        return m.group(0) if m else "com.facebook.WebDriverAgentRunner.xctrunner.6SZFS7K342"

    def discover_wifi_device(self) -> Optional[tuple[str, str]]:
        """Query local tunneld for a Wi-Fi/mobdev2 paired device, returning (udid, ip)."""
        try:
            resp = requests.get("http://127.0.0.1:49151/", timeout=1.0)
            data = resp.json()
        except Exception:  # noqa: BLE001
            return None
        for udid, entries in data.items():
            for entry in entries:
                iface = str(entry.get("interface", ""))
                m = re.search(r"(\d+\.\d+\.\d+\.\d+)$", iface)
                if m:
                    return (udid, m.group(1))
        return None

    def ensure_wifi_wda_running(
        self, udid: str, ip: str, timeout_s: float = 20.0, force_restart: bool = False
    ) -> bool:
        """Ensure WDA xcuitest is running over Wi-Fi tunnel and reachable at ip:wda_port."""
        if not force_restart and self.is_wda_ready(host=ip):
            return True
        self.stop_wda()
        if force_restart:
            time.sleep(0.5)
        bundle_id = self.find_wda_bundle_id(udid)
        cmd = build_pmd3_cmd("developer", "dvt", "xcuitest", "--tunnel", udid, bundle_id)
        self._wda_proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.is_wda_ready(host=ip):
                return True
            if self._wda_proc.poll() is not None:
                return False
            time.sleep(0.4)
        return False

    def _wait_usb_tunnel(self, udid: str, timeout_s: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            try:
                resp = requests.get("http://127.0.0.1:49151/", timeout=0.8)
                if f"usbmux-{udid}" in resp.text:
                    return True
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.25)
        return False

    def ensure_wda_running(
        self, device: ConnectedDevice, timeout_s: float = 15.0, force_restart: bool = False
    ) -> bool:
        """Ensure port forwarding and WDA xcuitest are running (handles USB replug)."""
        self.start_port_forward(device.udid)
        if not force_restart and self.is_wda_ready():
            return True

        self.stop_wda()
        if force_restart:
            time.sleep(0.5)
        if device.is_ios17_plus:
            if not self._wait_usb_tunnel(device.udid, timeout_s=5.0):
                return False
            mounter = subprocess.run(
                build_pmd3_cmd("mounter", "list", "--tunnel", device.udid),
                capture_output=True,
                text=True,
                timeout=6,
                check=False,
            )
            if mounter.stdout.strip() == "[]":
                subprocess.run(
                    build_pmd3_cmd("mounter", "auto-mount", "--tunnel", device.udid),
                    capture_output=True,
                    timeout=20,
                    check=False,
                )

        bundle_id = self.find_wda_bundle_id(device.udid)
        args = ["developer", "dvt", "xcuitest"]
        if device.is_ios17_plus:
            args.extend(["--tunnel", device.udid])
        args.append(bundle_id)

        self._wda_proc = subprocess.Popen(
            build_pmd3_cmd(*args), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.is_wda_ready():
                return True
            if self._wda_proc.poll() is not None:
                return False
            time.sleep(0.3)
        return False

    @staticmethod
    def build_wda_launch_commands(
        device: ConnectedDevice,
        wda_bundle_id: str = "com.facebook.WebDriverAgentRunner.xctrunner.6SZFS7K342",
    ) -> list[str]:
        """Return CLI commands needed to start WDA on the target iOS version."""
        if device.is_ios17_plus:
            return [
                "sudo pymobiledevice3 remote tunneld",
                f"pymobiledevice3 developer dvt xcuitest {wda_bundle_id}",
            ]
        return [
            f"pymobiledevice3 developer dvt xcuitest {wda_bundle_id}",
        ]
