"""Cross-platform iPhone USB/Wi-Fi discovery, port forwarding, and WDA launch helper."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import inspect
import json
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time
from typing import Any, Callable, Optional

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


def _run_maybe_async(value: Any) -> Any:
    """Resolve an awaitable returned by newer pymobiledevice3 async APIs, or return sync values as-is."""
    if not inspect.isawaitable(value):
        return value
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(value)
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, value).result()


class IOSConnector:
    """Manages USB/Wi-Fi device discovery, port forwarding, and WDA startup."""

    def __init__(
        self,
        wda_port: int = 8100,
        mjpeg_port: int = 9100,
        known_devices_path: Optional[Path] = None,
        lockdown_dir: Optional[Path] = None,
    ) -> None:
        self.wda_port = wda_port
        self.mjpeg_port = mjpeg_port
        self._forward_procs: list[subprocess.Popen[bytes]] = []
        self._wda_proc: Optional[subprocess.Popen[bytes]] = None
        self._wda_bundle_cache: dict[str, str] = {}
        self._known_devices_path = known_devices_path or (
            Path.home() / ".config" / "ios_klickr" / "known_devices.json"
        )
        if lockdown_dir is not None:
            self._lockdown_dir = lockdown_dir
        elif sys.platform == "win32":
            self._lockdown_dir = Path("C:/ProgramData/Apple/Lockdown")
        elif sys.platform == "darwin":
            self._lockdown_dir = Path("/var/db/lockdown")
        else:
            self._lockdown_dir = Path("/var/lib/lockdown")

    def _load_known_devices(self) -> dict[str, str]:
        try:
            if self._known_devices_path.is_file():
                data = json.loads(self._known_devices_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return {str(k): str(v) for k, v in data.items()}
        except Exception:  # noqa: BLE001
            pass
        return {}

    def record_usb_device(self, udid: str, name: str = "") -> None:
        """Persist a USB-connected device UDID into the local trusted device allowlist."""
        if not udid:
            return
        known = self._load_known_devices()
        if known.get(udid) == (name or known.get(udid, "")) and udid in known:
            return
        known[udid] = name or known.get(udid, "") or "iPhone"
        try:
            self._known_devices_path.parent.mkdir(parents=True, exist_ok=True)
            self._known_devices_path.write_text(
                json.dumps(known, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception:  # noqa: BLE001
            pass

    def get_device_name(self, udid: str) -> str:
        """Return saved friendly device name for UDID if known, else empty string."""
        return self._load_known_devices().get(udid, "")

    def get_trusted_udids(self) -> set[str]:
        """Return UDIDs previously connected via USB or present in system lockdown pairing records."""
        trusted = set(self._load_known_devices().keys())
        try:
            if self._lockdown_dir.is_dir():
                for plist in self._lockdown_dir.glob("*.plist"):
                    if plist.stem != "SystemConfiguration":
                        trusted.add(plist.stem)
        except Exception:  # noqa: BLE001
            pass
        return trusted

    def list_devices(self) -> list[ConnectedDevice]:
        """Discover USB-connected iOS devices using pymobiledevice3 (supports both sync and async APIs)."""
        try:
            from pymobiledevice3.lockdown import create_using_usbmux
            from pymobiledevice3.usbmux import list_devices as usbmux_list_devices

            all_devs = _run_maybe_async(usbmux_list_devices())
            usb_devs = [d for d in all_devs if d.connection_type == "USB"]
            result: list[ConnectedDevice] = []
            for d in usb_devs:
                info = ConnectedDevice(udid=d.serial)
                try:
                    ld = _run_maybe_async(create_using_usbmux(serial=d.serial))
                    info.name = str(ld.all_values.get("DeviceName", "iPhone"))
                    info.product_type = str(ld.all_values.get("ProductType", ""))
                    info.ios_version = str(ld.all_values.get("ProductVersion", ""))
                except Exception:  # noqa: BLE001
                    pass
                self.record_usb_device(info.udid, info.name)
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

    def _query_wda_bundle_id(self, udid: str, use_tunnel: bool = False) -> Optional[str]:
        """Return installed WebDriverAgentRunner bundle ID on the device, or None if not installed."""
        flag = "--tunnel" if use_tunnel else "--udid"
        proc = subprocess.run(
            build_pmd3_cmd("apps", "list", flag, udid),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        m = re.search(r'com\.facebook\.WebDriverAgentRunner\.xctrunner[^"\s]*', proc.stdout)
        if m:
            self._wda_bundle_cache[udid] = m.group(0)
            return m.group(0)
        return None

    def has_wda_installed(self, udid: str) -> bool:
        """Return True if WebDriverAgentRunner is installed on the given device."""
        return (udid in self._wda_bundle_cache) or (self._query_wda_bundle_id(udid) is not None)

    def find_wda_bundle_id(self, udid: str, use_tunnel: bool = False) -> str:
        """Discover installed WebDriverAgentRunner bundle ID on the device (cached)."""
        if udid in self._wda_bundle_cache:
            return self._wda_bundle_cache[udid]
        return (
            self._query_wda_bundle_id(udid, use_tunnel=use_tunnel)
            or "com.facebook.WebDriverAgentRunner.xctrunner.6SZFS7K342"
        )

    def find_wda_ipa(self) -> Optional[Path]:
        """Locate an unsigned/pre-built WebDriverAgent IPA for one-click signing & installation."""
        root = Path(__file__).resolve().parents[3]
        candidates = [
            Path.home() / "Downloads" / "WebDriverAgentRunner-Runner.ipa",
            root / "WebDriverAgentRunner-Runner.ipa",
            root / "WebDriverAgentRunner-Runner-ipa.zip",
            root / "tools" / "out" / "WDA-zsign.ipa",
        ]
        for p in candidates:
            if p.is_file():
                return p
        return None

    def install_wda(
        self, udid: str, ipa_path: Path, interactive_relogin: bool = False
    ) -> tuple[bool, str]:
        """Sign and install WebDriverAgent IPA onto the target USB device via install_wda_docker.sh."""
        script = Path(__file__).resolve().parents[3] / "tools" / "install_wda_docker.sh"
        if not script.is_file():
            return (False, f"找不到安裝腳本：{script}")
        if interactive_relogin and shutil.which("gnome-terminal"):
            cmd_str = (
                f"FORCE_RELOGIN=1 '{script}' '{ipa_path}' '{udid}'; "
                "rc=$?; echo ''; echo '處理完成，按 Enter 關閉視窗...'; read; exit $rc"
            )
            proc = subprocess.run(
                ["gnome-terminal", "--wait", "--", "bash", "-c", cmd_str],
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
            )
            output = (proc.stdout + "\n" + proc.stderr).strip()
        else:
            proc = subprocess.run(
                [str(script), str(ipa_path), udid],
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
            output = (proc.stdout + "\n" + proc.stderr).strip()
        if proc.returncode == 0:
            try:
                stamp = Path(__file__).resolve().parents[3] / "tools" / "out" / f".signed_{udid}"
                stamp.parent.mkdir(parents=True, exist_ok=True)
                stamp.touch()
            except Exception:  # noqa: BLE001
                pass
        return (proc.returncode == 0, output)

    def _ensure_developer_image_mounted(self, udid: str) -> None:
        """Mount iOS DeveloperDiskImage via tunnel if not yet mounted."""
        mounter = subprocess.run(
            build_pmd3_cmd("mounter", "list", "--tunnel", udid),
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        if mounter.stdout.strip() == "[]":
            subprocess.run(
                build_pmd3_cmd("mounter", "auto-mount", "--tunnel", udid),
                capture_output=True,
                timeout=35,
                check=False,
            )

    def prepare_usb_device(
        self,
        udid: str,
        is_ios17_plus: bool = True,
        on_progress: Optional[Callable[[int, str], None]] = None,
    ) -> None:
        """Ensure USB device is paired, Wi-Fi connections enabled, and DeveloperDiskImage mounted."""
        self.record_usb_device(udid)
        if on_progress:
            on_progress(15, "確認 USB 信任配對與 Wi-Fi 權限...")
        subprocess.run(
            build_pmd3_cmd("lockdown", "pair", "--udid", udid),
            capture_output=True,
            timeout=15,
            check=False,
        )
        subprocess.run(
            build_pmd3_cmd("lockdown", "wifi-connections", "on", "--udid", udid),
            capture_output=True,
            timeout=8,
            check=False,
        )
        if is_ios17_plus and self._wait_usb_tunnel(udid, timeout_s=5.0):
            if on_progress:
                on_progress(35, "檢查並掛載開發者映像檔...")
            self._ensure_developer_image_mounted(udid)

    def discover_wifi_devices(self, trusted_only: bool = True) -> list[tuple[str, str]]:
        """Query local tunneld for Wi-Fi/mobdev2 devices, filtered to trusted USB-paired UDIDs."""
        try:
            resp = requests.get("http://127.0.0.1:49151/", timeout=1.0)
            data = resp.json()
        except Exception:  # noqa: BLE001
            return []
        trusted = self.get_trusted_udids() if trusted_only else None
        found: list[tuple[str, str]] = []
        seen: set[str] = set()
        for udid, entries in data.items():
            if trusted is not None and udid not in trusted:
                continue
            for entry in entries:
                iface = str(entry.get("interface", ""))
                m = re.search(r"(\d+\.\d+\.\d+\.\d+)$", iface)
                if m and udid not in seen:
                    seen.add(udid)
                    found.append((udid, m.group(1)))
        return found

    def discover_wifi_device(self) -> Optional[tuple[str, str]]:
        """Query local tunneld for the first Wi-Fi/mobdev2 paired device, returning (udid, ip)."""
        devs = self.discover_wifi_devices()
        return devs[0] if devs else None

    def ensure_wifi_wda_running(
        self,
        udid: str,
        ip: str,
        timeout_s: float = 20.0,
        force_restart: bool = False,
        on_progress: Optional[Callable[[int, str], None]] = None,
    ) -> bool:
        """Ensure WDA xcuitest is running over Wi-Fi tunnel and reachable at ip:wda_port."""
        if not force_restart and self.is_wda_ready(host=ip):
            if on_progress:
                on_progress(85, "WDA 已在執行中，準備建立串流...")
            return True
        if on_progress:
            on_progress(25, f"檢查裝置 {ip} 開發者映像檔...")
        self.stop_wda()
        if force_restart:
            time.sleep(0.5)
        self._ensure_developer_image_mounted(udid)
        if on_progress:
            on_progress(50, "正在透過 Wi-Fi 喚醒手機端 WDA...")
        bundle_id = self.find_wda_bundle_id(udid, use_tunnel=True)
        cmd = build_pmd3_cmd("developer", "dvt", "xcuitest", "--tunnel", udid, bundle_id)
        self._wda_proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.is_wda_ready(host=ip):
                if on_progress:
                    on_progress(85, "WDA 已就緒，正在建立畫面串流...")
                return True
            if self._wda_proc.poll() is not None:
                return False
            elapsed = timeout_s - max(0.0, deadline - time.monotonic())
            if on_progress:
                pct = min(82, 52 + int((elapsed / max(1.0, timeout_s)) * 30))
                on_progress(pct, "等待手機端 WDA 回應中...")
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
        self,
        device: ConnectedDevice,
        timeout_s: float = 15.0,
        force_restart: bool = False,
        on_progress: Optional[Callable[[int, str], None]] = None,
    ) -> bool:
        """Ensure port forwarding and WDA xcuitest are running (handles USB replug)."""
        if on_progress:
            on_progress(45, "建立 USB 埠轉發通道...")
        self.start_port_forward(device.udid)
        if not force_restart and self.is_wda_ready():
            if on_progress:
                on_progress(85, "WDA 已在執行中，準備建立串流...")
            return True

        self.stop_wda()
        if force_restart:
            time.sleep(0.5)
        if device.is_ios17_plus:
            if not self._wait_usb_tunnel(device.udid, timeout_s=5.0):
                return False
            self._ensure_developer_image_mounted(device.udid)

        if on_progress:
            on_progress(60, f"正在喚醒 {device.name} 的 WDA...")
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
                if on_progress:
                    on_progress(85, "WDA 已就緒，正在建立畫面串流...")
                return True
            if self._wda_proc.poll() is not None:
                return False
            elapsed = timeout_s - max(0.0, deadline - time.monotonic())
            if on_progress:
                pct = min(82, 62 + int((elapsed / max(1.0, timeout_s)) * 20))
                on_progress(pct, "等待手機端 WDA 回應中...")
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
