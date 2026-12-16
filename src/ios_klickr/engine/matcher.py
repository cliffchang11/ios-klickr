"""OpenCV template matching engine compatible with Klick'r detection modes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import cv2
import numpy as np

from ..models import Condition, DetectionType, Rect


@dataclass
class MatchResult:
    """Result of evaluating a single image condition against a screen frame."""

    condition_id: int
    condition_name: str
    raw_matched: bool
    satisfied: bool
    confidence: float
    matched_rect: Optional[Rect] = None


class ImageMatcher:
    """Matches Klick'r Condition templates against BGR screen frames.

    Supports downscaled matching (similar to Klick'r's detectionQuality) so
    45+ events can be scanned in tens of milliseconds instead of seconds.
    """

    def __init__(self, exact_margin_px: int = 8, max_detect_dim: int = 960) -> None:
        self.exact_margin_px = exact_margin_px
        self.max_detect_dim = max_detect_dim
        self._template_cache: dict[tuple[int, float], np.ndarray] = {}

    def clear_cache(self) -> None:
        """Clear decoded template image cache (call after editing/recapturing conditions)."""
        self._template_cache.clear()

    def compute_scale(self, frame_w: int, frame_h: int) -> float:
        """Compute downscale factor so the longest side does not exceed max_detect_dim."""
        if self.max_detect_dim <= 0:
            return 1.0
        longest = max(frame_w, frame_h)
        if longest <= self.max_detect_dim:
            return 1.0
        return self.max_detect_dim / float(longest)

    def prepare_frame(
        self,
        frame: np.ndarray,
        orig_size: Optional[tuple[int, int]] = None,
    ) -> tuple[np.ndarray, float, int, int]:
        """Prepare work frame and compute scale relative to original device pixel size."""
        fh, fw = frame.shape[:2]
        orig_w, orig_h = orig_size if orig_size else (fw, fh)
        base_scale = fw / float(orig_w) if orig_w > 0 else 1.0

        # If frame is already downscaled by WDA (e.g. 50%) and within reasonable size, use directly
        if self.max_detect_dim > 0 and max(fw, fh) > self.max_detect_dim:
            extra = self.max_detect_dim / float(max(fw, fh))
            sw = max(1, int(round(fw * extra)))
            sh = max(1, int(round(fh * extra)))
            work = cv2.resize(frame, (sw, sh), interpolation=cv2.INTER_AREA)
            return (work, base_scale * extra, orig_w, orig_h)
        return (frame, base_scale, orig_w, orig_h)

    def _get_template(self, condition: Condition, scale: float) -> Optional[np.ndarray]:
        key = (condition.id, round(scale, 4))
        cached = self._template_cache.get(key)
        if cached is not None:
            return cached
        if not condition.image_bytes:
            return None
        arr = np.frombuffer(condition.image_bytes, dtype=np.uint8)
        tpl = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if tpl is None:
            return None
        if scale < 1.0:
            th, tw = tpl.shape[:2]
            sw = max(4, int(round(tw * scale)))
            sh = max(4, int(round(th * scale)))
            tpl = cv2.resize(tpl, (sw, sh), interpolation=cv2.INTER_AREA)
        self._template_cache[key] = tpl
        return tpl

    def _resolve_search_rect(self, condition: Condition, frame_w: int, frame_h: int) -> Rect:
        if condition.detection_type == DetectionType.WHOLE_SCREEN:
            return Rect(0, 0, frame_w, frame_h)

        if condition.detection_type == DetectionType.IN_AREA and condition.detection_area:
            da = condition.detection_area
            return Rect(
                left=max(0, da.left),
                top=max(0, da.top),
                right=min(frame_w, da.right),
                bottom=min(frame_h, da.bottom),
            )

        m = self.exact_margin_px
        return Rect(
            left=max(0, condition.area.left - m),
            top=max(0, condition.area.top - m),
            right=min(frame_w, condition.area.right + m),
            bottom=min(frame_h, condition.area.bottom + m),
        )

    def match(
        self,
        frame: np.ndarray,
        condition: Condition,
        prepared: Optional[tuple[np.ndarray, float, int, int]] = None,
    ) -> MatchResult:
        """Evaluate one Condition against a BGR screen frame (or pre-scaled frame)."""
        if prepared is not None:
            work_frame, scale, orig_w, orig_h = prepared
        else:
            work_frame, scale, orig_w, orig_h = self.prepare_frame(frame)

        tpl = self._get_template(condition, scale)
        if tpl is None:
            return MatchResult(
                condition_id=condition.id,
                condition_name=condition.name,
                raw_matched=False,
                satisfied=not condition.should_be_detected,
                confidence=0.0,
            )

        work_h, work_w = work_frame.shape[:2]
        tpl_h, tpl_w = tpl.shape[:2]

        orig_roi = self._resolve_search_rect(condition, orig_w, orig_h)
        if scale < 1.0:
            s_left = max(0, int(orig_roi.left * scale))
            s_top = max(0, int(orig_roi.top * scale))
            s_right = min(work_w, int(round(orig_roi.right * scale)))
            s_bottom = min(work_h, int(round(orig_roi.bottom * scale)))
            if s_right - s_left < tpl_w:
                s_right = min(work_w, s_left + tpl_w)
                s_left = max(0, s_right - tpl_w)
            if s_bottom - s_top < tpl_h:
                s_bottom = min(work_h, s_top + tpl_h)
                s_top = max(0, s_bottom - tpl_h)
        else:
            s_left, s_top, s_right, s_bottom = (
                orig_roi.left,
                orig_roi.top,
                orig_roi.right,
                orig_roi.bottom,
            )

        if (s_right - s_left) < tpl_w or (s_bottom - s_top) < tpl_h:
            return MatchResult(
                condition_id=condition.id,
                condition_name=condition.name,
                raw_matched=False,
                satisfied=not condition.should_be_detected,
                confidence=0.0,
            )

        roi = work_frame[s_top:s_bottom, s_left:s_right]
        res = cv2.matchTemplate(roi, tpl, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(res)

        confidence = float(max(0.0, min(1.0, max_val)))
        min_similarity = max(0.0, min(1.0, 1.0 - (condition.threshold / 100.0)))
        raw_matched = confidence >= min_similarity

        matched_rect: Optional[Rect] = None
        if raw_matched:
            mx = int(round((s_left + int(max_loc[0])) / scale))
            my = int(round((s_top + int(max_loc[1])) / scale))
            mw = int(round(tpl_w / scale))
            mh = int(round(tpl_h / scale))
            matched_rect = Rect(mx, my, min(orig_w, mx + mw), min(orig_h, my + mh))

        satisfied = raw_matched if condition.should_be_detected else (not raw_matched)
        return MatchResult(
            condition_id=condition.id,
            condition_name=condition.name,
            raw_matched=raw_matched,
            satisfied=satisfied,
            confidence=confidence,
            matched_rect=matched_rect,
        )
