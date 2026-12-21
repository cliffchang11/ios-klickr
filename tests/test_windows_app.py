"""Behavioral simulation tests for Windows lightweight desktop app installer & launcher."""

from __future__ import annotations

from pathlib import Path
import subprocess
from typing import Any

from PIL import Image
import pytest

from ios_klickr import windows_app as wa
from test_windows_launcher import BatchSimulator


REPO_ROOT = Path(__file__).resolve().parents[1]
INSTALL_BAT = REPO_ROOT / "install_windows_app.bat"
UNINSTALL_BAT = REPO_ROOT / "uninstall_windows_app.bat"


class FakeProc:
    """Fake subprocess.Popen handle for testing tunneld lifecycle cleanup."""

    def __init__(self, *, refuse_terminate: bool = False) -> None:
        self.refuse_terminate = refuse_terminate
        self.terminated = False
        self.killed = False
        self.wait_calls: list[float | None] = []
        self._returncode: int | None = None

    def poll(self) -> int | None:
        return self._returncode

    def terminate(self) -> None:
        self.terminated = True
        if not self.refuse_terminate:
            self._returncode = 0

    def kill(self) -> None:
        self.killed = True
        self._returncode = -9

    def wait(self, timeout: float | None = None) -> int:
        self.wait_calls.append(timeout)
        if self.refuse_terminate and not self.killed:
            raise subprocess.TimeoutExpired(cmd="tunneld", timeout=timeout or 0)
        return self._returncode if self._returncode is not None else 0


def test_generate_ico_creates_valid_multi_size_windows_icon(tmp_path: Path) -> None:
    png = REPO_ROOT / "assets" / "ios_klickr.png"
    ico = tmp_path / "ios_klickr.ico"

    out = wa.generate_ico(png, ico)
    assert out == ico and ico.is_file() and ico.stat().st_size > 0

    with Image.open(ico) as img:
        assert img.format == "ICO"
        sizes = img.info.get("sizes", set())
        assert (16, 16) in sizes and (32, 32) in sizes and (256, 256) in sizes


def test_set_lnk_runas_flag_sets_bit_at_offset_0x15(tmp_path: Path) -> None:
    lnk = tmp_path / "dummy.lnk"
    buf = bytearray(64)
    buf[0x15] = 0x01
    lnk.write_bytes(bytes(buf))

    wa.set_lnk_runas_flag(lnk)
    updated = lnk.read_bytes()
    assert updated[0x15] == 0x21


def test_install_shortcuts_generates_ico_and_builds_safe_ps_script(tmp_path: Path) -> None:
    # Prepare fake project tree with real PNG and fake .venv\Scripts\pythonw.exe
    assets_dir = tmp_path / "assets"
    assets_dir.mkdir()
    (assets_dir / "ios_klickr.png").write_bytes((REPO_ROOT / "assets" / "ios_klickr.png").read_bytes())
    venv_scripts = tmp_path / ".venv" / "Scripts"
    venv_scripts.mkdir(parents=True)
    pythonw = venv_scripts / "pythonw.exe"
    pythonw.write_bytes(b"MZ")

    captured_scripts: list[str] = []

    def fake_ps(script: str) -> subprocess.CompletedProcess[str]:
        captured_scripts.append(script)
        return subprocess.CompletedProcess(
            args=["powershell"],
            returncode=0,
            stdout="C:\\Users\\cliff\\Desktop\\iOS Klick'r.lnk\n"
            "C:\\Users\\cliff\\AppData\\Roaming\\Microsoft\\Windows\\Start Menu\\Programs\\iOS Klick'r.lnk\n",
            stderr="",
        )

    created = wa.install_shortcuts(project_root=tmp_path, ps_runner=fake_ps)
    assert len(created) == 2
    assert (assets_dir / "ios_klickr.ico").is_file()
    assert len(captured_scripts) == 1
    ps = captured_scripts[0]
    assert "[Environment]::GetFolderPath('Desktop')" in ps
    assert "[Environment]::GetFolderPath('Programs')" in ps
    assert "iOS Klick''r.lnk" in ps  # PowerShell escaped apostrophe
    assert str(pythonw) in ps
    assert "-m ios_klickr.windows_app launch" in ps
    assert "$bytes[0x15] = $bytes[0x15] -bor 0x20" in ps


