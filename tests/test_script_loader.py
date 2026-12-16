"""Tests for Klick'r v21 zip loading, resolution scaling, and round-trip export."""

from __future__ import annotations

from pathlib import Path
import cv2
import numpy as np

from ios_klickr.models import Action, Condition, DetectionType, Event, Rect, Scenario
from ios_klickr.script_loader import export_klickr_zip, load_klickr_zip


def _make_sample_zip(path: Path) -> Path:
    patch = np.random.default_rng(1).integers(0, 255, size=(60, 60, 3), dtype=np.uint8)
    ok, buf = cv2.imencode(".png", patch)
    assert ok
    sc = Scenario(
        id=2,
        name="Sample",
        version=21,
        screen_width=1080,
        screen_height=2316,
        events=[
            Event(
                id=10,
                scenario_id=2,
                name="E1",
                priority=0,
                conditions=[
                    Condition(
                        id=100,
                        event_id=10,
                        name="C1",
                        path="Condition_100.png",
                        area=Rect(100, 200, 160, 260),
                        threshold=10,
                        detection_type=DetectionType.EXACT,
                        image_bytes=buf.tobytes(),
                    )
                ],
                actions=[
                    Action(
                        id=200,
                        event_id=10,
                        name="Click",
                        type="CLICK",
                        click_position_type="ON_DETECTED_CONDITION",
                        click_on_condition_id=100,
                    )
                ],
            )
        ],
    )
    return export_klickr_zip(sc, path)


def test_load_real_klickr_zip_unscaled(tmp_path: Path) -> None:
    sample_zip = _make_sample_zip(tmp_path / "sample.zip")
    sc = load_klickr_zip(sample_zip)
    assert sc.version == 21
    assert sc.screen_width == 1080
    assert sc.screen_height == 2316
    assert len(sc.events) == 1
    assert sc.events[0].conditions[0].image_bytes is not None


def test_load_klickr_zip_scaled_to_iphone_resolution(tmp_path: Path) -> None:
    sample_zip = _make_sample_zip(tmp_path / "sample.zip")
    target = (1179, 2556)
    sc = load_klickr_zip(sample_zip, target_screen_size=target)
    assert sc.screen_width == 1179
    assert sc.screen_height == 2556
    assert sc.source_screen_width == 1080
    assert sc.source_screen_height == 2316

    for ev in sc.events:
        for cond in ev.conditions:
            assert 0 <= cond.area.left < cond.area.right <= target[0]
            assert 0 <= cond.area.top < cond.area.bottom <= target[1]
            arr = np.frombuffer(cond.image_bytes, dtype=np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_UNCHANGED)
            assert img is not None
            assert img.shape[1] == cond.area.width
            assert img.shape[0] == cond.area.height


def test_export_and_reload_roundtrip(tmp_path: Path) -> None:
    sample_zip = _make_sample_zip(tmp_path / "sample.zip")
    sc = load_klickr_zip(sample_zip, target_screen_size=(1179, 2556))
    out_zip = tmp_path / "exported.zip"
    export_klickr_zip(sc, out_zip)
    assert out_zip.exists()

    reloaded = load_klickr_zip(out_zip)
    assert reloaded.screen_width == 1179
    assert reloaded.screen_height == 2556
    assert len(reloaded.events) == len(sc.events)
    assert reloaded.events[0].name == sc.events[0].name
    assert len(reloaded.events[0].conditions[0].image_bytes or b"") > 0
