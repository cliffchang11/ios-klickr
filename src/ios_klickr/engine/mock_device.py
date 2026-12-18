"""Mock DeviceDriver for deterministic behavioral simulation testing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
import numpy as np

from ..device.base import DeviceDriver


@dataclass
class RecordedAction:
    """Recorded tap or swipe issued to MockDevice."""

    kind: str  # "tap" or "swipe"
    x: int
    y: int
    to_x: Optional[int] = None
    to_y: Optional[int] = None
    duration_ms: int = 0


class MockDevice(DeviceDriver):
    """In-memory DeviceDriver returning scripted frames and recording all touch events."""

    def __init__(self, width: int = 1179, height: int = 2556) -> None:
        self._width = width
        self._height = height
        self._frames: list[np.ndarray] = [np.zeros((height, width, 3), dtype=np.uint8)]
        self._cursor = 0
        self.actions: list[RecordedAction] = []
        self._active_bundle_id: Optional[str] = "com.nianticlabs.monsterhunternow"

    @property
    def screen_size(self) -> tuple[int, int]:
        return (self._width, self._height)

    def set_frame(self, frame: np.ndarray) -> None:
        """Set a single static screen frame."""
        self._height, self._width = frame.shape[:2]
        self._frames = [frame]
        self._cursor = 0

    def set_frames(self, frames: list[np.ndarray]) -> None:
        """Queue a sequence of frames; repeats the last frame once exhausted."""
        assert len(frames) > 0
        self._height, self._width = frames[0].shape[:2]
        self._frames = frames
        self._cursor = 0

    def screenshot(self) -> np.ndarray:
        idx = min(self._cursor, len(self._frames) - 1)
        self._cursor += 1
        return self._frames[idx].copy()

    def set_active_app(self, bundle_id: Optional[str]) -> None:
        """Set the simulated foreground app bundle ID (None simulates unknown/query failure)."""
        self._active_bundle_id = bundle_id

    def active_app_bundle_id(self) -> Optional[str]:
        return self._active_bundle_id

    def tap(self, x: int, y: int, duration_ms: int = 50) -> None:
        self.actions.append(RecordedAction(kind="tap", x=x, y=y, duration_ms=duration_ms))

    def swipe(
        self,
        from_x: int,
        from_y: int,
        to_x: int,
        to_y: int,
        duration_ms: int = 300,
    ) -> None:
        self.actions.append(
            RecordedAction(
                kind="swipe",
                x=from_x,
                y=from_y,
                to_x=to_x,
                to_y=to_y,
                duration_ms=duration_ms,
            )
        )