def test_uninstall_shortcuts_removes_desktop_and_start_menu() -> None:
    captured: list[str] = []

    def fake_ps(script: str) -> subprocess.CompletedProcess[str]:
        captured.append(script)
        return subprocess.CompletedProcess(
            args=["powershell"],
            returncode=0,
            stdout="REMOVED: C:\\Users\\cliff\\Desktop\\iOS Klick'r.lnk\n",
            stderr="",
        )

    removed = wa.uninstall_shortcuts(ps_runner=fake_ps)
    assert removed == ["REMOVED: C:\\Users\\cliff\\Desktop\\iOS Klick'r.lnk"]
    assert "Remove-Item -LiteralPath $lnkPath -Force" in captured[0]


def test_launch_non_admin_triggers_uac_or_shows_error(tmp_path: Path) -> None:
    relaunched: list[Path] = []
    errors: list[tuple[str, str]] = []

    deps_ok = wa.LauncherDeps(
        is_admin=lambda: False,
        relaunch_admin=lambda root: (relaunched.append(root) or True),
        show_error=lambda t, m: errors.append((t, m)),
        run_gui=lambda: pytest.fail("GUI must not launch before elevation"),
    )
    assert wa.launch_gui_with_tunneld(tmp_path, deps=deps_ok) == 0
    assert relaunched == [tmp_path.resolve()]
    assert not errors

    deps_cancel = wa.LauncherDeps(
        is_admin=lambda: False,
        relaunch_admin=lambda root: False,
        show_error=lambda t, m: errors.append((t, m)),
        run_gui=lambda: pytest.fail("GUI must not launch when UAC cancelled"),
    )
    assert wa.launch_gui_with_tunneld(tmp_path, deps=deps_cancel) == 1
    assert len(errors) == 1 and "Administrator privileges" in errors[0][1]


def test_launch_starts_tunneld_and_stops_it_when_gui_closes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    fake_proc = FakeProc()
    popen_calls: list[tuple[list[str], dict[str, Any]]] = []
    ready_checks = {"n": 0}
    gui_ran = {"flag": False}

    def fake_ready() -> bool:
        ready_checks["n"] += 1
        # Not running initially (1st call), becomes ready on 2nd poll
        return ready_checks["n"] >= 2

    def fake_popen(cmd: list[str], **kwargs: Any) -> FakeProc:
        popen_calls.append((cmd, kwargs))
        return fake_proc

    def fake_gui() -> int:
        gui_ran["flag"] = True
        assert fake_proc.poll() is None, "tunneld must stay running while GUI is open"
        return 0

    now = {"t": 0.0}
    deps = wa.LauncherDeps(
        is_admin=lambda: True,
        tunneld_ready=fake_ready,
        popen=fake_popen,
        run_gui=fake_gui,
        sleep=lambda dt: now.__setitem__("t", now["t"] + dt),
        clock=lambda: now["t"],
    )

    rc = wa.launch_gui_with_tunneld(tmp_path, deps=deps)
    assert rc == 0
    assert gui_ran["flag"] is True
    assert len(popen_calls) == 1
    assert popen_calls[0][0][-4:] == ["-m", "pymobiledevice3", "remote", "tunneld"]
    assert fake_proc.terminated is True
    assert fake_proc.killed is False


def test_launch_escalates_to_kill_if_tunneld_refuses_terminate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    stubborn_proc = FakeProc(refuse_terminate=True)
    calls = {"n": 0}

    def fake_ready() -> bool:
        calls["n"] += 1
        return calls["n"] >= 2

    deps = wa.LauncherDeps(
        is_admin=lambda: True,
        tunneld_ready=fake_ready,
        popen=lambda cmd, **kw: stubborn_proc,
        run_gui=lambda: 0,
        sleep=lambda dt: None,
    )
    assert wa.launch_gui_with_tunneld(tmp_path, deps=deps) == 0
    assert stubborn_proc.terminated is True
    assert stubborn_proc.killed is True


