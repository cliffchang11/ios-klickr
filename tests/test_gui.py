"""Offscreen PySide6 GUI behavioral tests for MainWindow and ScreenCanvas."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
import numpy as np
from PySide6.QtWidgets import QApplication

from ios_klickr.gui import scenario_ops
from ios_klickr.gui.main_window import MainWindow
from ios_klickr.models import Rect, Scenario
from ios_klickr.script_loader import export_klickr_zip, load_klickr_zip


def _make_gui_zip(path: Path) -> Path:
    patch = np.random.default_rng(3).integers(0, 255, size=(40, 40, 3), dtype=np.uint8)
    ok, buf = cv2.imencode(".png", patch)
    assert ok
    sc = Scenario(id=1, name="GuiTest", version=21, screen_width=1080, screen_height=2316)
    ev = scenario_ops.add_event(sc, "E1")
    scenario_ops.add_condition(sc, ev, Rect(10, 10, 50, 50), buf.tobytes())
    scenario_ops.add_action(sc, ev, "CLICK")
    return export_klickr_zip(sc, path)


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def test_main_window_mock_connect_and_load_scenario(tmp_path: Path) -> None:
    _get_app()
    sample_zip = _make_gui_zip(tmp_path / "gui.zip")
    win = MainWindow()
    win.mode_combo.setCurrentIndex(2)  # Mock 1179x2556
    win._on_connect()
    assert "Mock" in win.status_label.text()

    win._scenario = load_klickr_zip(sample_zip, target_screen_size=(1179, 2556))
    win._populate_events()
    assert win.event_list.count() == 1
    assert win.cond_combo.count() >= 1

    # Simulate one-click recapture ROI update
    cond = win._current_condition()
    assert cond is not None
    win._on_recapture_clicked()
    win._on_roi_captured(Rect(10, 20, 60, 80), cond.image_bytes or b"")
    assert cond.area == Rect(10, 20, 60, 80)

    # Simulate selecting IN_AREA search region
    win._on_search_area_clicked()
    win._on_roi_captured(Rect(100, 200, 500, 900), b"")
    assert cond.detection_area == Rect(100, 200, 500, 900)
    assert cond.detection_type.name == "IN_AREA"

    win.close()


def test_main_window_auto_loads_last_scenario(tmp_path: Path) -> None:
    _get_app()
    sample_zip = _make_gui_zip(tmp_path / "last.zip")

    win1 = MainWindow()
    win1._load_scenario_file(str(sample_zip), auto=False)
    win1.close()

    # New MainWindow instance should auto-load the remembered zip
    win2 = MainWindow()
    assert win2._scenario is not None
    assert win2.event_list.count() == 1
    # Connecting device should automatically rescale to device screen_size
    win2.mode_combo.setCurrentIndex(2)
    win2._on_connect()
    assert win2._scenario.screen_width == 1179
    assert win2._scenario.screen_height == 2556
    win2.close()


def test_screen_canvas_set_frame_and_overlays() -> None:
    _get_app()
    win = MainWindow()
    frame = np.zeros((2556, 1179, 3), dtype=np.uint8)
    win.canvas.set_frame(frame)
    win.canvas.set_debug_overlays([], highlight_point=(500, 1200))
    win.canvas.resize(400, 800)
    win.canvas.repaint()

    # Toggle right panel collapse & verify compact resize works
    win._on_toggle_right_panel()
    assert win.right_box.isHidden() is True
    win._on_toggle_preview()
    assert win.canvas.isHidden() is True
    win.resize(240, 80)
    assert win.width() <= 300
    assert win.height() <= 120
    win._on_toggle_preview()
    assert win.canvas.isHidden() is False
    win._on_toggle_right_panel()
    assert win.right_box.isHidden() is False
    win.close()


def test_screen_canvas_remote_mouse_control() -> None:
    import time
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtCore import QEvent

    app = _get_app()
    win = MainWindow()
    win.mode_combo.setCurrentIndex(2)  # Mock 1179x2556
    win._on_connect()
    win.show()
    app.processEvents()

    win.btn_remote_ctrl.setChecked(True)
    # Simulate a quick left-click near canvas center
    rect = win.canvas.rect()
    center = QPointF(rect.width() / 2.0, rect.height() / 2.0)
    press = QMouseEvent(QEvent.Type.MouseButtonPress, center, center, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    rel = QMouseEvent(QEvent.Type.MouseButtonRelease, center, center, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    win.canvas.mousePressEvent(press)
    win.canvas.mouseReleaseEvent(rel)

    # Simulate a drag swipe
    p2 = QPointF(rect.width() / 2.0, rect.height() / 4.0)
    press2 = QMouseEvent(QEvent.Type.MouseButtonPress, center, center, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    rel2 = QMouseEvent(QEvent.Type.MouseButtonRelease, p2, p2, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    win.canvas.mousePressEvent(press2)
    win.canvas.mouseReleaseEvent(rel2)

    app.processEvents()
    time.sleep(0.15)
    assert len(win._device.actions) == 2
    assert win._device.actions[0].kind == "tap"
    assert win._device.actions[1].kind == "swipe"

    # Verify MHN guard is enabled by default and manual mouse control works regardless of active app
    assert win.btn_mhn_guard.isChecked()
    cfg_on = win._build_executor_config()
    assert cfg_on.allowed_bundle_id == "com.nianticlabs.monsterhunter"
    assert cfg_on.top_safe_zone_ratio == 0.12

    win.btn_mhn_guard.setChecked(False)
    cfg_off = win._build_executor_config()
    assert cfg_off.allowed_bundle_id is None
    assert cfg_off.top_safe_zone_ratio == 0.0
    win.close()


def test_main_window_rwd_splitter_and_dark_orange_theme() -> None:
    from PySide6.QtCore import Qt

    app = _get_app()
    win = MainWindow()
    assert "#F97316" in win.styleSheet()
    win.show()
    app.processEvents()

    win.resize(1280, 840)
    app.processEvents()
    assert win.splitter.orientation() == Qt.Orientation.Horizontal

    win.resize(760, 800)
    app.processEvents()
    assert win.splitter.orientation() == Qt.Orientation.Vertical

    win.resize(1100, 800)
    app.processEvents()
    assert win.splitter.orientation() == Qt.Orientation.Horizontal
    win.close()


