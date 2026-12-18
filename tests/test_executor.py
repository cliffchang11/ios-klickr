"""Behavioral simulation tests for ScenarioExecutor and real Klick'r script execution."""

from __future__ import annotations

from pathlib import Path
import random

import cv2
import numpy as np

from ios_klickr.engine.executor import ExecutorConfig, ScenarioExecutor
from ios_klickr.engine.mock_device import MockDevice
from ios_klickr.models import (
    Action,
    Condition,
    ConditionOperator,
    DetectionType,
    Event,
    Rect,
    Scenario,
)
from ios_klickr.script_loader import export_klickr_zip, load_klickr_zip


def _encode_png(img: np.ndarray) -> bytes:
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def _patch(seed: int, w: int = 36, h: int = 36) -> np.ndarray:
    return np.random.default_rng(seed).integers(0, 255, size=(h, w, 3), dtype=np.uint8)


def test_executor_priority_cooldown_and_on_detected_click() -> None:
    frame = np.zeros((500, 300, 3), dtype=np.uint8)
    p1 = _patch(1)
    p2 = _patch(2)
    frame[50:86, 40:76] = p1
    frame[200:236, 150:186] = p2

    ev_high = Event(
        id=1,
        scenario_id=1,
        name="HighPriority",
        priority=0,
        detection_cooldown_ms=1000,
        conditions=[
            Condition(
                id=11,
                event_id=1,
                name="c1",
                path="c1.png",
                area=Rect(40, 50, 76, 86),
                threshold=5,
                detection_type=DetectionType.EXACT,
                image_bytes=_encode_png(p1),
            )
        ],
        actions=[
            Action(
                id=101,
                event_id=1,
                name="click_c1",
                type="CLICK",
                click_position_type="ON_DETECTED_CONDITION",
                click_on_condition_id=11,
                press_duration=50,
            )
        ],
    )
    ev_low = Event(
        id=2,
        scenario_id=1,
        name="LowPriority",
        priority=1,
        conditions=[
            Condition(
                id=12,
                event_id=2,
                name="c2",
                path="c2.png",
                area=Rect(150, 200, 186, 236),
                threshold=5,
                detection_type=DetectionType.WHOLE_SCREEN,
                image_bytes=_encode_png(p2),
            )
        ],
        actions=[
            Action(
                id=102,
                event_id=2,
                name="swipe_up",
                type="SWIPE",
                from_x=150,
                from_y=400,
                to_x=150,
                to_y=150,
                swipe_duration=300,
            )
        ],
    )

    scenario = Scenario(id=1, name="Test", version=21, screen_width=300, screen_height=500, events=[ev_high, ev_low])
    dev = MockDevice(300, 500)
    dev.set_frame(frame)

    now = [10.0]
    executor = ScenarioExecutor(
        scenario,
        dev,
        config=ExecutorConfig(jitter_px=0, jitter_duration_pct=0.0),
        clock=lambda: now[0],
        sleep_fn=lambda _: None,
    )

    # Frame 1: HighPriority fires and stops scan (keep_detecting=False)
    r1 = executor.step()
    assert r1.triggered_events == ["HighPriority"]
    assert dev.actions[-1].kind == "tap"
    assert (dev.actions[-1].x, dev.actions[-1].y) == (58, 68)  # center of (40..76, 50..86)

    # Frame 2 (200ms later): HighPriority is in cooldown, so LowPriority fires
    now[0] = 10.2
    r2 = executor.step()
    assert r2.triggered_events == ["LowPriority"]
    assert dev.actions[-1].kind == "swipe"

    # Frame 3 (1200ms later): HighPriority cooldown expired -> fires again
    now[0] = 11.2
    r3 = executor.step()
    assert r3.triggered_events == ["HighPriority"]