def test_launch_does_not_kill_preexisting_external_tunneld(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    popen_called = {"n": 0}

    deps = wa.LauncherDeps(
        is_admin=lambda: True,
        tunneld_ready=lambda: True,  # Already running externally
        popen=lambda cmd, **kw: popen_called.__setitem__("n", popen_called["n"] + 1),
        run_gui=lambda: 0,
    )
    assert wa.launch_gui_with_tunneld(tmp_path, deps=deps) == 0
    assert popen_called["n"] == 0


def test_launch_gui_exception_logs_shows_dialog_and_cleans_up_tunneld(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    fake_proc = FakeProc()
    dialogs: list[tuple[str, str]] = []
    calls = {"n": 0}

    def fake_ready() -> bool:
        calls["n"] += 1
        return calls["n"] >= 2

    def crashing_gui() -> int:
        raise RuntimeError("Qt init boom")

    deps = wa.LauncherDeps(
        is_admin=lambda: True,
        tunneld_ready=fake_ready,
        popen=lambda cmd, **kw: fake_proc,
        run_gui=crashing_gui,
        show_error=lambda title, msg: dialogs.append((title, msg)),
        sleep=lambda dt: None,
    )
    assert wa.launch_gui_with_tunneld(tmp_path, deps=deps) == 1
    assert fake_proc.terminated is True
    assert len(dialogs) == 1 and "Qt init boom" in dialogs[0][1]
    log_file = wa.get_log_path(tmp_path)
    assert log_file.is_file() and "Qt init boom" in log_file.read_text(encoding="utf-8")


@pytest.mark.parametrize("bat_path", [INSTALL_BAT, UNINSTALL_BAT])
def test_install_uninstall_bats_are_pure_ascii_crlf(bat_path: Path) -> None:
    raw = bat_path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert all(b < 128 for b in raw), f"{bat_path.name} must be pure ASCII"
    crlf = raw.count(b"\r\n")
    lf = raw.count(b"\n")
    assert crlf > 0 and crlf == lf, f"{bat_path.name} must be 100% CRLF"


def test_install_bat_reuses_existing_venv_and_installs_shortcuts() -> None:
    sim = BatchSimulator(
        script_path=r"C:\Users\cliff\Downloads\ios-klickr-main (1)\install_windows_app.bat",
        existing_files={"pyproject.toml", r".venv\Scripts\python.exe"},
    )
    res = sim.run(INSTALL_BAT.read_text(encoding="ascii"))
    assert res.exit_code == 0
    assert res.paused
    assert not any("-m venv .venv" in c for c in res.commands)
    assert not any("pip install" in c for c in res.commands)
    assert r'".venv\Scripts\python.exe" -m ios_klickr.windows_app install' in res.commands


def test_install_bat_bootstraps_venv_when_missing() -> None:
    def handler(cmd: str, env: dict[str, str], files: set[str]) -> int:
        if cmd == "python -m venv .venv":
            files.add(r".venv\Scripts\python.exe")
            return 0
        if cmd.startswith(r'".venv\Scripts\python.exe" -c "import ios_klickr.windows_app'):
            return 1
        return 0

    sim = BatchSimulator(
        existing_files={"pyproject.toml"},
        command_handler=handler,
    )
    res = sim.run(INSTALL_BAT.read_text(encoding="ascii"))
    assert res.exit_code == 0
    assert "python -m venv .venv" in res.commands
    assert r'".venv\Scripts\python.exe" -m pip install -e .' in res.commands
    assert r'".venv\Scripts\python.exe" -m ios_klickr.windows_app install' in res.commands


def test_uninstall_bat_fallback_powershell_when_venv_absent() -> None:
    sim = BatchSimulator(existing_files=set())
    res = sim.run(UNINSTALL_BAT.read_text(encoding="ascii"))
    assert res.exit_code == 0
    assert res.paused
    assert any(c.startswith("powershell ") and "Remove-Item" in c for c in res.commands)


def test_uninstall_bat_uses_python_when_venv_present() -> None:
    sim = BatchSimulator(existing_files={r".venv\Scripts\python.exe"})
    res = sim.run(UNINSTALL_BAT.read_text(encoding="ascii"))
    assert res.exit_code == 0
    assert res.paused
    assert r'".venv\Scripts\python.exe" -m ios_klickr.windows_app uninstall' in res.commands
    assert not any(c.startswith("powershell ") for c in res.commands)


def test_repo_brand_assets_are_transparent_dark_orange_png_and_multi_size_ico() -> None:
    import numpy as np

    png_path = REPO_ROOT / "assets" / "ios_klickr.png"
    ico_path = REPO_ROOT / "assets" / "ios_klickr.ico"
    assert png_path.is_file() and ico_path.is_file()

    with Image.open(png_path) as png:
        assert png.format == "PNG"
        assert png.size == (256, 256)
        assert png.mode == "RGBA"
        arr = np.array(png)
        # All 4 outer corners must be fully transparent (clean rounded-square alpha)
        for y, x in [(0, 0), (0, 255), (255, 0), (255, 255)]:
            assert int(arr[y, x, 3]) == 0
        # Verify prominent warm orange pixels exist in the icon (R > 180 and R - B > 60)
        orange_mask = (arr[:, :, 3] > 200) & (arr[:, :, 0] > 180) & (
            arr[:, :, 0].astype(int) - arr[:, :, 2].astype(int) > 60
        )
        assert int(orange_mask.sum()) > 3000

    with Image.open(ico_path) as ico:
        assert ico.format == "ICO"
        sizes = ico.info.get("sizes", set())
        for expected in [(16, 16), (24, 24), (32, 32), (48, 48), (256, 256)]:
            assert expected in sizes


def test_app_icon_resolution_and_win32_taskbar_icon_hooks(tmp_path: Path) -> None:
    from ios_klickr import app as app_mod

    assets = tmp_path / "assets"
    assets.mkdir()
    png = assets / "ios_klickr.png"
    ico = assets / "ios_klickr.ico"
    png.write_bytes((REPO_ROOT / "assets" / "ios_klickr.png").read_bytes())
    ico.write_bytes((REPO_ROOT / "assets" / "ios_klickr.ico").read_bytes())

    # Windows prefers .ico for Qt & Win32; Linux prefers .png for Qt
    qt_win, ico_win = app_mod.resolve_app_icon_paths(tmp_path, platform="win32")
    assert qt_win == ico and ico_win == ico

    qt_lin, ico_lin = app_mod.resolve_app_icon_paths(tmp_path, platform="linux")
    assert qt_lin == png and ico_lin == ico

    # Verify SetCurrentProcessExplicitAppUserModelID behavior
    captured_ids: list[str] = []

    class FakeShell32:
        def SetCurrentProcessExplicitAppUserModelID(self, app_id: str) -> int:
            captured_ids.append(app_id)
            return 0

    assert app_mod.set_windows_app_id(platform="linux", shell32=FakeShell32()) is False
    assert captured_ids == []
    assert app_mod.set_windows_app_id(platform="win32", shell32=FakeShell32()) is True
    assert captured_ids == [app_mod.APP_USER_MODEL_ID]

    # Verify Win32 LoadImageW + SendMessageW(WM_SETICON, ICON_BIG / ICON_SMALL)
    load_calls: list[tuple[str, int, int, int]] = []
    msg_calls: list[tuple[int, int, int, int]] = []

    class FakeUser32:
        def GetSystemMetrics(self, idx: int) -> int:
            return {11: 48, 12: 48, 49: 16, 50: 16}.get(idx, 32)

        def LoadImageW(self, hinst: Any, name: str, img_type: int, w: int, h: int, flags: int) -> int:
            load_calls.append((name, img_type, w, h))
            return 0x1000 + w

        def SendMessageW(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            msg_calls.append((hwnd, msg, wparam, lparam))
            return 0

    big_h, small_h = app_mod.apply_win32_window_icon(
        0xCAFE, ico, platform="win32", user32=FakeUser32()
    )
    assert (big_h, small_h) == (0x1000 + 48, 0x1000 + 16)
    assert load_calls == [
        (str(ico), app_mod.IMAGE_ICON, 48, 48),
        (str(ico), app_mod.IMAGE_ICON, 16, 16),
    ]
    assert msg_calls == [
        (0xCAFE, app_mod.WM_SETICON, app_mod.ICON_BIG, 0x1000 + 48),
        (0xCAFE, app_mod.WM_SETICON, app_mod.ICON_SMALL, 0x1000 + 16),
    ]

