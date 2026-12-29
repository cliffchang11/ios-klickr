"""Interactive screen mirror canvas supporting ROI selection, point picking, and debug overlays."""

from __future__ import annotations

from enum import Enum, auto
from typing import Optional

import cv2
import numpy as np
from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter, QPaintEvent, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from ..engine.matcher import MatchResult
from ..models import Rect


class InteractionMode(Enum):
    """Mouse interaction modes on the mirrored screen canvas."""

    VIEW = auto()
    SELECT_ROI = auto()
    PICK_POINT = auto()
    PICK_SWIPE = auto()


class ScreenCanvas(QWidget):
    """Displays live device frames and emits pixel-space ROI/point/swipe selections."""

    roi_selected = Signal(object, bytes)       # (Rect, png_bytes)
    point_picked = Signal(int, int)            # (x, y)
    swipe_picked = Signal(int, int, int, int)  # (from_x, from_y, to_x, to_y)
    remote_tap = Signal(int, int)              # (x, y)
    remote_swipe = Signal(int, int, int, int, int)  # (fx, fy, tx, ty, duration_ms)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(100, 180)
        self.setMouseTracking(True)
        self._frame_bgr: Optional[np.ndarray] = None
        self._pixmap: Optional[QPixmap] = None
        self._draw_rect = QRect()
        self._mode = InteractionMode.VIEW
        self._drag_start: Optional[QPoint] = None
        self._drag_end: Optional[QPoint] = None
        self._match_results: list[MatchResult] = []
        self._highlight_point: Optional[tuple[int, int]] = None
        self._search_area: Optional[Rect] = None
        self._swipe_line: Optional[tuple[int, int, int, int]] = None
        self._device_size: Optional[tuple[int, int]] = None
        self._remote_control: bool = False
        self._remote_press: Optional[QPoint] = None
        self._remote_curr: Optional[QPoint] = None
        self._preview_scale: float = 1.0
        self._stealth_grayscale: bool = False

    def set_preview_scale(self, scale: float) -> None:
        """Set visual preview scale factor (e.g. 1.0, 0.65, 0.4) without altering logical coordinates."""
        self._preview_scale = max(0.25, min(1.0, float(scale)))
        self.update()

    def set_stealth_grayscale(self, enabled: bool) -> None:
        """Toggle low-contrast dimmed grayscale display (keeps raw BGR frame intact for ROI/matching)."""
        self._stealth_grayscale = bool(enabled)
        self._rebuild_pixmap()
        self.update()

    def _rebuild_pixmap(self) -> None:
        if self._frame_bgr is None:
            return
        if self._stealth_grayscale:
            gray = cv2.cvtColor(self._frame_bgr, cv2.COLOR_BGR2GRAY)
            dimmed = (gray.astype(np.float32) * 0.62).astype(np.uint8)
            rgb = cv2.cvtColor(dimmed, cv2.COLOR_GRAY2RGB)
        else:
            rgb = cv2.cvtColor(self._frame_bgr, cv2.COLOR_BGR2RGB)
        h, w, ch = rgb.shape
        qimg = QImage(rgb.data, w, h, ch * w, QImage.Format.Format_RGB888).copy()
        self._pixmap = QPixmap.fromImage(qimg)

    def set_remote_control(self, enabled: bool) -> None:
        """Enable or disable direct mouse tap/swipe forwarding in VIEW mode."""
        self._remote_control = enabled
        self._remote_press = None
        self._remote_curr = None
        if self._mode == InteractionMode.VIEW:
            self.setCursor(Qt.CursorShape.PointingHandCursor if enabled else Qt.CursorShape.ArrowCursor)
        self.update()

    def set_device_screen_size(self, width: int, height: int) -> None:
        """Lock coordinate mapping to device physical pixel dimensions."""
        self._device_size = (width, height) if (width > 0 and height > 0) else None

    def set_mode(self, mode: InteractionMode) -> None:
        """Switch mouse interaction mode (VIEW, SELECT_ROI, or PICK_POINT)."""
        self._mode = mode
        self._drag_start = None
        self._drag_end = None
        if mode == InteractionMode.VIEW:
            self.setCursor(
                Qt.CursorShape.PointingHandCursor if self._remote_control else Qt.CursorShape.ArrowCursor
            )
        else:
            self.setCursor(Qt.CursorShape.CrossCursor)
        self.update()

    def set_frame(self, frame_bgr: np.ndarray) -> None:
        """Update the displayed BGR OpenCV frame."""
        self._frame_bgr = frame_bgr
        self._rebuild_pixmap()
        self.update()

    def set_debug_overlays(
        self,
        match_results: list[MatchResult],
        highlight_point: Optional[tuple[int, int]] = None,
    ) -> None:
        """Update live match bounding boxes and optional action crosshair."""
        self._match_results = match_results
        self._highlight_point = highlight_point
        self.update()

    def set_search_area_overlay(self, rect: Optional[Rect]) -> None:
        """Display the selected condition's IN_AREA search region on the canvas."""
        self._search_area = rect
        self.update()

    def set_swipe_overlay(self, swipe: Optional[tuple[int, int, int, int]]) -> None:
        """Display a swipe path (from_x, from_y, to_x, to_y) on the canvas."""
        self._swipe_line = swipe
        self.update()

    def _compute_draw_rect(self) -> QRect:
        if self._pixmap is None or self._pixmap.isNull():
            return QRect()
        pw, ph = self._pixmap.width(), self._pixmap.height()
        ww, wh = self.width(), self.height()
        scale = min(ww / pw, wh / ph) * self._preview_scale
        dw, dh = max(1, int(pw * scale)), max(1, int(ph * scale))
        if self._preview_scale < 0.99:
            dx, dy = 6, 6
        else:
            dx = (ww - dw) // 2
            dy = (wh - dh) // 2
        return QRect(dx, dy, dw, dh)

    def _logical_size(self) -> tuple[int, int]:
        if self._device_size is not None:
            return self._device_size
        if self._frame_bgr is not None:
            fh, fw = self._frame_bgr.shape[:2]
            return (fw, fh)
        return (0, 0)

    def _widget_to_pixel(self, pt: QPoint) -> Optional[tuple[int, int]]:
        fw, fh = self._logical_size()
        if fw <= 0 or fh <= 0 or self._draw_rect.isEmpty():
            return None
        rx = (pt.x() - self._draw_rect.x()) / max(1, self._draw_rect.width())
        ry = (pt.y() - self._draw_rect.y()) / max(1, self._draw_rect.height())
        px = max(0, min(fw - 1, int(round(rx * fw))))
        py = max(0, min(fh - 1, int(round(ry * fh))))
        return (px, py)

    def _pixel_to_widget(self, x: int, y: int) -> QPoint:
        fw, fh = self._logical_size()
        if fw <= 0 or fh <= 0 or self._draw_rect.isEmpty():
            return QPoint(0, 0)
        wx = self._draw_rect.x() + int(round((x / fw) * self._draw_rect.width()))
        wy = self._draw_rect.y() + int(round((y / fh) * self._draw_rect.height()))
        return QPoint(wx, wy)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(24, 24, 28))

        if self._pixmap is None or self._pixmap.isNull():
            painter.setPen(QColor(160, 160, 170))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "尚未連線裝置畫面")
            return

        self._draw_rect = self._compute_draw_rect()
        painter.drawPixmap(self._draw_rect, self._pixmap)

        # Draw match debug boxes
        for res in self._match_results:
            if not res.matched_rect:
                continue
            r = res.matched_rect
            tl = self._pixel_to_widget(r.left, r.top)
            br = self._pixel_to_widget(r.right, r.bottom)
            color = QColor(40, 220, 90) if res.satisfied else QColor(235, 70, 70)
            pen = QPen(color, 2, Qt.PenStyle.SolidLine if res.satisfied else Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawRect(QRect(tl, br))

        # Draw action highlight crosshair
        if self._highlight_point is not None:
            wp = self._pixel_to_widget(*self._highlight_point)
            painter.setPen(QPen(QColor(255, 210, 40), 2))
            painter.drawEllipse(wp, 8, 8)
            painter.drawLine(wp.x() - 12, wp.y(), wp.x() + 12, wp.y())
            painter.drawLine(wp.x(), wp.y() - 12, wp.x(), wp.y() + 12)

        # Draw selected condition's IN_AREA search region
        if self._search_area is not None:
            tl = self._pixel_to_widget(self._search_area.left, self._search_area.top)
            br = self._pixel_to_widget(self._search_area.right, self._search_area.bottom)
            painter.setPen(QPen(QColor(255, 165, 0), 2, Qt.PenStyle.DashDotLine))
            painter.drawRect(QRect(tl, br))

        # Draw swipe path overlay
        if self._swipe_line is not None:
            p_from = self._pixel_to_widget(self._swipe_line[0], self._swipe_line[1])
            p_to = self._pixel_to_widget(self._swipe_line[2], self._swipe_line[3])
            painter.setPen(QPen(QColor(0, 230, 255), 3))
            painter.drawLine(p_from, p_to)
            painter.drawEllipse(p_from, 5, 5)

        # Draw active drag ROI or swipe
        if self._mode == InteractionMode.SELECT_ROI and self._drag_start and self._drag_end:
            sel = QRect(self._drag_start, self._drag_end).normalized()
            painter.setPen(QPen(QColor(60, 170, 255), 2, Qt.PenStyle.DashLine))
            painter.fillRect(sel, QColor(60, 170, 255, 40))
            painter.drawRect(sel)
        elif self._mode == InteractionMode.PICK_SWIPE and self._drag_start and self._drag_end:
            painter.setPen(QPen(QColor(0, 230, 255), 3, Qt.PenStyle.DashLine))
            painter.drawLine(self._drag_start, self._drag_end)
        elif self._mode == InteractionMode.VIEW and self._remote_control and self._remote_press and self._remote_curr:
            painter.setPen(QPen(QColor(80, 255, 160), 2, Qt.PenStyle.DotLine))
            painter.drawLine(self._remote_press, self._remote_curr)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton or self._frame_bgr is None:
            return
        pt = event.position().toPoint()
        if self._mode == InteractionMode.PICK_POINT:
            coords = self._widget_to_pixel(pt)
            if coords:
                self.set_mode(InteractionMode.VIEW)
                self.point_picked.emit(coords[0], coords[1])
        elif self._mode in (InteractionMode.SELECT_ROI, InteractionMode.PICK_SWIPE):
            self._drag_start = pt
            self._drag_end = pt
            self.update()
        elif self._mode == InteractionMode.VIEW and self._remote_control:
            self._remote_press = pt
            self._remote_curr = pt
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._mode in (InteractionMode.SELECT_ROI, InteractionMode.PICK_SWIPE) and self._drag_start is not None:
            self._drag_end = event.position().toPoint()
            self.update()
        elif self._mode == InteractionMode.VIEW and self._remote_control and self._remote_press is not None:
            self._remote_curr = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton or self._frame_bgr is None:
            return

        if self._mode == InteractionMode.VIEW and self._remote_control and self._remote_press is not None:
            start_pt = self._remote_press
            end_pt = event.position().toPoint()
            self._remote_press = None
            self._remote_curr = None
            self.update()
            p1 = self._widget_to_pixel(start_pt)
            p2 = self._widget_to_pixel(end_pt)
            if not p1 or not p2:
                return
            dist = abs(end_pt.x() - start_pt.x()) + abs(end_pt.y() - start_pt.y())
            if dist < 8:
                self.remote_tap.emit(p1[0], p1[1])
            else:
                self.remote_swipe.emit(p1[0], p1[1], p2[0], p2[1], 260)
            return

        if (
            self._mode not in (InteractionMode.SELECT_ROI, InteractionMode.PICK_SWIPE)
            or self._drag_start is None
        ):
            return

        mode = self._mode
        p1 = self._widget_to_pixel(self._drag_start)
        p2 = self._widget_to_pixel(event.position().toPoint())
        self.set_mode(InteractionMode.VIEW)
        if not p1 or not p2:
            return

        if mode == InteractionMode.PICK_SWIPE:
            if abs(p2[0] - p1[0]) >= 4 or abs(p2[1] - p1[1]) >= 4:
                self.swipe_picked.emit(p1[0], p1[1], p2[0], p2[1])
            return

        left, right = sorted((p1[0], p2[0]))
        top, bottom = sorted((p1[1], p2[1]))
        if right - left < 4 or bottom - top < 4:
            return

        dw, dh = self._logical_size()
        fh, fw = self._frame_bgr.shape[:2]
        sx = fw / float(dw) if dw > 0 else 1.0
        sy = fh / float(dh) if dh > 0 else 1.0
        cl, cr = max(0, int(round(left * sx))), min(fw, int(round(right * sx)))
        ct, cb = max(0, int(round(top * sy))), min(fh, int(round(bottom * sy)))
        if cr - cl < 2 or cb - ct < 2:
            return
        crop = self._frame_bgr[ct:cb, cl:cr]
        if crop.shape[1] != (right - left) or crop.shape[0] != (bottom - top):
            crop = cv2.resize(crop, (right - left, bottom - top), interpolation=cv2.INTER_CUBIC)
        ok, buf = cv2.imencode(".png", crop)
        if not ok:
            return
        self.roi_selected.emit(Rect(left, top, right, bottom), buf.tobytes())