def test_executor_and_or_and_humanized_jitter() -> None:
    frame = np.zeros((300, 300, 3), dtype=np.uint8)
    p1 = _patch(10)
    frame[20:56, 20:56] = p1

    ev_and = Event(
        id=1,
        scenario_id=1,
        name="NeedBoth",
        priority=0,
        condition_operator=ConditionOperator.AND,
        conditions=[
            Condition(1, 1, "c1", "c1.png", Rect(20, 20, 56, 56), threshold=5, image_bytes=_encode_png(p1)),
            Condition(2, 1, "c2", "c2.png", Rect(100, 100, 136, 136), threshold=5, image_bytes=_encode_png(_patch(99))),
        ],
        actions=[Action(1, 1, "tap", "CLICK", click_position_type="USER_SELECTED", x=150, y=150, press_duration=100)],
    )
    ev_or = Event(
        id=2,
        scenario_id=1,
        name="NeedAny",
        priority=1,
        condition_operator=ConditionOperator.OR,
        conditions=[
            Condition(3, 2, "c3", "c3.png", Rect(100, 100, 136, 136), threshold=5, image_bytes=_encode_png(_patch(99))),
            Condition(4, 2, "c4", "c4.png", Rect(20, 20, 56, 56), threshold=5, image_bytes=_encode_png(p1)),
        ],
        actions=[Action(2, 2, "tap", "CLICK", click_position_type="USER_SELECTED", x=150, y=150, press_duration=100)],
    )

    sc = Scenario(1, "Logic", 21, 300, 300, events=[ev_and, ev_or])
    dev = MockDevice(300, 300)
    dev.set_frame(frame)
    executor = ScenarioExecutor(
        sc,
        dev,
        config=ExecutorConfig(jitter_px=5, jitter_duration_pct=0.2),
        sleep_fn=lambda _: None,
        rng=random.Random(123),
    )

    rep = executor.step()
    assert rep.triggered_events == ["NeedAny"]
    act = dev.actions[0]
    assert 145 <= act.x <= 155
    assert 145 <= act.y <= 155
    assert 80 <= act.duration_ms <= 120


def test_real_zip_script_simulation_on_iphone_frame(tmp_path: Path) -> None:
    """End-to-end simulation: load Klick'r zip scaled to 1179x2556 and trigger an event."""
    patch = np.zeros((60, 60, 3), dtype=np.uint8)
    cv2.rectangle(patch, (5, 5), (55, 55), (40, 180, 240), -1)
    cv2.circle(patch, (30, 30), 15, (255, 255, 255), -1)
    raw_sc = Scenario(
        id=1,
        name="ZipSim",
        version=21,
        screen_width=1080,
        screen_height=2316,
        events=[
            Event(
                id=1,
                scenario_id=1,
                name="TapBtn",
                priority=0,
                conditions=[
                    Condition(
                        id=10,
                        event_id=1,
                        name="btn",
                        path="Condition_10.png",
                        area=Rect(100, 200, 160, 260),
                        threshold=10,
                        detection_type=DetectionType.EXACT,
                        image_bytes=_encode_png(patch),
                    )
                ],
                actions=[
                    Action(
                        id=20,
                        event_id=1,
                        name="click",
                        type="CLICK",
                        click_position_type="ON_DETECTED_CONDITION",
                        click_on_condition_id=10,
                    )
                ],
            )
        ],
    )
    zip_path = export_klickr_zip(raw_sc, tmp_path / "sim.zip")
    sc = load_klickr_zip(zip_path, target_screen_size=(1179, 2556))
    cond = sc.events[0].conditions[0]
    arr = np.frombuffer(cond.image_bytes, dtype=np.uint8)
    tpl = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    assert tpl is not None

    frame = np.zeros((2556, 1179, 3), dtype=np.uint8)
    th, tw = tpl.shape[:2]
    frame[cond.area.top : cond.area.top + th, cond.area.left : cond.area.left + tw] = tpl

    dev = MockDevice(1179, 2556)
    dev.set_frame(frame)
    executor = ScenarioExecutor(
        sc,
        dev,
        config=ExecutorConfig(jitter_px=0, jitter_duration_pct=0.0, top_safe_zone_ratio=0.0),
        sleep_fn=lambda _: None,
    )
    executor.run(max_steps=1)
    assert len(dev.actions) == 1


def test_executor_auto_recovers_after_transient_disconnect() -> None:
    sc = Scenario(id=1, name="Recover", version=21, screen_width=300, screen_height=300, events=[])
    dev = MockDevice(300, 300)
    calls = {"n": 0, "recovered": 0}
    orig_screenshot = dev.screenshot

    def flaky_screenshot():
        calls["n"] += 1
        if calls["n"] <= 3:
            raise RuntimeError("RemoteDisconnected")
        return orig_screenshot()

    dev.screenshot = flaky_screenshot  # type: ignore[method-assign]
    errors: list[str] = []
    steps_ok: list[int] = []

    def recover() -> bool:
        calls["recovered"] += 1
        return True

    executor = ScenarioExecutor(sc, dev, sleep_fn=lambda _: None)
    executor.run(
        max_steps=2,
        on_step=lambda rep, _: steps_ok.append(rep.frame_index),
        on_error=lambda exc: errors.append(str(exc)),
        on_recover=recover,
    )
    assert len(errors) == 3
    assert calls["recovered"] == 1
    assert len(steps_ok) == 2


