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
    win.mode_combo.setCurrentIndex(4)  # Mock 1179x2556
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
    win2.mode_combo.setCurrentIndex(4)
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
    win.mode_combo.setCurrentIndex(4)  # Mock 1179x2556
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


def test_flow_layout_vertically_centers_row_widgets() -> None:
    from PySide6.QtWidgets import QCheckBox, QLabel, QLineEdit, QSpinBox, QWidget
    from ios_klickr.gui.theme import APP_STYLESHEET, FlowLayout

    app = _get_app()
    host = QWidget()
    host.setStyleSheet(APP_STYLESHEET)
    layout = FlowLayout(host, margin=6, h_spacing=8, v_spacing=6)
    lbl = QLabel("事件名稱:")
    edit = QLineEdit("進入採集")
    spin = QSpinBox()
    chk = QCheckBox("觸發後繼續偵測")
    for w in (lbl, edit, spin, chk):
        layout.addWidget(w)

    host.resize(800, 80)
    host.show()
    app.processEvents()

    centers = [w.geometry().center().y() for w in (lbl, edit, spin, chk)]
    assert max(centers) - min(centers) <= 1, f"Row widgets not vertically aligned: {centers}"
    assert "QCheckBox {\n    background-color: transparent;" in APP_STYLESHEET
    host.close()


def test_event_list_drag_reorder_updates_priority_and_autosaves(tmp_path: Path) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QAbstractItemView

    _get_app()
    zip_path = tmp_path / "drag.zip"
    sc = Scenario(id=1, name="DragTest", version=21, screen_width=1179, screen_height=2556)
    e0 = scenario_ops.add_event(sc, "進入採集")
    e1 = scenario_ops.add_event(sc, "尖爪")
    e2 = scenario_ops.add_event(sc, "鬼人化")
    export_klickr_zip(sc, zip_path)

    win = MainWindow()
    win._load_scenario_file(str(zip_path), auto=False)
    assert win.event_list.dragDropMode() == QAbstractItemView.DragDropMode.InternalMove
    assert win.event_list.item(0).data(Qt.ItemDataRole.UserRole) == e0.id
    assert win.event_list.item(2).data(Qt.ItemDataRole.UserRole) == e2.id

    # Simulate dragging "鬼人化" (e2) to the top row (row 0)
    win.event_list.reordered.emit([e2.id, e0.id, e1.id], 0)
    assert [ev.id for ev in win._scenario.events] == [e2.id, e0.id, e1.id]
    assert [ev.priority for ev in win._scenario.events] == [0, 1, 2]
    assert win.event_list.currentRow() == 0
    assert win.event_list.item(0).text().startswith("[0]")
    assert "⋮" not in win.event_list.item(0).text() and "鬼人化" in win.event_list.item(0).text()
    assert "outline: 0;" in win.styleSheet()
    assert win._autosave_timer.isActive() is True
    win.close()

    reloaded = load_klickr_zip(zip_path)
    assert [ev.name for ev in reloaded.events] == ["鬼人化", "進入採集", "尖爪"]


def test_commercial_layout_toolbar_menus_tabs_log_and_footer(tmp_path: Path) -> None:
    from ios_klickr.engine.executor import StepReport

    app = _get_app()
    sample_zip = _make_gui_zip(tmp_path / "pro_ui.zip")
    win = MainWindow()
    win.show()
    app.processEvents()

    # Toolbar grouped menus expose all secondary actions
    assert win.btn_script_menu.menu() is win.script_menu
    assert win.btn_more_menu.menu() is win.more_menu
    assert len(win.script_menu.actions()) >= 3
    assert len(win.more_menu.actions()) >= 3

    # Loading scenario updates footer script badge and detail tab counters
    win._load_scenario_file(str(sample_zip), auto=False)
    assert "pro_ui.zip" in win.script_status_label.text()
    assert win.detail_tabs.tabText(0) == "條件設定 (1)"
    assert win.detail_tabs.tabText(1) == "動作設定 (1)"

    # Collapsible + clearable log panel
    win._append_log("測試日誌訊息")
    assert "測試日誌訊息" in win.log_view.toPlainText()
    win.btn_log_clear.click()
    assert win.log_view.toPlainText() == ""

    assert win.log_view.isVisible() is True
    win.btn_log_toggle.click()
    assert win.log_view.isVisible() is False
    assert "展開" in win.btn_log_toggle.text()
    win.btn_log_toggle.click()
    assert win.log_view.isVisible() is True

    # Trigger counter in footer increments on triggered events
    rep = StepReport(frame_index=1, triggered_events=["E1"], logs=["[觸發] E1"])
    win._on_step_report(rep, np.zeros((10, 10, 3), dtype=np.uint8))
    assert "1 次" in win.trigger_count_label.text()
    win.close()


