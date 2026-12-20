"""Behavioral simulation and format contract tests for start_windows.bat."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Callable


REPO_ROOT = Path(__file__).resolve().parents[1]
BAT_PATH = REPO_ROOT / "start_windows.bat"
GITATTRIBUTES_PATH = REPO_ROOT / ".gitattributes"


@dataclass
class SimResult:
    exit_code: int
    commands: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    paused: bool = False
    env: dict[str, str] = field(default_factory=dict)


class BatchSimulator:
    """Behavioral simulator for cmd.exe batch execution of start_windows.bat."""

    def __init__(
        self,
        *,
        script_path: str = r"C:\Users\cliff\Downloads\ios-klickr-main (1)\start_windows.bat",
        existing_files: set[str] | None = None,
        command_handler: Callable[[str, dict[str, str], set[str]], int] | None = None,
    ) -> None:
        self.script_path = script_path
        self.script_dir = script_path.rsplit("\\", 1)[0] + "\\"
        self.existing_files = set(existing_files or set())
        self.command_handler = command_handler or (lambda cmd, env, files: 0)

    def _expand(self, text: str, env: dict[str, str], errorlevel: int) -> str:
        out = text.replace("%~dp0", self.script_dir)
        out = out.replace("%~f0", self.script_path)
        out = out.replace("%cd%", self.script_dir.rstrip("\\"))
        out = out.replace("%errorlevel%", str(errorlevel))
        for k, v in env.items():
            out = out.replace(f"%{k}%", v)
        return out

    def _parse_block(self, lines: list[str], idx: int) -> tuple[list[str], int]:
        body: list[str] = []
        depth = 1
        i = idx + 1
        while i < len(lines):
            raw = lines[i].strip()
            if raw.endswith("(") and not raw.upper().startswith("REM ") and not raw.upper().startswith("ECHO "):
                depth += 1
                body.append(lines[i])
            elif raw == ")":
                depth -= 1
                if depth == 0:
                    return body, i + 1
                body.append(lines[i])
            else:
                body.append(lines[i])
            i += 1
        raise AssertionError(f"Unclosed '(' block starting at line {idx + 1}")

    def _eval_condition(self, cond: str, env: dict[str, str], errorlevel: int) -> bool:
        c = cond.strip()
        neg = False
        if c.lower().startswith("not "):
            neg = True
            c = c[4:].strip()
        if c.lower().startswith("errorlevel "):
            threshold = int(c.split()[1])
            val = errorlevel >= threshold
        elif c.lower().startswith("exist "):
            target = c[6:].strip().strip('"')
            val = target in self.existing_files
        elif c.lower().startswith("defined "):
            var = c[8:].strip()
            val = bool(env.get(var))
        else:
            raise AssertionError(f"Unsupported IF condition in batch: {cond}")
        return (not val) if neg else val

    def _exec_lines(
        self, lines: list[str], res: SimResult, errorlevel: int
    ) -> tuple[int | None, int]:
        i = 0
        while i < len(lines):
            raw = lines[i].strip()
            if not raw or raw.upper().startswith("REM ") or raw.startswith(":") or raw.lower() in {
                "@echo off",
                "setlocal enableextensions",
            }:
                i += 1
                continue

            if raw.lower().startswith("if ") and raw.endswith("("):
                cond = raw[3:-1].strip()
                block, next_i = self._parse_block(lines, i)
                # cmd.exe expands %vars% in an IF block before executing the block
                expanded_block = [self._expand(ln, res.env, errorlevel) for ln in block]
                if self._eval_condition(cond, res.env, errorlevel):
                    exited, errorlevel = self._exec_lines(expanded_block, res, errorlevel)
                    if isinstance(exited, tuple) and exited[0] == "GOTO":
                        target = f":{exited[1]}"
                        for j, ln in enumerate(lines):
                            if ln.strip().lower() == target:
                                i = j + 1
                                break
                        else:
                            return exited, errorlevel
                        continue
                    if exited is not None:
                        return exited, errorlevel
                i = next_i
                continue

            line = self._expand(raw, res.env, errorlevel)
            low = line.lower()

            goto_match = re.match(r"^if\s+(.+?)\s+goto\s+:?(\w+)$", line, flags=re.IGNORECASE)
            if goto_match:
                if self._eval_condition(goto_match.group(1), res.env, errorlevel):
                    return ("GOTO", goto_match.group(2).lower()), errorlevel
                i += 1
                continue

            if low.startswith("cd /d "):
                res.commands.append(line)
                i += 1
                continue

            if low.startswith("set "):
                expr = line[4:].strip()
                if expr.startswith('"') and expr.endswith('"'):
                    expr = expr[1:-1]
                k, _, v = expr.partition("=")
                res.env[k] = v
                i += 1
                continue

            if low == "echo." or low.startswith("echo "):
                res.outputs.append("" if low == "echo." else line[5:])
                i += 1
                continue

            if low == "pause":
                res.paused = True
                res.commands.append("pause")
                i += 1
                continue

            if low.startswith("exit /b"):
                parts = line.split()
                code = int(parts[2]) if len(parts) >= 3 else 0
                return code, code

            # Strip trailing redirections for command inspection
            clean_cmd = re.sub(r"\s*>nul(?:\s+2>&1)?\s*$", "", line, flags=re.IGNORECASE).strip()
            res.commands.append(clean_cmd)
            errorlevel = self.command_handler(clean_cmd, res.env, self.existing_files)
            i += 1

        return None, errorlevel

    def run(self, script_text: str) -> SimResult:
        lines = script_text.splitlines()
        res = SimResult(exit_code=0)
        exited, errorlevel = self._exec_lines(lines, res, 0)
        res.exit_code = exited if exited is not None else errorlevel
        return res


def test_bat_encoding_crlf_and_gitattributes() -> None:
    raw = BAT_PATH.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), "start_windows.bat must not contain UTF-8 BOM"
    assert all(b < 128 for b in raw), "start_windows.bat must be pure ASCII to avoid cmd.exe UTF-8 parse bugs"
    crlf_count = raw.count(b"\r\n")
    lf_count = raw.count(b"\n")
    assert crlf_count > 0 and crlf_count == lf_count, (
        f"Expected 100% CRLF line endings, got CRLF={crlf_count}, LF={lf_count}"
    )
    text = raw.decode("ascii")
    assert "chcp 65001" not in text.lower(), "Avoid chcp 65001 in batch file"

    attrs = GITATTRIBUTES_PATH.read_text(encoding="utf-8")
    assert "*.bat text eol=crlf" in attrs


def test_bat_parentheses_safety_inside_if_blocks() -> None:
    """Verify no unescaped ')' exists on echo lines inside IF (...) blocks."""
    lines = BAT_PATH.read_text(encoding="ascii").splitlines()
    depth = 0
    for lineno, raw in enumerate(lines, start=1):
        s = raw.strip()
        if s.lower().startswith("if ") and s.endswith("("):
            depth += 1
            continue
        if s == ")":
            depth -= 1
            assert depth >= 0, f"Unexpected ')' on line {lineno}"
            continue
        if depth > 0 and s.lower().startswith("echo "):
            # Remove properly escaped ^( and ^)
            cleaned = s.replace("^(", "").replace("^)", "")
            assert "(" not in cleaned and ")" not in cleaned, (
                f"Unescaped parenthesis inside IF block on line {lineno}: {s}"
            )
    assert depth == 0, "Unbalanced IF (...) blocks in start_windows.bat"


def test_non_admin_triggers_uac_with_safe_path_env() -> None:
    script_with_parens = r"C:\Users\Cliff Chang\Downloads\ios-klickr-main (1)\start_windows.bat"

    def handler(cmd: str, env: dict[str, str], files: set[str]) -> int:
        if cmd == "net session":
            return 1
        if cmd.startswith("powershell "):
            assert env.get("SCRIPT_PATH") == script_with_parens
            assert "$env:SCRIPT_PATH" in cmd and "-Verb RunAs" in cmd
            return 0
        raise AssertionError(f"Unexpected command after UAC launch: {cmd}")

    sim = BatchSimulator(script_path=script_with_parens, command_handler=handler)
    res = sim.run(BAT_PATH.read_text(encoding="ascii"))
    assert res.exit_code == 0
    assert not res.paused
    assert any(c.startswith("powershell ") for c in res.commands)


def test_non_admin_uac_cancelled_pauses_and_fails() -> None:
    def handler(cmd: str, env: dict[str, str], files: set[str]) -> int:
        if cmd in {"net session"} or cmd.startswith("powershell "):
            return 1
        return 0

    sim = BatchSimulator(command_handler=handler)
    res = sim.run(BAT_PATH.read_text(encoding="ascii"))
    assert res.exit_code == 1
    assert res.paused
    assert any("Administrator elevation was cancelled" in line for line in res.outputs)


def test_mode_b_packaged_exe_launch() -> None:
    sim = BatchSimulator(existing_files={"iOS-Klickr.exe"})
    res = sim.run(BAT_PATH.read_text(encoding="ascii"))
    assert res.exit_code == 0
    assert not res.paused
    assert any('--pmd3 remote tunneld' in c and 'iOS-Klickr.exe' in c for c in res.commands)
    assert any(c == 'start "" "iOS-Klickr.exe"' for c in res.commands)
    assert not any("venv" in c for c in res.commands)


def test_mode_a_missing_pyproject_pauses_and_errors() -> None:
    sim = BatchSimulator(existing_files=set())
    res = sim.run(BAT_PATH.read_text(encoding="ascii"))
    assert res.exit_code == 1
    assert res.paused
    assert any("pyproject.toml not found" in line for line in res.outputs)


def test_mode_a_missing_python_pauses_and_errors() -> None:
    def handler(cmd: str, env: dict[str, str], files: set[str]) -> int:
        if cmd.startswith("python -c ") or cmd.startswith("py -3 -c "):
            return 1
        return 0

    sim = BatchSimulator(existing_files={"pyproject.toml"}, command_handler=handler)
    res = sim.run(BAT_PATH.read_text(encoding="ascii"))
    assert res.exit_code == 1
    assert res.paused
    assert any("Python 3.10+ was not found" in line for line in res.outputs)


def test_mode_a_first_run_fallback_to_py_launcher_and_bootstrap_venv() -> None:
    def handler(cmd: str, env: dict[str, str], files: set[str]) -> int:
        if cmd.startswith("python -c "):
            return 1  # Simulate Windows Store stub / missing python on PATH
        if cmd.startswith("py -3 -c "):
            return 0
        if cmd == "py -3 -m venv .venv":
            files.add(r".venv\Scripts\python.exe")
            return 0
        if cmd.startswith(r'".venv\Scripts\python.exe" -c "import ios_klickr'):
            return 1  # Fresh venv does not have packages yet
        return 0

    sim = BatchSimulator(existing_files={"pyproject.toml"}, command_handler=handler)
    res = sim.run(BAT_PATH.read_text(encoding="ascii"))
    assert res.exit_code == 0
    assert not res.paused
    assert "py -3 -m venv .venv" in res.commands
    assert r'".venv\Scripts\python.exe" -m pip install -e .' in res.commands
    assert any("-m pymobiledevice3 remote tunneld" in c for c in res.commands)
    assert r'".venv\Scripts\python.exe" -m ios_klickr.app' in res.commands


def test_mode_a_self_heals_incomplete_venv() -> None:
    def handler(cmd: str, env: dict[str, str], files: set[str]) -> int:
        if cmd.startswith(r'".venv\Scripts\python.exe" -c "import ios_klickr'):
            return 1  # Existing venv missing deps
        return 0

    sim = BatchSimulator(
        existing_files={"pyproject.toml", r".venv\Scripts\python.exe"},
        command_handler=handler,
    )
    res = sim.run(BAT_PATH.read_text(encoding="ascii"))
    assert res.exit_code == 0
    assert not any("-m venv .venv" in c for c in res.commands)
    assert r'".venv\Scripts\python.exe" -m pip install -e .' in res.commands
    assert r'".venv\Scripts\python.exe" -m ios_klickr.app' in res.commands


def test_mode_a_ready_venv_fast_start_and_gui_crash_pause() -> None:
    def handler(cmd: str, env: dict[str, str], files: set[str]) -> int:
        if cmd == r'".venv\Scripts\python.exe" -m ios_klickr.app':
            return 2
        return 0

    sim = BatchSimulator(
        existing_files={"pyproject.toml", r".venv\Scripts\python.exe"},
        command_handler=handler,
    )
    res = sim.run(BAT_PATH.read_text(encoding="ascii"))
    assert res.exit_code == 2
    assert res.paused
    assert not any("pip install" in c for c in res.commands)
    assert any("-m pymobiledevice3 remote tunneld" in c for c in res.commands)