def test_executor_recovers_immediately_on_code_41() -> None:
    sc = Scenario(id=1, name="Recover41", version=21, screen_width=300, screen_height=300, events=[])
    dev = MockDevice(300, 300)
    calls = {"n": 0, "recovered": 0}
    orig_screenshot = dev.screenshot

    def auth_lost_once():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError('XCTDaemonErrorDomain Code=41 "Not authorized for performing UI testing actions."')
        return orig_screenshot()

    dev.screenshot = auth_lost_once  # type: ignore[method-assign]
    steps_ok: list[int] = []

    def recover() -> bool:
        calls["recovered"] += 1
        return True

    executor = ScenarioExecutor(sc, dev, sleep_fn=lambda _: None)
    executor.run(max_steps=1, on_step=lambda rep, _: steps_ok.append(rep.frame_index), on_error=lambda _: None, on_recover=recover)
    assert calls["recovered"] == 1
    assert len(steps_ok) == 1


def test_executor_mhn_guard_pauses_and_resumes_and_blocks_top_safe_zone() -> None:
    patch = np.zeros((40, 40, 3), dtype=np.uint8)
    cv2.rectangle(patch, (4, 4), (36, 36), (15, 220, 95), -1)
    frame = np.zeros((1000, 500, 3), dtype=np.uint8)
    # Place target patch in lower area so it's outside top 12% safe zone
    frame[500:540, 200:240] = patch

    ev_safe = Event(
        id=1,
        scenario_id=1,
        name="SafeClick",
        priority=0,
        conditions=[
            Condition(
                id=10,
                event_id=1,
                name="c",
                path="c.png",
                area=Rect(200, 500, 240, 540),
                threshold=5,
                detection_type=DetectionType.EXACT,
                image_bytes=_encode_png(patch),
            )
        ],
        actions=[
            Action(
                id=20,
                event_id=1,
                name="click",
                type="CLICK",
                click_position_type="AT_POSITION",
                x=220,
                y=520,
            )
        ],
    )
    ev_top_banner = Event(
        id=2,
        scenario_id=1,
        name="TopBannerClick",
        priority=1,
        conditions=[
            Condition(
                id=11,
                event_id=2,
                name="c2",
                path="c2.png",
                area=Rect(200, 500, 240, 540),
                threshold=5,
                detection_type=DetectionType.EXACT,
                image_bytes=_encode_png(patch),
            )
        ],
        actions=[
            Action(
                id=21,
                event_id=2,
                name="top_click",
                type="CLICK",
                click_position_type="AT_POSITION",
                x=220,
                y=60,  # Inside top 12% of height=1000 (< 120)
            ),
            Action(
                id=22,
                event_id=2,
                name="top_swipe",
                type="SWIPE",
                from_x=220,
                from_y=80,  # Inside top 12% safe zone
                to_x=220,
                to_y=400,
            ),
        ],
    )

    sc = Scenario(id=1, name="GuardTest", version=21, screen_width=500, screen_height=1000, events=[ev_safe, ev_top_banner])
    dev = MockDevice(500, 1000)
    dev.set_frame(frame)

    ex = ScenarioExecutor(
        sc,
        dev,
        config=ExecutorConfig(
            jitter_px=0,
            jitter_duration_pct=0.0,
            allowed_bundle_id="com.nianticlabs.monsterhunternow",
            top_safe_zone_ratio=0.12,
        ),
    )

    # 1. Non-MHN foreground -> paused, zero actions
    dev.set_active_app("jp.naver.line")
    rep1 = ex.step()
    assert len(dev.actions) == 0
    assert any("jp.naver.line" in msg for msg in rep1.logs)

    # 2. Unknown foreground (fail-safe None) -> still paused, zero actions
    dev.set_active_app(None)
    rep2 = ex.step()
    assert len(dev.actions) == 0
    assert any("無法確認前景 App" in msg for msg in rep2.logs)

    # 3. Switch back to MHN -> resumes, SafeClick executes (1 tap), TopBannerClick blocked by top safe zone
    dev.set_active_app("com.nianticlabs.monsterhunternow")
    ev_safe.keep_detecting = True
    rep3 = ex.step()
    assert any("恢復自動執行" in msg for msg in rep3.logs)
    assert len(dev.actions) == 1
    assert dev.actions[0].x == 220 and dev.actions[0].y == 520
    assert any("略過頂部通知安全區點擊" in msg for msg in rep3.logs)
    assert any("略過頂部通知安全區滑動" in msg for msg in rep3.logs)


