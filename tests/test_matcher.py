"""Tests for OpenCV ImageMatcher across all Klick'r detection modes."""

from __future__ import annotations

import cv2
import numpy as np

from ios_klickr.engine.matcher import ImageMatcher
from ios_klickr.models import Condition, DetectionType, Rect


def _encode_png(img: np.ndarray) -> bytes:
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def _make_textured_patch(w: int = 40, h: int = 40, seed: int = 42) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.integers(0, 255, size=(h, w, 3), dtype=np.uint8)


def test_matcher_exact_whole_and_in_area() -> None:
    frame = np.zeros((400, 300, 3), dtype=np.uint8)
    patch = _make_textured_patch(40, 40)
    frame[100:140, 120:160] = patch
    png = _encode_png(patch)

    matcher = ImageMatcher(exact_margin_px=8)

    # EXACT mode around true location -> match
    c_exact = Condition(
        id=1,
        event_id=1,
        name="exact",
        path="c1.png",
        area=Rect(120, 100, 160, 140),
        threshold=5,
        detection_type=DetectionType.EXACT,
        image_bytes=png,
    )
    res = matcher.match(frame, c_exact)
    assert res.raw_matched and res.satisfied
    assert res.matched_rect == Rect(120, 100, 160, 140)

    # WHOLE_SCREEN mode even if area is elsewhere -> match
    c_whole = Condition(
        id=2,
        event_id=1,
        name="whole",
        path="c2.png",
        area=Rect(0, 0, 40, 40),
        threshold=5,
        detection_type=DetectionType.WHOLE_SCREEN,
        image_bytes=png,
    )
    res_w = matcher.match(frame, c_whole)
    assert res_w.raw_matched and res_w.satisfied
    assert res_w.matched_rect == Rect(120, 100, 160, 140)

    # IN_AREA outside true location -> no match
    c_miss = Condition(
        id=3,
        event_id=1,
        name="in_area_miss",
        path="c3.png",
        area=Rect(120, 100, 160, 140),
        threshold=5,
        detection_type=DetectionType.IN_AREA,
        detection_area=Rect(0, 0, 100, 100),
        image_bytes=png,
    )
    res_m = matcher.match(frame, c_miss)
    assert not res_m.raw_matched and not res_m.satisfied


def test_matcher_should_be_detected_false() -> None:
    frame = np.zeros((200, 200, 3), dtype=np.uint8)
    patch = _make_textured_patch(30, 30, seed=7)
    png = _encode_png(patch)

    cond = Condition(
        id=10,
        event_id=1,
        name="absent",
        path="absent.png",
        area=Rect(50, 50, 80, 80),
        threshold=5,
        detection_type=DetectionType.EXACT,
        should_be_detected=False,
        image_bytes=png,
    )
    matcher = ImageMatcher()
    res = matcher.match(frame, cond)
    assert not res.raw_matched
    assert res.satisfied is True


def test_matcher_half_scale_stream_frame_maps_back_to_orig_coords() -> None:
    orig_w, orig_h = 600, 800
    patch = _make_textured_patch(60, 60, seed=99)
    full_frame = np.zeros((orig_h, orig_w, 3), dtype=np.uint8)
    full_frame[200:260, 120:180] = patch
    half_frame = cv2.resize(full_frame, (300, 400), interpolation=cv2.INTER_AREA)

    cond = Condition(
        id=20,
        event_id=1,
        name="half_test",
        path="half.png",
        area=Rect(120, 200, 180, 260),
        threshold=10,
        detection_type=DetectionType.WHOLE_SCREEN,
        image_bytes=_encode_png(patch),
    )
    matcher = ImageMatcher(max_detect_dim=960)
    prepared = matcher.prepare_frame(half_frame, orig_size=(orig_w, orig_h))
    res = matcher.match(half_frame, cond, prepared=prepared)
    assert res.raw_matched and res.satisfied
    assert res.matched_rect is not None
    assert abs(res.matched_rect.left - 120) <= 4
    assert abs(res.matched_rect.top - 200) <= 4