def test_connect_progress_bar_and_multi_device_list_picker(monkeypatch) -> None:
    app = _get_app()
    win = MainWindow()
    assert win.connect_progress.isHidden() is True

    win._on_connect_progress(55, "正在透過 Wi-Fi 喚醒手機端 WDA...")
    assert win.connect_progress.isHidden() is False
    assert win.connect_progress.value() == 55
    assert "55%" in win.status_label.text()

    # Verify _choose_wifi_device shows friendly device names and passes all items to list dialog
    win._connector.record_usb_device("UDID-A", "Cliff iPhone")
    win._connector.record_usb_device("UDID-B", "張憲忠的iPhone")
    captured_items: list[str] = []

    def _fake_picker(title: str, prompt: str, items: list[str]) -> int:
        captured_items.extend(items)
        return 1

    monkeypatch.setattr(win, "_pick_from_list_dialog", _fake_picker)
    picked = win._choose_wifi_device([("UDID-A", "10.10.52.64"), ("UDID-B", "10.10.52.73")])
    assert picked == ("UDID-B", "10.10.52.73")
    assert len(captured_items) == 2
    assert "Cliff iPhone" in captured_items[0] and "10.10.52.64" in captured_items[0]
    assert "張憲忠的iPhone" in captured_items[1] and "10.10.52.73" in captured_items[1]

    # Verify _start_wda_install runs without NameError and shows/hides busy progress bar
    from pathlib import Path
    import time
    from PySide6.QtWidgets import QMessageBox
    from ios_klickr.device.ios_connector import ConnectedDevice

    monkeypatch.setattr(win._connector, "find_wda_ipa", lambda: Path("/tmp/fake.ipa"))
    monkeypatch.setattr(win._connector, "install_wda", lambda udid, ipa, interactive_relogin=False: (True, "ok"))
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **kw: QMessageBox.StandardButton.Ok)
    dev = ConnectedDevice(udid="UDID-A", name="Cliff.C")
    win._start_wda_install(dev, auto_connect_after=False)
    time.sleep(0.15)
    app.processEvents()
    assert win.connect_progress.isHidden() is True
    win.close()


def test_condition_thumb_uncropped_and_detail_dialog(tmp_path) -> None:
    import cv2
    from PySide6.QtWidgets import QLabel
    from ios_klickr.models import Condition, DetectionType, Event, Rect, Scenario

    app = _get_app()
    win = MainWindow()
    wide = np.zeros((60, 240, 3), dtype=np.uint8)
    wide[:, :] = (40, 180, 250)
    ok, buf = cv2.imencode(".png", wide)
    assert ok
    cond = Condition(
        id=835,
        event_id=1,
        name="使用瞬間",
        path="c.png",
        area=Rect(100, 200, 340, 260),
        threshold=10,
        detection_type=DetectionType.IN_AREA,
        detection_area=Rect(80, 180, 400, 300),
        image_bytes=buf.tobytes(),
    )
    win._scenario = Scenario(
        id=1,
        name="T",
        version=21,
        screen_width=1179,
        screen_height=2556,
        events=[Event(id=1, scenario_id=1, name="E", priority=0, conditions=[cond], actions=[])],
    )
    win._populate_events(0)
    thumb_pix = win.cond_thumb.pixmap()
    assert not thumb_pix.isNull()
    assert thumb_pix.width() <= 74 and thumb_pix.height() <= 74

    dlg = win._build_condition_detail_dialog(cond)
    labels_text = "\n".join(lbl.text() for lbl in dlg.findChildren(QLabel))
    assert "240 × 60 px" in labels_text
    assert "(100, 200) → (340, 260)" in labels_text
    assert "(80, 180) → (400, 300)" in labels_text
    dlg.close()
    win.close()


