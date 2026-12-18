"""Klick'r-compatible event evaluation and action execution engine."""

from __future__ import annotations

from dataclasses import dataclass, field
import random
import threading
import time
from typing import Callable, Optional

import cv2
import numpy as np

from ..device.base import DeviceDriver
from ..models import Action, ConditionOperator, Event, Scenario
from .matcher import ImageMatcher, MatchResult


MHN_BUNDLE_ID = "com.nianticlabs.monsterhunter"


@dataclass
class ExecutorConfig:
    """Runtime configuration for ScenarioExecutor."""

    scan_interval_ms: int = 160
    jitter_px: int = 4
    jitter_duration_pct: float = 0.12
    exact_margin_px: int = 8
    max_detect_dim: int = 960
    allowed_bundle_id: Optional[str] = MHN_BUNDLE_ID
    top_safe_zone_ratio: float = 0.12


@dataclass
class StepReport:
    """Diagnostic snapshot produced for each frame evaluation."""

    frame_index: int
    triggered_events: list[str] = field(default_factory=list)
    match_results: list[MatchResult] = field(default_factory=list)
    logs: list[str] = field(default_factory=list)


class ScenarioExecutor:
    """Evaluates Scenario events against live frames and executes actions on DeviceDriver."""

    def __init__(
        self,
        scenario: Scenario,
        device: DeviceDriver,
        config: Optional[ExecutorConfig] = None,
        clock: Callable[[], float] = time.monotonic,
        sleep_fn: Optional[Callable[[float], None]] = None,
        rng: Optional[random.Random] = None,
    ) -> None:
        self.scenario = scenario
        self.device = device
        self.config = config or ExecutorConfig()
        cv2.setNumThreads(2)
        self.matcher = ImageMatcher(
            exact_margin_px=self.config.exact_margin_px,
            max_detect_dim=self.config.max_detect_dim,
        )
        self._clock = clock
        self._stop_event = threading.Event()
        self._sleep_fn = sleep_fn or self._interruptible_sleep
        self._rng = rng or random.Random()

        self._enabled_map: dict[int, bool] = {}
        self._last_triggered_at: dict[int, float] = {}
        self._frame_index = 0
        self._guard_paused_reason: Optional[str] = None
        self.reset_state()

    def reset_state(self) -> None:
        """Reset runtime event enabled states and cooldown timers."""
        self._enabled_map = {e.id: e.enabled_on_start for e in self.scenario.events}
        self._last_triggered_at.clear()
        self._frame_index = 0
        self._guard_paused_reason = None
        self.matcher.clear_cache()

    def _interruptible_sleep(self, seconds: float) -> None:
        if seconds > 0:
            self._stop_event.wait(seconds)

    def stop(self) -> None:
        """Signal the background execution loop to stop."""
        self._stop_event.set()

    def _jitter_point(self, x: int, y: int) -> tuple[int, int]:
        j = self.config.jitter_px
        if j <= 0:
            return (x, y)
        w, h = self.device.screen_size
        nx = max(0, min(w - 1, x + self._rng.randint(-j, j)))
        ny = max(0, min(h - 1, y + self._rng.randint(-j, j)))
        return (nx, ny)

    def _jitter_ms(self, ms: int) -> int:
        pct = self.config.jitter_duration_pct
        if pct <= 0 or ms <= 0:
            return ms
        factor = 1.0 + self._rng.uniform(-pct, pct)
        return max(1, int(round(ms * factor)))

    def step(self, frame: Optional[np.ndarray] = None) -> StepReport:
        """Capture one frame (if not provided), evaluate events by priority, and execute matches."""
        self._frame_index += 1
        report = StepReport(frame_index=self._frame_index)
        if self.config.allowed_bundle_id:
            active_id = self.device.active_app_bundle_id()
            if active_id != self.config.allowed_bundle_id:
                reason = (
                    "[防護] 無法確認前景 App，已暫停點擊等待切回 MHN"
                    if not active_id
                    else f"[防護] 目前前景為 {active_id}（非 MHN），已暫停點擊等待切回"
                )
                if self._guard_paused_reason != reason:
                    self._guard_paused_reason = reason
                    report.logs.append(reason)
                return report
            if self._guard_paused_reason is not None:
                self._guard_paused_reason = None
                report.logs.append("[防護] 已切回 MHN，恢復自動執行")

        img = frame if frame is not None else self.device.screenshot()
        orig_size = self.device.screen_size
        prepared = self.matcher.prepare_frame(
            img,
            orig_size=orig_size if orig_size != (0, 0) else None,
        )
        now_ms = self._clock() * 1000.0

        ordered_events = sorted(self.scenario.events, key=lambda e: e.priority)
        for ev in ordered_events:
            if self._stop_event.is_set():
                break
            if not self._enabled_map.get(ev.id, ev.enabled_on_start):
                continue
            if self._in_cooldown(ev, now_ms):
                continue

            results, fired = self._evaluate_event(img, ev, prepared)
            report.match_results.extend(results)
            if not fired:
                continue

            self._last_triggered_at[ev.id] = now_ms
            report.triggered_events.append(ev.name)
            report.logs.append(f"[觸發] 事件「{ev.name}」(id={ev.id})")
            self._execute_actions(ev, results, report)

            if not ev.keep_detecting:
                break

        return report

    def _in_cooldown(self, ev: Event, now_ms: float) -> bool:
        if ev.detection_cooldown_ms <= 0:
            return False
        last = self._last_triggered_at.get(ev.id)
        if last is None:
            return False
        return (now_ms - last) < ev.detection_cooldown_ms

    def _evaluate_event(
        self,
        frame: np.ndarray,
        ev: Event,
        prepared: Optional[tuple[np.ndarray, float, int, int]] = None,
    ) -> tuple[list[MatchResult], bool]:
        if not ev.conditions:
            return ([], False)
        results: list[MatchResult] = []
        for cond in ev.conditions:
            res = self.matcher.match(frame, cond, prepared=prepared)
            results.append(res)
            if ev.condition_operator == ConditionOperator.OR and res.satisfied:
                return (results, True)
            if ev.condition_operator == ConditionOperator.AND and not res.satisfied:
                return (results, False)

        fired = (
            all(r.satisfied for r in results)
            if ev.condition_operator == ConditionOperator.AND
            else any(r.satisfied for r in results)
        )
        return (results, fired)

    def _in_top_safe_zone(self, y: int) -> bool:
        ratio = self.config.top_safe_zone_ratio
        if ratio <= 0:
            return False
        _, h = self.device.screen_size
        if h <= 0:
            return False
        return y < int(round(h * ratio))

    def _execute_actions(
        self, ev: Event, results: list[MatchResult], report: Optional[StepReport] = None
    ) -> None:
        result_by_cond = {r.condition_id: r for r in results}
        for act in ev.actions:
            if self._stop_event.is_set():
                break
            self._execute_single_action(act, result_by_cond, report)
            self._apply_event_toggles(act)

    def _execute_single_action(
        self,
        act: Action,
        result_by_cond: dict[int, MatchResult],
        report: Optional[StepReport] = None,
    ) -> None:
        if act.type == "CLICK":
            target = self._resolve_click_target(act, result_by_cond)
            if target is None:
                return
            tx, ty = self._jitter_point(*target)
            if self._in_top_safe_zone(ty):
                if report is not None:
                    report.logs.append(f"[防護] 略過頂部通知安全區點擊 ({tx}, {ty})")
                return
            dur = self._jitter_ms(act.press_duration)
            self.device.tap(tx, ty, duration_ms=dur)
        elif act.type == "SWIPE":
            if None in (act.from_x, act.from_y, act.to_x, act.to_y):
                return
            fx, fy = self._jitter_point(act.from_x, act.from_y)  # type: ignore[arg-type]
            tx, ty = self._jitter_point(act.to_x, act.to_y)  # type: ignore[arg-type]
            if self._in_top_safe_zone(fy):
                if report is not None:
                    report.logs.append(
                        f"[防護] 略過頂部通知安全區滑動 ({fx}, {fy}) -> ({tx}, {ty})"
                    )
                return
            dur = self._jitter_ms(act.swipe_duration)
            self.device.swipe(fx, fy, tx, ty, duration_ms=dur)
        elif act.type == "PAUSE":
            dur_ms = self._jitter_ms(act.pause_duration)
            self._sleep_fn(dur_ms / 1000.0)

    def _resolve_click_target(
        self, act: Action, result_by_cond: dict[int, MatchResult]
    ) -> Optional[tuple[int, int]]:
        if act.click_position_type == "ON_DETECTED_CONDITION":
            if act.click_on_condition_id is not None:
                res = result_by_cond.get(act.click_on_condition_id)
                if res and res.matched_rect:
                    return res.matched_rect.center
            # Fallback to any matched condition in the event
            for res in result_by_cond.values():
                if res.matched_rect:
                    return res.matched_rect.center
            return None
        if act.x is not None and act.y is not None:
            return (act.x, act.y)
        return None

    def _apply_event_toggles(self, act: Action) -> None:
        for toggle in act.events_toggle:
            tid = toggle.target_event_id
            ttype = toggle.toggle_type.upper()
            if ttype == "ENABLE":
                self._enabled_map[tid] = True
            elif ttype == "DISABLE":
                self._enabled_map[tid] = False
            elif ttype == "TOGGLE":
                self._enabled_map[tid] = not self._enabled_map.get(tid, True)

    def run(
        self,
        max_steps: Optional[int] = None,
        on_step: Optional[Callable[[StepReport, np.ndarray], None]] = None,
        on_error: Optional[Callable[[Exception], None]] = None,
        on_recover: Optional[Callable[[], bool]] = None,
    ) -> None:
        """Run the continuous capture-match-act loop until stopped or max_steps reached."""
        self._stop_event.clear()
        steps = 0
        consecutive_errors = 0
        recover_attempts = 0
        while not self._stop_event.is_set():
            if max_steps is not None and steps >= max_steps:
                break
            try:
                frame = self.device.screenshot()
                report = self.step(frame)
                consecutive_errors = 0
                recover_attempts = 0
                steps += 1
                if on_step:
                    on_step(report, frame)
            except Exception as exc:  # noqa: BLE001
                consecutive_errors += 1
                if on_error:
                    on_error(exc)
                else:
                    raise
                err_msg = str(exc)
                needs_immediate_recover = ("Not authorized" in err_msg) or ("Code=41" in err_msg)
                if on_recover and (needs_immediate_recover or consecutive_errors >= 3):
                    recover_attempts += 1
                    self._sleep_fn(1.0 if needs_immediate_recover else 2.0)
                    if self._stop_event.is_set():
                        break
                    if on_recover():
                        consecutive_errors = 0
                        recover_attempts = 0
                        continue
                    if recover_attempts >= 3:
                        break
                self._sleep_fn(0.5)
                continue

            self._sleep_fn(self.config.scan_interval_ms / 1000.0)

