"""Abstract device driver interface for screenshot capture and touch injection."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional
import numpy as np


class DeviceDriver(ABC):
    """Unified interface for controlling an iOS device (real WDA or mock)."""

    @property
    @abstractmethod
    def screen_size(self) -> tuple[int, int]:
        """Return device pixel resolution as (width, height)."""

    @abstractmethod
    def screenshot(self) -> np.ndarray:
        """Capture current screen as an RGB or BGR OpenCV image (H, W, 3) uint8."""

    @abstractmethod
    def tap(self, x: int, y: int, duration_ms: int = 50) -> None:
        """Tap at pixel coordinates (x, y) for duration_ms milliseconds."""

    @abstractmethod
    def swipe(
        self,
        from_x: int,
        from_y: int,
        to_x: int,
        to_y: int,
        duration_ms: int = 300,
    ) -> None:
        """Swipe from (from_x, from_y) to (to_x, to_y) over duration_ms."""

    def active_app_bundle_id(self) -> Optional[str]:
        """Return the foreground app bundle ID if supported, else None."""
        return None