def test_mini_stealth_mode_lifecycle_overlay_opacity_pin_and_esc(tmp_path) -> None:
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QKeyEvent, QMouseEvent

    app = _get_app()
    win = MainWindow()
    win._config_path = tmp_path / "settings.json"
    win.resize(1280, 840)
    win.show()
    app.processEvents()

    # Enter mini stealth mode via toolbar button
    win.btn_mini_mode.click()
    app.processEvents()
    assert win._mini_mode is True
    assert win.toolbar_bar.isHidden() is True
    assert win.right_scroll.isHidden() is True
    assert win.footer_bar.isHidden() is True
    assert win.left_box.isHidden() is False
    assert win.canvas.isHidden() is False
    assert bool(win.windowFlags() & Qt.WindowType.FramelessWindowHint) is True
    assert bool(win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint) is False
    assert win.size().width() == 190 and win.size().height() == 400
    assert win.minimumWidth() == 120 and win.minimumHeight() == 250
    assert abs(win.windowOpacity() - 0.75) < 0.02
    assert win._mini_overlay.isHidden() is True

    # Hover near top edge shows control strip; moving away hides it
    top_pos = QPointF(50, 10)
    hover_top = QMouseEvent(
        QEvent.Type.MouseMove,
        top_pos,
        QPointF(win.left_box.mapToGlobal(top_pos.toPoint())),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    app.sendEvent(win.canvas, hover_top)
    app.processEvents()
    assert win._mini_overlay.isHidden() is False

    mid_pos = QPointF(50, 120)
    hover_mid = QMouseEvent(
        QEvent.Type.MouseMove,
        mid_pos,
        QPointF(win.left_box.mapToGlobal(mid_pos.toPoint())),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    app.sendEvent(win.canvas, hover_mid)
    app.processEvents()
    assert win._mini_overlay.isHidden() is True

    # Opacity cycle: 0.75 -> 0.45 -> 1.0 -> 0.75
    win._mini_overlay.btn_opacity.click()
    assert abs(win.windowOpacity() - 0.45) < 0.02
    win._mini_overlay.btn_opacity.click()
    assert abs(win.windowOpacity() - 1.0) < 0.02
    win._mini_overlay.btn_opacity.click()
    assert abs(win.windowOpacity() - 0.75) < 0.02

    # Pin toggle
    win._mini_overlay.btn_pin.click()
    assert bool(win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint) is True
    win._mini_overlay.btn_pin.click()
    assert bool(win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint) is False

    # Remote control sync
    win._mini_overlay.btn_remote.click()
    assert win.btn_remote_ctrl.isChecked() is True
    assert win.canvas._remote_control is True
    win._mini_overlay.btn_remote.click()
    assert win.btn_remote_ctrl.isChecked() is False

    # Esc boss-key minimizes window
    esc = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
    app.sendEvent(win, esc)
    app.processEvents()
    assert win.isMinimized() is True
    win.showNormal()
    app.processEvents()

    # Resize to custom compact size, restore, then re-enter to verify memory
    win.resize(150, 310)
    app.processEvents()
    win._mini_overlay.btn_restore.click()
    app.processEvents()
    assert win._mini_mode is False
    assert win.toolbar_bar.isHidden() is False
    assert win.right_scroll.isHidden() is False
    assert win.footer_bar.isHidden() is False
    assert abs(win.windowOpacity() - 1.0) < 0.02
    assert bool(win.windowFlags() & Qt.WindowType.FramelessWindowHint) is False

    win.btn_mini_mode.click()
    app.processEvents()
    assert win.size().width() == 150 and win.size().height() == 310
    win.close()


def test_preview_scale_and_stealth_grayscale_with_raw_roi(tmp_path) -> None:
    import cv2
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from ios_klickr.gui.screen_canvas import InteractionMode

    app = _get_app()
    cfg = tmp_path / "settings.json"
    win = MainWindow()
    win._config_path = cfg
    win.resize(1280, 840)
    win.show()
    app.processEvents()

    # Colorful synthetic frame (bright orange/blue BGR)
    frame = np.zeros((1000, 500, 3), dtype=np.uint8)
    frame[:, :] = (20, 140, 250)  # B=20, G=140, R=250
    win.canvas.set_device_screen_size(500, 1000)
    win.canvas.set_frame(frame)
    win.canvas.repaint()

    full_rect = win.canvas._compute_draw_rect()
    assert full_rect.width() > 200

    # Switch to 40% preview scale -> smaller draw rect anchored top-left & narrower left splitter
    win.act_scale_40.trigger()
    app.processEvents()
    win.canvas.repaint()
    small_rect = win.canvas._compute_draw_rect()
    assert small_rect.x() == 6 and small_rect.y() == 6
    assert small_rect.width() <= int(full_rect.width() * 0.45) + 4
    assert win.splitter.sizes()[0] <= 240

    # Remote tap at center of scaled draw rect maps accurately to device center (250, 500)
    tapped: list[tuple[int, int]] = []
    win.canvas.remote_tap.connect(lambda x, y: tapped.append((x, y)))
    win.canvas.set_remote_control(True)
    center = QPointF(small_rect.center())
    for etype in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
        app.sendEvent(
            win.canvas,
            QMouseEvent(
                etype,
                center,
                QPointF(win.canvas.mapToGlobal(center.toPoint())),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton if etype == QEvent.Type.MouseButtonPress else Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            ),
        )
    assert len(tapped) == 1
    assert abs(tapped[0][0] - 250) <= 10 and abs(tapped[0][1] - 500) <= 10

    # Enable stealth grayscale -> displayed pixmap becomes dimmed gray, but ROI crop stays raw color
    win.act_stealth_gray.setChecked(True)
    app.processEvents()
    assert win._mini_overlay.btn_gray.isChecked() is True
    qimg = win.canvas._pixmap.toImage()
    px_color = qimg.pixelColor(10, 10)
    assert px_color.red() == px_color.green() == px_color.blue()
    assert px_color.red() < 140

    captured_roi: list[bytes] = []
    win.canvas.roi_selected.connect(lambda _r, b: captured_roi.append(b))
    win.canvas.set_mode(InteractionMode.SELECT_ROI)
    p1 = QPointF(small_rect.left() + 5, small_rect.top() + 5)
    p2 = QPointF(small_rect.right() - 5, small_rect.bottom() - 5)
    app.sendEvent(
        win.canvas,
        QMouseEvent(QEvent.Type.MouseButtonPress, p1, p1, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
    )
    app.sendEvent(
        win.canvas,
        QMouseEvent(QEvent.Type.MouseButtonRelease, p2, p2, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier),
    )
    assert len(captured_roi) == 1
    decoded = cv2.imdecode(np.frombuffer(captured_roi[0], np.uint8), cv2.IMREAD_COLOR)
    assert int(decoded[0, 0, 0]) == 20 and int(decoded[0, 0, 2]) == 250

    # Entering mini mode uses 1.0 canvas scale; restoring returns to 0.40
    win.btn_mini_mode.click()
    app.processEvents()
    assert abs(win.canvas._preview_scale - 1.0) < 0.01
    win._mini_overlay.btn_gray.click()
    assert win.act_stealth_gray.isChecked() is False
    win._mini_overlay.btn_gray.click()
    assert win.act_stealth_gray.isChecked() is True
    win._mini_overlay.btn_restore.click()
    app.processEvents()
    assert abs(win.canvas._preview_scale - 0.40) < 0.01
    win.close()

    # Settings persistence on new MainWindow
    win2 = MainWindow()
    win2._config_path = cfg
    win2._auto_load_last_scenario()
    assert abs(win2._preview_scale - 0.40) < 0.01
    assert win2.act_stealth_gray.isChecked() is True
    win2.close()






