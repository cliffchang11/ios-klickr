"""Main desktop window for iOS Klick'r automation controller."""

from __future__ import annotations

import json
from pathlib import Path
import threading
from typing import Optional

import numpy as np
from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..device.adb_client import ADBClient, ADBConnector, ADBDeviceInfo
from ..device.base import DeviceDriver
from ..device.ios_connector import ConnectedDevice, IOSConnector
from ..device.wda_client import WDAClient
from ..engine.executor import ExecutorConfig, MHN_BUNDLE_ID, ScenarioExecutor, StepReport
from ..engine.mock_device import MockDevice
from ..models import Action, Condition, ConditionOperator, DetectionType, Event, Rect, Scenario
from ..script_loader import export_klickr_zip, load_klickr_zip
from . import scenario_ops
from .screen_canvas import InteractionMode, ScreenCanvas
from .theme import APP_STYLESHEET, FlowLayout


class DraggableEventList(QListWidget):
    """QListWidget supporting internal drag-and-drop reordering with event-ID emission."""

    reordered = Signal(list, int)  # (ordered_event_ids, selected_row)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setDragDropOverwriteMode(False)

    def dropEvent(self, event) -> None:  # noqa: N802, ANN001
        super().dropEvent(event)
        ordered_ids: list[int] = []
        for row in range(self.count()):
            item = self.item(row)
            if item is not None:
                eid = item.data(Qt.ItemDataRole.UserRole)
                if eid is not None:
                    ordered_ids.append(int(eid))
        if ordered_ids:
            self.reordered.emit(ordered_ids, self.currentRow())


class _ClickableThumb(QLabel):
    """QLabel thumbnail that emits clicked when pressed."""

    clicked = Signal()

    def __init__(self, text: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class _WorkerBridge(QObject):
    """Thread-safe Qt signal bridge from background threads to GUI."""

    step_signal = Signal(object, object)  # (StepReport, np.ndarray)
    info_signal = Signal(str)
    error_signal = Signal(str)
    stopped_signal = Signal()
    connect_done_signal = Signal(object, str, str)  # (WDAClient or None, mode_tag, err_msg)
    connect_progress_signal = Signal(int, str)      # (percent 0..100, status text)
    refresh_done_signal = Signal(object, str)       # (np.ndarray or None, err_msg)
    install_done_signal = Signal(bool, str, object) # (success, message, ConnectedDevice or None)


class _MiniControlOverlay(QFrame):
    """Floating top control strip shown on hover during mini/stealth mode."""

    def __init__(self, target_window: "MainWindow", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._target = target_window
        self._drag_offset: Optional[QPoint] = None
        self.setObjectName("miniOverlay")
        self.setStyleSheet(
            "QFrame#miniOverlay { background-color: rgba(15, 23, 42, 220); "
            "border-bottom: 1px solid rgba(249, 115, 22, 160); border-radius: 4px; }"
            "QFrame#miniOverlay QPushButton { background: transparent; color: #e2e8f0; "
            "border: none; border-radius: 3px; font-size: 12px; padding: 1px 4px; min-width: 20px; min-height: 20px; }"
            "QFrame#miniOverlay QPushButton:hover { background-color: rgba(249, 115, 22, 90); color: #ffffff; }"
            "QFrame#miniOverlay QPushButton:checked { background-color: rgba(249, 115, 22, 180); color: #ffffff; }"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(2)

        self.drag_hint = QLabel("⋮⋮")
        self.drag_hint.setStyleSheet("color: #94a3b8; font-size: 11px; padding-left: 2px;")
        self.drag_hint.setToolTip("按住此處拖曳移動小窗")
        layout.addWidget(self.drag_hint, stretch=1)

        self.btn_remote = QPushButton("🖱")
        self.btn_remote.setCheckable(True)
        self.btn_remote.setToolTip("開關滑鼠控手機")
        self.btn_gray = QPushButton("🌑")
        self.btn_gray.setCheckable(True)
        self.btn_gray.setToolTip("開關低調灰階顯示")
        self.btn_opacity = QPushButton("◐")
        self.btn_opacity.setToolTip("切換透明度 (75% / 45% / 100%)")
        self.btn_pin = QPushButton("📌")
        self.btn_pin.setCheckable(True)
        self.btn_pin.setToolTip("切換永遠置頂")
        self.btn_minimize = QPushButton("—")
        self.btn_minimize.setToolTip("最小化 (Esc)")
        self.btn_restore = QPushButton("⤢")
        self.btn_restore.setToolTip("還原完整視窗 (Ctrl+M)")

        for btn in (
            self.btn_remote,
            self.btn_gray,
            self.btn_opacity,
            self.btn_pin,
            self.btn_minimize,
            self.btn_restore,
        ):
            layout.addWidget(btn)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self._target.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self._target.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton and self._drag_offset is not None:
            self._drag_offset = None
            event.accept()
            return
        super().mouseReleaseEvent(event)


class MainWindow(QMainWindow):
    """Klick'r-style desktop control panel for iOS automation via WDA."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("iOS Klick'r - Smart AutoClicker Controller")
        self.resize(1280, 840)

        self._connector = IOSConnector()
        self._adb_connector = ADBConnector()
        self._device: Optional[DeviceDriver] = None
        self._adb_refresh_busy = False
        self._connected_wifi_dev: Optional[tuple[str, str]] = None
        self._connected_usb_dev: Optional[ConnectedDevice] = None
        self._scenario: Optional[Scenario] = None
        self._scenario_path: Optional[str] = None
        self._executor: Optional[ScenarioExecutor] = None
        self._exec_thread: Optional[threading.Thread] = None

        self._pending_roi_mode: Optional[str] = None  # "recapture", "new_cond", "search_area"
        self._pending_roi_cond: Optional[Condition] = None
        self._pending_pick_action: Optional[Action] = None
        self._pending_swipe_action: Optional[Action] = None
        self._last_preview_ts: float = 0.0
        self._last_search_area: Rect = Rect(368, 1061, 992, 1743)
        self._consecutive_errors: int = 0
        self._trigger_count: int = 0
        self._log_collapsed: bool = False

        self._bridge = _WorkerBridge()
        self._bridge.step_signal.connect(self._on_step_report)
        self._bridge.info_signal.connect(self._append_log)
        self._bridge.error_signal.connect(self._on_worker_error)
        self._bridge.stopped_signal.connect(self._on_worker_stopped)
        self._bridge.connect_done_signal.connect(self._on_connect_finished)
        self._bridge.refresh_done_signal.connect(self._on_refresh_finished)

        self._preview_timer = QTimer(self)
        self._preview_timer.setInterval(40)
        self._preview_timer.timeout.connect(self._on_preview_tick)

        self._autosave_timer = QTimer(self)
        self._autosave_timer.setSingleShot(True)
        self._autosave_timer.setInterval(800)
        self._autosave_timer.timeout.connect(self._perform_autosave)

        self._config_path = Path.home() / ".config" / "ios_klickr" / "settings.json"
        self._build_ui()
        self._auto_load_last_scenario()

    def _make_toolbar_divider(self) -> QFrame:
        div = QFrame()
        div.setObjectName("toolbarDivider")
        div.setFixedSize(1, 22)
        return div

    def _build_ui(self) -> None:
        self.setStyleSheet(APP_STYLESHEET)
        root = QWidget()
        root.setObjectName("rootWidget")
        self.setCentralWidget(root)
        main_layout = QVBoxLayout(root)
        self._main_layout = main_layout
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(8)

        # Top commercial 3-group toolbar inside rounded bar container
        self.toolbar_bar = QFrame()
        self.toolbar_bar.setObjectName("toolbarBar")
        toolbar = FlowLayout(self.toolbar_bar, margin=8, h_spacing=8, v_spacing=6)

        # Group 1: Device connection
        self.mode_combo = QComboBox()
        self.mode_combo.addItems(
            [
                "iPhone (USB WDA)",
                "iPhone (Wi-Fi WDA)",
                "Android (USB ADB)",
                "Android (Wi-Fi ADB)",
                "模擬裝置 (Mock 1179x2556)",
            ]
        )
        self.btn_connect = QPushButton("連線裝置")
        self.btn_connect.setObjectName("primaryBtn")

        # Group 2: Execution & Script menu
        self._div_exec = self._make_toolbar_divider()
        self.btn_run = QPushButton("▶ 開始執行")
        self.btn_run.setObjectName("runBtn")
        self.btn_stop = QPushButton("■ 停止")
        self.btn_stop.setObjectName("stopBtn")
        self.btn_stop.setEnabled(False)

        self.btn_script_menu = QPushButton("📂 腳本")
        self.script_menu = QMenu(self)
        self.act_import = QAction("匯入 Klick'r (.zip)...", self)
        self.act_save = QAction("💾 儲存 (覆寫目前腳本)", self)
        self.act_export = QAction("另存新檔 (.zip)...", self)
        self.script_menu.addAction(self.act_import)
        self.script_menu.addSeparator()
        self.script_menu.addAction(self.act_save)
        self.script_menu.addAction(self.act_export)
        self.btn_script_menu.setMenu(self.script_menu)

        # Group 3: Guard / Power / Control / View toggles & More menu
        self._div_toggles = self._make_toolbar_divider()
        self.btn_mhn_guard = QPushButton("🔒 僅限 MHN")
        self.btn_mhn_guard.setCheckable(True)
        self.btn_mhn_guard.setChecked(True)
        self.btn_mhn_guard.setToolTip("只允許在 MHN 前景執行自動點擊，並避開頂部 12% 通知橫幅區（手動滑鼠操作不受限）")
        self.btn_power_save = QPushButton("🔋 省電")
        self.btn_power_save.setCheckable(True)
        self.btn_power_save.setToolTip("切換為 12 FPS 省電預覽串流，降低手機發熱且不影響點擊")
        self.btn_remote_ctrl = QPushButton("🖱 滑鼠控")
        self.btn_remote_ctrl.setCheckable(True)
        self.btn_remote_ctrl.setToolTip("開啟後可在左側畫面直接左鍵點擊或拖曳操控手機")
        self.btn_toggle_panel = QPushButton("◧ 收合編輯")
        self.btn_toggle_panel.setToolTip("收合右側編輯區，切換為精簡掛機視窗")
        self.btn_mini_mode = QPushButton("🕵 迷你小窗")
        self.btn_mini_mode.setToolTip("切換為無邊框低調迷你小窗模式 (Ctrl+M)")

        self.btn_more_menu = QPushButton("⋯ 更多")
        self.more_menu = QMenu(self)
        self.act_usb_check = QAction("檢查 USB / WDA 狀態", self)
        self.act_refresh = QAction("🔄 強制刷新畫面", self)
        self.act_toggle_preview = QAction("👁 隱藏畫面預覽", self)
        self.preview_scale_menu = QMenu("🔍 預覽大小", self)
        self._scale_group = QActionGroup(self)
        self._scale_group.setExclusive(True)
        self.act_scale_100 = QAction("100% 適應視窗", self, checkable=True)
        self.act_scale_65 = QAction("65% 中型預覽", self, checkable=True)
        self.act_scale_40 = QAction("40% 低調小圖", self, checkable=True)
        self.act_scale_100.setChecked(True)
        for act in (self.act_scale_100, self.act_scale_65, self.act_scale_40):
            self._scale_group.addAction(act)
            self.preview_scale_menu.addAction(act)
        self.act_stealth_gray = QAction("🌑 低調灰階顯示", self, checkable=True)
        self.more_menu.addAction(self.act_usb_check)
        self.more_menu.addAction(self.act_refresh)
        self.more_menu.addSeparator()
        self.more_menu.addMenu(self.preview_scale_menu)
        self.more_menu.addAction(self.act_stealth_gray)
        self.more_menu.addAction(self.act_toggle_preview)
        self.btn_more_menu.setMenu(self.more_menu)

        for w in (
            self.mode_combo,
            self.btn_connect,
            self._div_exec,
            self.btn_run,
            self.btn_stop,
            self.btn_script_menu,
            self._div_toggles,
            self.btn_mhn_guard,
            self.btn_power_save,
            self.btn_remote_ctrl,
            self.btn_toggle_panel,
            self.btn_mini_mode,
            self.btn_more_menu,
        ):
            toolbar.addWidget(w)
        main_layout.addWidget(self.toolbar_bar)

        # Main workspace splitter (Left: iPhone live screen, Right: 3-zone editor)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        main_layout.addWidget(self.splitter, stretch=1)

        # Left screen mirror
        self.left_box = QWidget()
        self.left_box.setMinimumWidth(0)
        left_layout = QVBoxLayout(self.left_box)
        self._left_layout = left_layout
        left_layout.setContentsMargins(2, 2, 2, 2)
        left_layout.setSpacing(6)
        self.canvas = ScreenCanvas()
        left_layout.addWidget(self.canvas, stretch=1)
        self.splitter.addWidget(self.left_box)

        # Right 3-zone editor (Top: Events, Mid: Condition/Action Tabs, Bottom: Collapsible Log)
        self.right_box = QWidget()
        self.right_box.setObjectName("rightBox")
        self.right_box.setMinimumWidth(0)
        right_layout = QVBoxLayout(self.right_box)
        right_layout.setContentsMargins(4, 2, 4, 2)
        right_layout.setSpacing(8)

        self.right_splitter = QSplitter(Qt.Orientation.Vertical)
        self.right_splitter.addWidget(self._build_event_group())

        self.detail_tabs = QTabWidget()
        self.detail_tabs.addTab(self._build_condition_panel(), "條件設定 (0)")
        self.detail_tabs.addTab(self._build_action_panel(), "動作設定 (0)")
        self.right_splitter.addWidget(self.detail_tabs)
        self.right_splitter.addWidget(self._build_log_panel())
        self.right_splitter.setStretchFactor(0, 3)
        self.right_splitter.setStretchFactor(1, 2)
        self.right_splitter.setStretchFactor(2, 1)
        self.right_splitter.setSizes([310, 220, 140])
        right_layout.addWidget(self.right_splitter, stretch=1)

        self.right_scroll = QScrollArea()
        self.right_scroll.setWidgetResizable(True)
        self.right_scroll.setMinimumWidth(0)
        self.right_scroll.setWidget(self.right_box)
        self.splitter.addWidget(self.right_scroll)
        self.splitter.setSizes([460, 820])

        # Bottom commercial status dashboard bar
        self.footer_bar = QFrame()
        self.footer_bar.setObjectName("footerStatusBar")
        footer_layout = QHBoxLayout(self.footer_bar)
        footer_layout.setContentsMargins(10, 5, 10, 5)
        footer_layout.setSpacing(10)
        self.status_label = QLabel("● 尚未連線")
        self.status_label.setObjectName("statusBarLabel")
        self.connect_progress = QProgressBar()
        self.connect_progress.setRange(0, 100)
        self.connect_progress.setValue(0)
        self.connect_progress.setFormat("%p%")
        self.connect_progress.setFixedWidth(170)
        self.connect_progress.setVisible(False)
        self.script_status_label = QLabel("📄 尚未載入腳本")
        self.script_status_label.setObjectName("scriptStatusLabel")
        self.trigger_count_label = QLabel("⚡ 觸發 0 次")
        self.trigger_count_label.setObjectName("triggerCountLabel")
        footer_layout.addWidget(self.status_label, stretch=1)
        footer_layout.addWidget(self.connect_progress)
        footer_layout.addWidget(self.script_status_label)
        footer_layout.addWidget(self.trigger_count_label)
        main_layout.addWidget(self.footer_bar)

        self._expanded_width = 1280
        self._expanded_height = 840
        self._panel_collapsed = False
        self._preview_hidden = False
        self._mini_mode = False
        self._prev_panel_collapsed = False
        self._mini_opacity_levels = (0.75, 0.45, 1.0)
        self._mini_opacity_idx = 0
        self._mini_pinned = False
        self._mini_geometry: Optional[list[int]] = None
        self._normal_geometry: Optional[tuple[int, int, int, int]] = None
        self._mini_resize_edge = 0
        self._mini_resize_origin: Optional[tuple[QPoint, tuple[int, int]]] = None
        self._preview_scale: float = 1.0
        self._stealth_grayscale: bool = False
        self.setMinimumSize(220, 60)

        self._mini_overlay = _MiniControlOverlay(self, self.left_box)
        self._mini_overlay.hide()
        self.canvas.installEventFilter(self)
        self.left_box.installEventFilter(self)
        self._mini_shortcut = QShortcut(QKeySequence("Ctrl+M"), self)
        self._mini_shortcut.activated.connect(self._toggle_mini_mode)

        self._connect_signals()

    def _build_event_group(self) -> QFrame:
        ev_card = QFrame()
        ev_card.setObjectName("cardPanel")
        ev_layout = QVBoxLayout(ev_card)
        ev_layout.setContentsMargins(10, 8, 10, 10)
        ev_layout.setSpacing(8)

        ev_header = QHBoxLayout()
        ev_header.setSpacing(8)
        ev_title = QLabel("事件列表")
        ev_title.setObjectName("sectionTitle")
        ev_hint = QLabel("拖曳調整優先順序 · 雙擊切換啟用 / 停用")
        ev_hint.setObjectName("mutedHint")
        ev_header.addWidget(ev_title)
        ev_header.addWidget(ev_hint)
        ev_header.addStretch(1)
        ev_layout.addLayout(ev_header)

        ev_btns = FlowLayout(margin=0, h_spacing=6, v_spacing=6)
        self.btn_ev_add = QPushButton("＋ 新增事件")
        self.btn_ev_dup = QPushButton("複製")
        self.btn_ev_toggle = QPushButton("啟用 / 停用")
        self.btn_ev_toggle.setToolTip("切換此事件是否啟用（也可直接雙擊事件列）")
        self.btn_ev_up = QPushButton("↑ 上移")
        self.btn_ev_down = QPushButton("↓ 下移")
        self.btn_ev_del = QPushButton("🗑 刪除")
        self.btn_ev_del.setObjectName("dangerBtn")
        for b in (
            self.btn_ev_add,
            self.btn_ev_dup,
            self.btn_ev_toggle,
            self.btn_ev_up,
            self.btn_ev_down,
            self.btn_ev_del,
        ):
            ev_btns.addWidget(b)
        ev_layout.addLayout(ev_btns)

        self.event_list = DraggableEventList()
        self.event_list.setToolTip("直接拖曳可調整優先順序；雙擊任一事件可快速切換「啟用 / 停用」")
        ev_layout.addWidget(self.event_list, stretch=1)

        ev_props = FlowLayout(margin=0, h_spacing=8, v_spacing=6)
        ev_props.addWidget(QLabel("事件名稱:"))
        self.ev_name_edit = QLineEdit()
        self.ev_name_edit.setMinimumWidth(145)
        self.ev_name_edit.setPlaceholderText("輸入事件名稱")
        self.ev_op_combo = QComboBox()
        self.ev_op_combo.addItems(["全部條件 (AND)", "任一條件 (OR)"])
        self.ev_cooldown_spin = QSpinBox()
        self.ev_cooldown_spin.setRange(0, 600000)
        self.ev_cooldown_spin.setSingleStep(100)
        self.ev_cooldown_spin.setMinimumWidth(86)
        self.ev_keep_chk = QCheckBox("觸發後繼續偵測")
        ev_props.addWidget(self.ev_name_edit)
        ev_props.addWidget(self.ev_op_combo)
        ev_props.addWidget(QLabel("冷卻(ms):"))
        ev_props.addWidget(self.ev_cooldown_spin)
        ev_props.addWidget(self.ev_keep_chk)
        ev_layout.addLayout(ev_props)
        return ev_card

    def _build_condition_panel(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("detailTabPanel")
        cond_layout = QVBoxLayout(panel)
        cond_layout.setContentsMargins(4, 4, 4, 4)
        cond_layout.setSpacing(10)

        cond_top = QHBoxLayout()
        cond_top.setSpacing(6)
        self.btn_cond_prev = QPushButton("◀")
        self.btn_cond_prev.setFixedWidth(32)
        self.btn_cond_prev.setToolTip("上一個條件")
        self.cond_combo = QComboBox()
        self.btn_cond_next = QPushButton("▶")
        self.btn_cond_next.setFixedWidth(32)
        self.btn_cond_next.setToolTip("下一個條件")
        self.cond_count_label = QLabel("0 / 0")
        self.btn_cond_add = QPushButton("＋ 框選新增")
        self.btn_cond_del = QPushButton("🗑 刪除")
        self.btn_cond_del.setObjectName("dangerBtn")
        cond_top.addWidget(self.btn_cond_prev)
        cond_top.addWidget(self.cond_combo, stretch=1)
        cond_top.addWidget(self.btn_cond_next)
        cond_top.addWidget(self.cond_count_label)
        cond_top.addWidget(self.btn_cond_add)
        cond_top.addWidget(self.btn_cond_del)
        cond_layout.addLayout(cond_top)

        cond_body = QHBoxLayout()
        cond_body.setSpacing(12)
        self.cond_thumb = _ClickableThumb("無條件縮圖")
        self.cond_thumb.setFixedSize(82, 82)
        self.cond_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cond_thumb.setToolTip("點擊檢視完整大圖與條件細節")
        self.cond_thumb.setStyleSheet(
            "QLabel { background-color: #0C121B; border: 1px solid #2B384C; border-radius: 8px; color: #64748B; }"
            "QLabel:hover { border: 1px solid #F97316; }"
        )
        cond_body.addWidget(self.cond_thumb, alignment=Qt.AlignmentFlag.AlignTop)

        cond_fields = QVBoxLayout()
        cond_fields.setSpacing(8)
        cond_ctrl = FlowLayout(margin=0, h_spacing=8, v_spacing=6)
        self.cond_name_edit = QLineEdit()
        self.cond_name_edit.setMinimumWidth(130)
        self.cond_name_edit.setPlaceholderText("條件名稱")
        self.cond_should_combo = QComboBox()
        self.cond_should_combo.addItems(["出現時觸發", "消失時觸發"])
        self.threshold_spin = QSpinBox()
        self.threshold_spin.setRange(0, 100)
        self.threshold_spin.setMinimumWidth(72)
        self.btn_recapture = QPushButton("📷 重拍圖片")
        for w in (
            self.cond_name_edit,
            self.cond_should_combo,
            QLabel("誤差(%):"),
            self.threshold_spin,
            self.btn_recapture,
        ):
            cond_ctrl.addWidget(w)
        cond_fields.addLayout(cond_ctrl)

        cond_area_row = FlowLayout(margin=0, h_spacing=8, v_spacing=6)
        self.det_type_combo = QComboBox()
        self.det_type_combo.addItems(["精確位置 (EXACT)", "全螢幕 (WHOLE)", "指定區域 (IN_AREA)"])
        self.btn_search_area = QPushButton("📐 框選搜尋區域")
        self.btn_apply_default_area = QPushButton("📌 套用預設區域")
        for w in (
            QLabel("比對範圍:"),
            self.det_type_combo,
            self.btn_search_area,
            self.btn_apply_default_area,
        ):
            cond_area_row.addWidget(w)
        cond_fields.addLayout(cond_area_row)
        cond_fields.addStretch(1)
        cond_body.addLayout(cond_fields, stretch=1)
        cond_layout.addLayout(cond_body, stretch=1)
        return panel

    def _build_action_panel(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("detailTabPanel")
        act_layout = QVBoxLayout(panel)
        act_layout.setContentsMargins(4, 4, 4, 4)
        act_layout.setSpacing(10)

        act_top = QHBoxLayout()
        act_top.setSpacing(6)
        self.btn_act_prev = QPushButton("◀")
        self.btn_act_prev.setFixedWidth(32)
        self.btn_act_prev.setToolTip("上一個動作")
        self.act_combo = QComboBox()
        self.btn_act_next = QPushButton("▶")
        self.btn_act_next.setFixedWidth(32)
        self.btn_act_next.setToolTip("下一個動作")
        self.act_count_label = QLabel("0 / 0")
        act_top.addWidget(self.btn_act_prev)
        act_top.addWidget(self.act_combo, stretch=1)
        act_top.addWidget(self.btn_act_next)
        act_top.addWidget(self.act_count_label)
        act_layout.addLayout(act_top)

        act_manage = FlowLayout(margin=0, h_spacing=6, v_spacing=6)
        self.btn_act_add_click = QPushButton("＋ 點擊")
        self.btn_act_add_swipe = QPushButton("＋ 滑動")
        self.btn_act_add_pause = QPushButton("＋ 等待")
        self.btn_act_up = QPushButton("↑ 上移")
        self.btn_act_down = QPushButton("↓ 下移")
        self.btn_act_del = QPushButton("🗑 刪除")
        self.btn_act_del.setObjectName("dangerBtn")
        for b in (
            self.btn_act_add_click,
            self.btn_act_add_swipe,
            self.btn_act_add_pause,
            self.btn_act_up,
            self.btn_act_down,
            self.btn_act_del,
        ):
            act_manage.addWidget(b)
        act_layout.addLayout(act_manage)

        act_ctrl = FlowLayout(margin=0, h_spacing=8, v_spacing=6)
        self.act_click_mode_combo = QComboBox()
        self.act_click_mode_combo.addItems(["點在條件圖上", "點指定座標"])
        self.btn_pick_point = QPushButton("🎯 指定點擊座標")
        self.btn_pick_swipe = QPushButton("✏️ 畫滑動路徑")
        self.act_dur_label = QLabel("時長(ms):")
        self.act_dur_spin = QSpinBox()
        self.act_dur_spin.setRange(1, 60000)
        self.act_dur_spin.setSingleStep(50)
        self.act_dur_spin.setMinimumWidth(86)
        self.act_info_label = QLabel("")
        for w in (
            self.act_click_mode_combo,
            self.btn_pick_point,
            self.btn_pick_swipe,
            self.act_dur_label,
            self.act_dur_spin,
            self.act_info_label,
        ):
            act_ctrl.addWidget(w)
        act_layout.addLayout(act_ctrl)
        act_layout.addStretch(1)
        return panel

    def _build_log_panel(self) -> QFrame:
        self.log_panel = QFrame()
        self.log_panel.setObjectName("cardPanel")
        log_layout = QVBoxLayout(self.log_panel)
        log_layout.setContentsMargins(10, 8, 10, 8)
        log_layout.setSpacing(6)

        header = QHBoxLayout()
        header.setSpacing(6)
        title = QLabel("即時偵錯日誌")
        title.setObjectName("sectionTitle")
        self.btn_log_clear = QPushButton("🗑 清空")
        self.btn_log_clear.setObjectName("subtleBtn")
        self.btn_log_toggle = QPushButton("▾ 收合")
        self.btn_log_toggle.setObjectName("subtleBtn")
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(self.btn_log_clear)
        header.addWidget(self.btn_log_toggle)
        log_layout.addLayout(header)

        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(72)
        log_layout.addWidget(self.log_view, stretch=1)
        return self.log_panel

    def _connect_signals(self) -> None:
        self.act_usb_check.triggered.connect(self._on_usb_check)
        self.btn_connect.clicked.connect(self._on_connect)
        self.act_refresh.triggered.connect(self._on_refresh_frame)
        self.act_import.triggered.connect(self._on_import_zip)
        self.act_save.triggered.connect(self._on_save_zip)
        self.act_export.triggered.connect(self._on_export_zip)
        self.btn_run.clicked.connect(self._on_start)
        self.btn_stop.clicked.connect(self._on_stop)
        self.btn_power_save.toggled.connect(self._on_power_save_toggled)
        self.btn_remote_ctrl.toggled.connect(self._on_remote_ctrl_toggled)
        self.btn_mhn_guard.toggled.connect(self._on_mhn_guard_toggled)
        self.act_toggle_preview.triggered.connect(self._on_toggle_preview)
        self.act_scale_100.triggered.connect(lambda: self._set_preview_scale(1.0))
        self.act_scale_65.triggered.connect(lambda: self._set_preview_scale(0.65))
        self.act_scale_40.triggered.connect(lambda: self._set_preview_scale(0.40))
        self.act_stealth_gray.toggled.connect(self._on_stealth_gray_toggled)
        self.btn_toggle_panel.clicked.connect(self._on_toggle_right_panel)
        self.btn_mini_mode.clicked.connect(self._toggle_mini_mode)
        self._mini_overlay.btn_remote.clicked.connect(self._on_mini_remote_clicked)
        self._mini_overlay.btn_gray.clicked.connect(self._on_mini_gray_clicked)
        self._mini_overlay.btn_opacity.clicked.connect(self._on_mini_opacity_cycle)
        self._mini_overlay.btn_pin.clicked.connect(self._on_mini_pin_toggled)
        self._mini_overlay.btn_minimize.clicked.connect(self.showMinimized)
        self._mini_overlay.btn_restore.clicked.connect(self._toggle_mini_mode)
        self.btn_log_clear.clicked.connect(self.log_view.clear)
        self.btn_log_toggle.clicked.connect(self._on_toggle_log_panel)

        self.event_list.currentRowChanged.connect(self._on_event_selected)
        self.event_list.itemDoubleClicked.connect(lambda _: self._on_ev_toggle())
        self.event_list.reordered.connect(self._on_events_reordered)
        self.btn_ev_add.clicked.connect(self._on_ev_add)
        self.btn_ev_dup.clicked.connect(self._on_ev_dup)
        self.btn_ev_toggle.clicked.connect(self._on_ev_toggle)
        self.btn_ev_up.clicked.connect(lambda: self._on_ev_move(-1))
        self.btn_ev_down.clicked.connect(lambda: self._on_ev_move(1))
        self.btn_ev_del.clicked.connect(self._on_ev_del)
        self.ev_name_edit.textEdited.connect(self._on_ev_props_changed)
        self.ev_op_combo.currentIndexChanged.connect(self._on_ev_props_changed)
        self.ev_cooldown_spin.valueChanged.connect(self._on_ev_props_changed)
        self.ev_keep_chk.toggled.connect(self._on_ev_props_changed)

        self.cond_combo.currentIndexChanged.connect(self._on_condition_selected)
        self.btn_cond_prev.clicked.connect(lambda: self._step_combo(self.cond_combo, -1))
        self.btn_cond_next.clicked.connect(lambda: self._step_combo(self.cond_combo, 1))
        self.btn_cond_add.clicked.connect(self._on_cond_add_clicked)
        self.btn_cond_del.clicked.connect(self._on_cond_del_clicked)
        self.cond_name_edit.textEdited.connect(self._on_cond_props_changed)
        self.cond_should_combo.currentIndexChanged.connect(self._on_cond_props_changed)
        self.threshold_spin.valueChanged.connect(self._on_threshold_changed)
        self.det_type_combo.currentIndexChanged.connect(self._on_det_type_changed)
        self.btn_recapture.clicked.connect(self._on_recapture_clicked)
        self.cond_thumb.clicked.connect(self._on_inspect_condition)
        self.btn_search_area.clicked.connect(self._on_search_area_clicked)
        self.btn_apply_default_area.clicked.connect(self._on_apply_default_area_clicked)

        self.act_combo.currentIndexChanged.connect(self._on_action_selected)
        self.btn_act_prev.clicked.connect(lambda: self._step_combo(self.act_combo, -1))
        self.btn_act_next.clicked.connect(lambda: self._step_combo(self.act_combo, 1))
        self.btn_act_add_click.clicked.connect(lambda: self._on_act_add("CLICK"))
        self.btn_act_add_swipe.clicked.connect(lambda: self._on_act_add("SWIPE"))
        self.btn_act_add_pause.clicked.connect(lambda: self._on_act_add("PAUSE"))
        self.btn_act_up.clicked.connect(lambda: self._on_act_move(-1))
        self.btn_act_down.clicked.connect(lambda: self._on_act_move(1))
        self.btn_act_del.clicked.connect(self._on_act_del)
        self.act_click_mode_combo.currentIndexChanged.connect(self._on_act_props_changed)
        self.act_dur_spin.valueChanged.connect(self._on_act_props_changed)
        self.btn_pick_point.clicked.connect(self._on_pick_point_clicked)
        self.btn_pick_swipe.clicked.connect(self._on_pick_swipe_clicked)

        self.canvas.roi_selected.connect(self._on_roi_captured)
        self.canvas.point_picked.connect(self._on_point_captured)
        self.canvas.swipe_picked.connect(self._on_swipe_captured)
        self.canvas.remote_tap.connect(self._on_remote_tap)
        self.canvas.remote_swipe.connect(self._on_remote_swipe)
        self._bridge.connect_progress_signal.connect(self._on_connect_progress)
        self._bridge.install_done_signal.connect(self._on_wda_install_finished)

    def _on_power_save_toggled(self, checked: bool) -> None:
        fps = 12 if checked else 45
        if isinstance(self._device, WDAClient):
            self._device.set_stream_fps(fps)
        self._append_log(
            f"🔋 已切換為{'省電串流模式 (12 FPS，不影響點擊)' if checked else '流暢預覽模式 (45 FPS)'}"
        )

    def _on_remote_ctrl_toggled(self, checked: bool) -> None:
        self.canvas.set_remote_control(checked)
        self._mini_overlay.btn_remote.setChecked(checked)
        self._append_log(
            f"🖱 滑鼠遠控手機：{'已開啟（左鍵點擊／拖曳滑動手機）' if checked else '已關閉'}"
        )

    def _on_remote_tap(self, x: int, y: int) -> None:
        dev = self._device
        if not dev:
            return
        threading.Thread(target=lambda: self._safe_remote_action(lambda: dev.tap(x, y, 60)), daemon=True).start()

    def _on_remote_swipe(self, fx: int, fy: int, tx: int, ty: int, dur: int) -> None:
        dev = self._device
        if not dev:
            return
        threading.Thread(
            target=lambda: self._safe_remote_action(lambda: dev.swipe(fx, fy, tx, ty, dur)),
            daemon=True,
        ).start()

    def _safe_remote_action(self, fn) -> None:  # noqa: ANN001
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            self._bridge.info_signal.emit(f"⚠ 滑鼠遠控失敗：{exc}")

    def _on_toggle_preview(self) -> None:
        """Hide or show the live screen panel so background clicking uses minimal CPU and space."""
        self._preview_hidden = not self._preview_hidden
        if self._preview_hidden:
            self._expanded_height = max(400, self.height())
            self._preview_timer.stop()
            self.canvas.setVisible(False)
            self.left_box.setVisible(False)
            self.act_toggle_preview.setText("👁 顯示畫面預覽")
            if self._panel_collapsed:
                self.resize(420, 90)
            else:
                self.resize(780, self.height())
        else:
            self.left_box.setVisible(True)
            self.canvas.setVisible(True)
            self.act_toggle_preview.setText("👁 隱藏畫面預覽")
            if isinstance(self._device, WDAClient):
                self._preview_timer.start()
            if self._panel_collapsed:
                self.resize(420, self._expanded_height)
            else:
                self.resize(self._expanded_width, self.height())

    def _on_toggle_log_panel(self) -> None:
        """Collapse or expand the bottom debug log panel inside right_splitter."""
        self._log_collapsed = not self._log_collapsed
        self.log_view.setVisible(not self._log_collapsed)
        self.btn_log_toggle.setText("▸ 展開" if self._log_collapsed else "▾ 收合")
        if self._log_collapsed:
            self.log_panel.setMaximumHeight(42)
        else:
            self.log_panel.setMaximumHeight(16777215)
            sizes = self.right_splitter.sizes()
            if len(sizes) == 3 and sizes[2] < 100:
                total = sum(sizes) or 670
                self.right_splitter.setSizes([int(total * 0.46), int(total * 0.34), max(120, int(total * 0.20))])

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        if self._mini_mode:
            self._update_mini_overlay_geometry()
            return
        if hasattr(self, "splitter") and not self._preview_hidden and not self._panel_collapsed:
            target = (
                Qt.Orientation.Vertical
                if event.size().width() < 900
                else Qt.Orientation.Horizontal
            )
            if self.splitter.orientation() != target:
                self.splitter.setOrientation(target)

    def _update_mini_overlay_geometry(self) -> None:
        w = max(100, self.left_box.width() - 4)
        self._mini_overlay.setGeometry(2, 2, w, 28)
        self._mini_overlay.raise_()

    def _on_mini_remote_clicked(self, checked: bool) -> None:
        self.btn_remote_ctrl.setChecked(checked)

    def _on_mini_gray_clicked(self, checked: bool) -> None:
        self.act_stealth_gray.setChecked(checked)

    def _on_stealth_gray_toggled(self, checked: bool) -> None:
        self._stealth_grayscale = bool(checked)
        self._mini_overlay.btn_gray.setChecked(self._stealth_grayscale)
        self.canvas.set_stealth_grayscale(self._stealth_grayscale)
        self._save_settings()

    def _set_preview_scale(self, scale: float, *, save: bool = True) -> None:
        scale = max(0.40, min(1.0, float(scale)))
        self._preview_scale = scale
        if scale >= 0.90:
            self.act_scale_100.setChecked(True)
        elif scale >= 0.55:
            self.act_scale_65.setChecked(True)
        else:
            self.act_scale_40.setChecked(True)
        if not self._mini_mode:
            self.canvas.set_preview_scale(scale)
            if not self._panel_collapsed and not self._preview_hidden:
                total = sum(self.splitter.sizes()) or max(600, self.width())
                left_w = 460 if scale >= 0.90 else (300 if scale >= 0.55 else 200)
                left_w = min(left_w, max(160, int(total * 0.45)))
                self.splitter.setSizes([left_w, max(200, total - left_w)])
        if save:
            self._save_settings()

    def _on_mini_opacity_cycle(self) -> None:
        self._mini_opacity_idx = (self._mini_opacity_idx + 1) % len(self._mini_opacity_levels)
        pct = int(round(self._mini_opacity_levels[self._mini_opacity_idx] * 100))
        self._mini_overlay.btn_opacity.setToolTip(f"切換透明度 (目前 {pct}%)")
        if self._mini_mode:
            self.setWindowOpacity(self._mini_opacity_levels[self._mini_opacity_idx])

    def _on_mini_pin_toggled(self, checked: bool) -> None:
        self._mini_pinned = checked
        if self._mini_mode:
            self._apply_mini_window_flags(True)

    def _apply_mini_window_flags(self, mini: bool) -> None:
        was_visible = self.isVisible()
        flags = self.windowFlags()
        if mini:
            flags |= Qt.WindowType.FramelessWindowHint
            if self._mini_pinned:
                flags |= Qt.WindowType.WindowStaysOnTopHint
            else:
                flags &= ~Qt.WindowType.WindowStaysOnTopHint
        else:
            flags &= ~Qt.WindowType.FramelessWindowHint
            flags &= ~Qt.WindowType.WindowStaysOnTopHint
        if flags != self.windowFlags():
            self.setWindowFlags(flags)
            if was_visible:
                self.show()

    def _toggle_mini_mode(self) -> None:
        """Toggle between normal full UI and frameless stealth mini window."""
        if not self._mini_mode:
            self._mini_mode = True
            self._normal_geometry = (self.x(), self.y(), self.width(), self.height())
            self._prev_panel_collapsed = self._panel_collapsed
            if self._preview_hidden:
                self._preview_hidden = False
                self.left_box.setVisible(True)
                self.canvas.setVisible(True)
                self.act_toggle_preview.setText("👁 隱藏畫面預覽")
                if isinstance(self._device, WDAClient):
                    self._preview_timer.start()

            self.toolbar_bar.setVisible(False)
            self.right_scroll.setVisible(False)
            self.right_box.setVisible(False)
            self.footer_bar.setVisible(False)
            self._main_layout.setContentsMargins(2, 2, 2, 2)
            self._left_layout.setContentsMargins(0, 0, 0, 0)
            self.setMinimumSize(120, 250)
            self.canvas.setMinimumSize(100, 180)
            self.canvas.set_preview_scale(1.0)
            self._mini_overlay.btn_remote.setChecked(self.btn_remote_ctrl.isChecked())
            self._mini_overlay.btn_gray.setChecked(self._stealth_grayscale)
            self._mini_overlay.btn_pin.setChecked(self._mini_pinned)
            self._apply_mini_window_flags(True)
            self.setWindowOpacity(self._mini_opacity_levels[self._mini_opacity_idx])

            if self._mini_geometry and len(self._mini_geometry) == 4:
                mx, my, mw, mh = self._mini_geometry
                self.setGeometry(mx, my, max(120, mw), max(250, mh))
            else:
                self.resize(190, 400)
            self._update_mini_overlay_geometry()
            self._mini_overlay.hide()
        else:
            self._mini_geometry = [self.x(), self.y(), self.width(), self.height()]
            self._save_settings()
            self._mini_mode = False
            self._mini_resize_edge = 0
            self._mini_resize_origin = None
            self._mini_overlay.hide()
            self.setWindowOpacity(1.0)
            self._apply_mini_window_flags(False)
            self._main_layout.setContentsMargins(10, 10, 10, 10)
            self._left_layout.setContentsMargins(2, 2, 2, 2)
            self.setMinimumSize(220, 60)
            self.canvas.setMinimumSize(180, 320)
            self.canvas.set_preview_scale(self._preview_scale)
            self.toolbar_bar.setVisible(True)
            self.footer_bar.setVisible(True)
            if not self._prev_panel_collapsed:
                self.right_scroll.setVisible(True)
                self.right_box.setVisible(True)
            if self._normal_geometry is not None:
                self.setGeometry(*self._normal_geometry)

    def eventFilter(self, watched, event) -> bool:  # type: ignore[override]
        if self._mini_mode and watched in (self.canvas, self.left_box):
            etype = event.type()
            if etype == QEvent.Type.MouseMove:
                pos = self.left_box.mapFromGlobal(event.globalPosition().toPoint())
                w, h = self.left_box.width(), self.left_box.height()
                if self._mini_resize_origin is not None:
                    start_gpos, (sw, sh) = self._mini_resize_origin
                    delta = event.globalPosition().toPoint() - start_gpos
                    nw = max(120, sw + delta.x()) if (self._mini_resize_edge & 1) else self.width()
                    nh = max(250, sh + delta.y()) if (self._mini_resize_edge & 2) else self.height()
                    self.resize(nw, nh)
                    return True
                edge = (1 if pos.x() >= w - 7 else 0) | (2 if pos.y() >= h - 7 else 0)
                if edge == 3:
                    self.canvas.setCursor(Qt.CursorShape.SizeFDiagCursor)
                elif edge == 1:
                    self.canvas.setCursor(Qt.CursorShape.SizeHorCursor)
                elif edge == 2:
                    self.canvas.setCursor(Qt.CursorShape.SizeVerCursor)
                elif watched is self.canvas:
                    self.canvas.setCursor(
                        Qt.CursorShape.PointingHandCursor
                        if self.btn_remote_ctrl.isChecked()
                        else Qt.CursorShape.ArrowCursor
                    )
                if 0 <= pos.y() <= 34 and 0 <= pos.x() <= w:
                    self._update_mini_overlay_geometry()
                    self._mini_overlay.show()
                elif pos.y() > 42 and self._mini_overlay._drag_offset is None:
                    self._mini_overlay.hide()
            elif etype == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                pos = self.left_box.mapFromGlobal(event.globalPosition().toPoint())
                w, h = self.left_box.width(), self.left_box.height()
                edge = (1 if pos.x() >= w - 7 else 0) | (2 if pos.y() >= h - 7 else 0)
                if edge:
                    self._mini_resize_edge = edge
                    self._mini_resize_origin = (
                        event.globalPosition().toPoint(),
                        (self.width(), self.height()),
                    )
                    return True
            elif etype == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                if self._mini_resize_origin is not None:
                    self._mini_resize_origin = None
                    self._mini_resize_edge = 0
                    self._mini_geometry = [self.x(), self.y(), self.width(), self.height()]
                    self._save_settings()
                    return True
            elif etype == QEvent.Type.Leave:
                if self._mini_resize_origin is None and not self.left_box.underMouse():
                    self._mini_overlay.hide()
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if self._mini_mode and event.key() == Qt.Key.Key_Escape:
            self.showMinimized()
            event.accept()
            return
        super().keyPressEvent(event)

    def _on_toggle_right_panel(self) -> None:
        """Collapse or expand the right editor panel and allow compact window resizing."""
        compact_hide = (
            self.mode_combo,
            self._div_exec,
            self.btn_script_menu,
            self._div_toggles,
            self.btn_power_save,
        )
        if not self._panel_collapsed:
            self._panel_collapsed = True
            self._expanded_width = max(800, self.width())
            self.right_scroll.setVisible(False)
            self.right_box.setVisible(False)
            self.btn_toggle_panel.setText("◨ 展開編輯")
            for w in compact_hide:
                w.setVisible(False)
            if self._preview_hidden:
                self.resize(420, 90)
            else:
                self.resize(420, self.height())
        else:
            self._panel_collapsed = False
            for w in compact_hide:
                w.setVisible(True)
            self.right_scroll.setVisible(True)
            self.right_box.setVisible(True)
            self.btn_toggle_panel.setText("◧ 收合編輯")
            self.resize(self._expanded_width, max(self.height(), self._expanded_height if not self._preview_hidden else self.height()))

    def _append_log(self, msg: str) -> None:
        self.log_view.append(msg)

    def _ensure_scenario(self) -> Scenario:
        if self._scenario is None:
            w, h = self._device.screen_size if self._device else (1290, 2796)
            self._scenario = Scenario(id=1, name="新腳本", version=21, screen_width=w, screen_height=h)
        return self._scenario

    def _pick_from_list_dialog(self, title: str, prompt: str, items: list[str]) -> Optional[int]:
        """Show an expanded list dialog so all detected devices are visible at once."""
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.setMinimumWidth(460)
        layout = QVBoxLayout(dlg)
        layout.setSpacing(10)
        layout.addWidget(QLabel(prompt))
        lw = QListWidget()
        lw.addItems(items)
        lw.setCurrentRow(0)
        lw.setMinimumHeight(min(220, max(90, len(items) * 38 + 12)))
        lw.itemDoubleClicked.connect(lambda _: dlg.accept())
        layout.addWidget(lw)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        layout.addWidget(btns)
        if dlg.exec() == QDialog.DialogCode.Accepted and lw.currentRow() >= 0:
            return lw.currentRow()
        return None

    def _choose_usb_device(self, devices: list[ConnectedDevice]) -> Optional[ConnectedDevice]:
        if len(devices) == 1:
            return devices[0]
        labels = [f"📱 {d.name}  ({d.udid})" for d in devices]
        idx = self._pick_from_list_dialog(
            "選擇要連線的 USB iPhone",
            f"偵測到 {len(devices)} 支 USB iPhone，請雙擊或選擇要連線的裝置：",
            labels,
        )
        return devices[idx] if idx is not None else None

    def _choose_wifi_device(self, wifi_devs: list[tuple[str, str]]) -> Optional[tuple[str, str]]:
        if len(wifi_devs) == 1:
            return wifi_devs[0]
        labels = []
        for udid, ip in wifi_devs:
            name = self._connector.get_device_name(udid)
            prefix = f"📱 {name} — " if name else "📱 "
            labels.append(f"{prefix}Wi-Fi {ip}  ({udid})")
        idx = self._pick_from_list_dialog(
            "選擇要連線的 Wi-Fi iPhone",
            f"偵測到 {len(wifi_devs)} 支 Wi-Fi iPhone，請雙擊或選擇要連線的裝置：",
            labels,
        )
        return wifi_devs[idx] if idx is not None else None

    def _start_wda_install(
        self,
        device: ConnectedDevice,
        auto_connect_after: bool = False,
        interactive_relogin: bool = False,
    ) -> None:
        ipa_path = self._connector.find_wda_ipa()
        if ipa_path is None:
            picked, _ = QFileDialog.getOpenFileName(
                self, "選擇 WebDriverAgentRunner-Runner.ipa", str(Path.home()), "IPA / ZIP (*.ipa *.zip)"
            )
            if not picked:
                return
            ipa_path = Path(picked)

        self._installing_device = device
        self.btn_connect.setEnabled(False)
        self.act_usb_check.setEnabled(False)
        self.connect_progress.setRange(0, 0)
        self.connect_progress.setVisible(True)
        self.status_label.setText(f"⏳ 正在為 {device.name} 簽名並安裝 WDA...")
        self._append_log(f"正在為「{device.name}」簽名並安裝 WDA（首次可能需要 1~2 分鐘）...")

        def _worker() -> None:
            ok, output = self._connector.install_wda(
                device.udid, ipa_path, interactive_relogin=interactive_relogin
            )
            self._bridge.install_done_signal.emit(ok, output, device if auto_connect_after else None)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_wda_install_finished(
        self, ok: bool, output: str, connect_device: Optional[ConnectedDevice]
    ) -> None:
        self.btn_connect.setEnabled(True)
        self.act_usb_check.setEnabled(True)
        self.connect_progress.setRange(0, 100)
        self.connect_progress.setVisible(False)
        if not ok:
            self.status_label.setText("WDA 安裝失敗")
            if any(k in output for k in ("session has expired", "Please log in", "尚未登入")):
                target_dev = connect_device or getattr(self, "_installing_device", None) or self._connected_usb_dev
                if target_dev is not None:
                    ans = QMessageBox.question(
                        self,
                        "Apple ID 登入已過期",
                        "Apple ID 登入工作階段已過期（需要輸入密碼與 6 位數雙重認證碼）。\n"
                        "是否立即開啟登入視窗重新驗證並安裝 WDA？",
                    )
                    if ans == QMessageBox.StandardButton.Yes:
                        self._start_wda_install(
                            target_dev, auto_connect_after=True, interactive_relogin=True
                        )
                        return
            QMessageBox.warning(
                self,
                "WDA 安裝失敗",
                f"無法自動安裝 WDA，請確認已登入 Apple ID 或網路連線正常：\n\n{output[-600:]}",
            )
            return
        self._append_log("✓ WDA 安裝完成！請確認手機「設定 → 一般 → VPN 與裝置管理」已信任開發者憑證。")
        QMessageBox.information(
            self,
            "WDA 安裝完成",
            "已成功簽名並安裝 WDA 到手機！\n如果是第一次安裝，請到手機「設定 → 一般 → VPN 與裝置管理」信任你的開發者憑證。",
        )
        if connect_device is not None:
            self._on_connect()

    def _maybe_offer_wda_install(self, device: ConnectedDevice, auto_connect_after: bool = False) -> bool:
        """Return True if WDA is already installed; otherwise offer one-click UI install and return False."""
        if self._connector.has_wda_installed(device.udid):
            return True
        ans = QMessageBox.question(
            self,
            "尚未安裝 WDA",
            f"偵測到「{device.name}」尚未安裝 WebDriverAgent (WDA)。\n是否立即由系統自動簽名並安裝到這支手機？",
        )
        if ans == QMessageBox.StandardButton.Yes:
            self._start_wda_install(device, auto_connect_after=auto_connect_after)
        return False

    def _on_usb_check(self) -> None:
        devices = self._connector.list_devices()
        wifi_devs = self._connector.discover_wifi_devices()
        adb_devs = self._adb_connector.list_devices()
        if not devices and not wifi_devs and not adb_devs:
            QMessageBox.information(
                self,
                "裝置檢查",
                "未偵測到 iPhone 或 Android 裝置。\n"
                "• iPhone：請確認已插線、解鎖手機並點擊「信任這台電腦」。\n"
                "• Android：請開啟「開發人員選項 → USB 偵錯」。",
            )
            return
        lines = []
        for d in devices:
            wda_ok = "已安裝" if self._connector.has_wda_installed(d.udid) else "尚未安裝"
            lines.append(
                f"【iPhone USB】{d.name} ({d.product_type}, iOS {d.ios_version})\n"
                f"UDID：{d.udid}\nWDA 狀態：{wda_ok}"
            )
        for udid, ip in wifi_devs:
            lines.append(f"【iPhone Wi-Fi】IP：{ip}\nUDID：{udid}")
        for ad in adb_devs:
            kind = "Android Wi-Fi" if ad.is_wifi else "Android USB"
            lines.append(f"【{kind}】{ad.model}\nSerial：{ad.serial}")
        QMessageBox.information(self, "已偵測到裝置", "\n\n".join(lines))
        for d in devices:
            if not self._connector.has_wda_installed(d.udid):
                self._maybe_offer_wda_install(d, auto_connect_after=False)
                break

    def _choose_adb_usb_device(self, devices: list[ADBDeviceInfo]) -> Optional[ADBDeviceInfo]:
        if len(devices) == 1:
            return devices[0]
        labels = [f"🤖 {d.model}  ({d.serial})" for d in devices]
        idx = self._pick_from_list_dialog(
            "選擇要連線的 Android USB 手機",
            f"偵測到 {len(devices)} 支 Android 手機，請雙擊或選擇要連線的裝置：",
            labels,
        )
        return devices[idx] if idx is not None else None

    def _choose_adb_wifi_target(self) -> Optional[tuple[Optional[str], str]]:
        """Return (existing_serial_or_None, ip_or_target) for Android Wi-Fi ADB."""
        online_wifi = [d for d in self._adb_connector.list_devices() if d.is_wifi]
        remembered = self._adb_connector.get_remembered_wifi_targets()
        options: list[tuple[Optional[str], str, str]] = []
        seen_ips: set[str] = set()
        for d in online_wifi:
            ip = d.serial.split(":", 1)[0]
            seen_ips.add(ip)
            options.append((d.serial, ip, f"🤖 {d.model} (已連線 {d.serial})"))
        for model, ip in remembered:
            if ip not in seen_ips:
                seen_ips.add(ip)
                options.append((None, ip, f"🤖 {model} (記憶 IP: {ip})"))

        if options:
            labels = [lbl for _, _, lbl in options] + ["➕ 手動輸入其他 IP 位址..."]
            idx = self._pick_from_list_dialog(
                "選擇 Android Wi-Fi 手機",
                "請雙擊或選擇要連線的 Android 裝置：",
                labels,
            )
            if idx is None:
                return None
            if idx < len(options):
                serial, ip, _ = options[idx]
                return (serial, ip)

        ip_text, ok = QInputDialog.getText(
            self,
            "連線 Android Wi-Fi ADB",
            "請輸入 Android 手機的 Wi-Fi IP（例如 10.10.52.88）：\n"
            "提示：先插 USB 線連過一次，程式會自動開啟無線除錯並記住 IP。",
        )
        ip_clean = ip_text.strip()
        return (None, ip_clean) if ok and ip_clean else None

    def _on_connect(self) -> None:
        self._preview_timer.stop()
        if isinstance(self._device, (WDAClient, ADBClient)):
            self._device.close()

        mode_idx = self.mode_combo.currentIndex()
        if mode_idx == 4 or "Mock" in self.mode_combo.currentText():
            self._device = MockDevice(1179, 2556)
            self.canvas.set_device_screen_size(1179, 2556)
            self.btn_run.setEnabled(True)
            self.btn_remote_ctrl.setEnabled(True)
            self.status_label.setText("已連線：Mock 裝置 (1179x2556)")
            self._append_log("已切換為模擬裝置 (1179x2556)")
            self._on_refresh_frame()
            self._ensure_scenario_matches_device()
            return

        selected_usb: Optional[ConnectedDevice] = None
        selected_wifi: Optional[tuple[str, str]] = None
        selected_adb_usb: Optional[ADBDeviceInfo] = None
        selected_adb_wifi: Optional[tuple[Optional[str], str]] = None

        if mode_idx == 2:
            if not self._adb_connector.is_available():
                QMessageBox.warning(self, "找不到 ADB", "系統找不到 `adb` 指令，請先安裝 Android Platform Tools。")
                return
            adb_devs = [d for d in self._adb_connector.list_devices() if not d.is_wifi]
            if not adb_devs:
                QMessageBox.warning(
                    self,
                    "找不到 Android USB 裝置",
                    "未偵測到 Android USB 手機。\n請確認手機已開啟「開發人員選項 → USB 偵錯」，並在手機上點「一律允許」。",
                )
                return
            selected_adb_usb = self._choose_adb_usb_device(adb_devs)
            if selected_adb_usb is None:
                return
        elif mode_idx == 3:
            if not self._adb_connector.is_available():
                QMessageBox.warning(self, "找不到 ADB", "系統找不到 `adb` 指令，請先安裝 Android Platform Tools。")
                return
            selected_adb_wifi = self._choose_adb_wifi_target()
            if selected_adb_wifi is None:
                return
        elif mode_idx == 1:
            wifi_devs = self._connector.discover_wifi_devices()
            if not wifi_devs:
                QMessageBox.warning(
                    self,
                    "找不到 Wi-Fi 裝置",
                    "未從 tunneld 偵測到 Wi-Fi 連線的 iPhone。\n"
                    "新手機請先插一次 USB 線按「連線裝置」（系統會自動開啟 Wi-Fi 權限），之後即可拔線改用 Wi-Fi。",
                )
                return
            selected_wifi = self._choose_wifi_device(wifi_devs)
            if selected_wifi is None:
                return
        else:
            devices = self._connector.list_devices()
            if not devices:
                QMessageBox.warning(
                    self,
                    "找不到 USB 裝置",
                    "未偵測到 USB 連線的 iPhone。\n請確認已插線、解鎖手機並點擊「信任這台電腦」。",
                )
                return
            selected_usb = self._choose_usb_device(devices)
            if selected_usb is None:
                return
            if not self._maybe_offer_wda_install(selected_usb, auto_connect_after=True):
                return

        self._connected_wifi_dev = selected_wifi
        self._connected_usb_dev = selected_usb
        self.btn_connect.setEnabled(False)
        self.connect_progress.setValue(10)
        self.connect_progress.setVisible(True)
        if mode_idx in (2, 3):
            self.status_label.setText("⏳ [10%] 正在連線 Android ADB...")
            self._append_log("正在背景連線 Android ADB 裝置...")
        else:
            self.status_label.setText("⏳ [10%] 正在準備連線...")
            self._append_log("正在背景自動配對、確認 Wi-Fi 權限、掛載映像檔並啟動 WDA...")

        def _emit_progress(pct: int, msg: str) -> None:
            self._bridge.connect_progress_signal.emit(pct, msg)

        def _connect_worker() -> None:
            try:
                if mode_idx == 2 and selected_adb_usb is not None:
                    ip = self._adb_connector.prepare_usb_wifi(selected_adb_usb, on_progress=_emit_progress)
                    _emit_progress(75, f"正在建立 {selected_adb_usb.model} 畫面連線...")
                    adb_client = ADBClient(selected_adb_usb.serial)
                    adb_client.connect()
                    _emit_progress(100, "連線成功！")
                    tag = f"USB {selected_adb_usb.model}" + (f" (Wi-Fi {ip} 已待機)" if ip else "")
                    self._bridge.connect_done_signal.emit(adb_client, tag, "")
                    return

                if mode_idx == 3 and selected_adb_wifi is not None:
                    existing_serial, target_ip = selected_adb_wifi
                    _emit_progress(40, f"正在連線 Android Wi-Fi {target_ip}...")
                    serial = existing_serial or self._adb_connector.connect_wifi(target_ip)
                    _emit_progress(75, "正在讀取螢幕解析度與截圖測試...")
                    adb_client = ADBClient(serial)
                    adb_client.connect()
                    self._adb_connector.record_device(serial, ip=target_ip.split(":", 1)[0])
                    _emit_progress(100, "連線成功！")
                    self._bridge.connect_done_signal.emit(adb_client, f"Wi-Fi {target_ip}", "")
                    return

                if mode_idx == 1 and selected_wifi is not None:
                    udid, ip = selected_wifi
                    ok = self._connector.ensure_wifi_wda_running(udid, ip, on_progress=_emit_progress)
                    if not ok:
                        raise RuntimeError(
                            f"無法在 {ip}:8100 喚醒 WDA。\n"
                            "常見原因：手機未解鎖、或免費 7 天 Apple ID 憑證已到期（請插上 USB 線重簽一次）。"
                        )
                    base_url = f"http://{ip}:8100"
                    mjpeg_url = f"http://{ip}:9100"
                    dev_name = self._connector.get_device_name(udid)
                    mode_tag = f"Wi-Fi {dev_name + ' ' if dev_name else ''}{ip}"
                elif selected_usb is not None:
                    self._connector.prepare_usb_device(
                        selected_usb.udid, selected_usb.is_ios17_plus, on_progress=_emit_progress
                    )
                    ok = self._connector.ensure_wda_running(selected_usb, on_progress=_emit_progress)
                    if not ok:
                        raise RuntimeError(
                            f"無法啟動 {selected_usb.name} 的 WDA。\n"
                            "請確認手機已解鎖、開發者憑證已信任，且 7 天免費簽名未過期。"
                        )
                    base_url = "http://127.0.0.1:8100"
                    mjpeg_url = "http://127.0.0.1:9100"
                    mode_tag = f"USB {selected_usb.name}"
                else:
                    raise RuntimeError("未選擇裝置")

                _emit_progress(92, "正在建立 WDA 控制通道與畫面串流...")
                client = WDAClient(base_url=base_url, mjpeg_url=mjpeg_url)
                try:
                    client.connect()
                except Exception as first_exc:  # noqa: BLE001
                    err_text = str(first_exc)
                    if any(k in err_text for k in ("Not authorized", "Code=41", "HTTP 500", "HTTP 404")):
                        self._bridge.info_signal.emit("🔄 授權已失效，正在強制重啟 WDA 重新取得授權...")
                        _emit_progress(70, "授權已失效，正在強制重啟 WDA...")
                        if mode_idx == 1 and selected_wifi is not None:
                            self._connector.ensure_wifi_wda_running(
                                selected_wifi[0], selected_wifi[1], force_restart=True, on_progress=_emit_progress
                            )
                        elif selected_usb is not None:
                            self._connector.ensure_wda_running(
                                selected_usb, force_restart=True, on_progress=_emit_progress
                            )
                        client.connect()
                    else:
                        raise
                _emit_progress(100, "連線成功！")
                self._bridge.connect_done_signal.emit(client, mode_tag, "")
            except Exception as exc:  # noqa: BLE001
                self._bridge.connect_done_signal.emit(None, "", str(exc))

        threading.Thread(target=_connect_worker, daemon=True).start()

    def _on_connect_progress(self, pct: int, msg: str) -> None:
        self.connect_progress.setRange(0, 100)
        self.connect_progress.setVisible(True)
        self.connect_progress.setValue(max(0, min(100, pct)))
        self.status_label.setText(f"⏳ [{pct}%] {msg}")

    def _on_connect_finished(self, client: Optional[DeviceDriver], mode_tag: str, err: str) -> None:
        self.btn_connect.setEnabled(True)
        self.connect_progress.setVisible(False)
        if err or client is None:
            self.status_label.setText("連線失敗")
            if (
                self.mode_combo.currentIndex() == 0
                and self._connected_usb_dev is not None
                and any(k in err for k in ("簽名", "過期", "無法啟動"))
            ):
                ans = QMessageBox.question(
                    self,
                    "WDA 啟動失敗（可能已過期）",
                    f"無法啟動「{self._connected_usb_dev.name}」的 WDA（可能是 7 天免費簽名已到期）。\n"
                    "是否立即由系統自動重簽並安裝 WDA？",
                )
                if ans == QMessageBox.StandardButton.Yes:
                    self._start_wda_install(self._connected_usb_dev, auto_connect_after=True)
                    return
            QMessageBox.warning(self, "裝置連線失敗", f"無法連線至裝置：\n{err}")
            return
        self._device = client
        w, h = client.screen_size
        self.canvas.set_device_screen_size(w, h)
        self.canvas.set_remote_control(self.btn_remote_ctrl.isChecked())
        if isinstance(client, WDAClient):
            self.btn_run.setEnabled(True)
            self.btn_remote_ctrl.setEnabled(True)
            self.btn_run.setToolTip("")
            self.btn_remote_ctrl.setToolTip("")
            if self.btn_power_save.isChecked():
                client.set_stream_fps(12)
            self.status_label.setText(f"已連線：iPhone {mode_tag} ({w}x{h}, scale={client.scale:.2f}x, MJPEG)")
            self._append_log(f"WDA 連線成功 ({mode_tag})：{w}x{h}（已啟用 MJPEG 即時串流）")
        elif isinstance(client, ADBClient):
            self.btn_run.setEnabled(False)
            self.btn_remote_ctrl.setEnabled(True)
            self.btn_run.setToolTip("Android 模式不執行電腦端腳本，請使用手機端 Klick'r")
            self.btn_remote_ctrl.setToolTip("開啟後可用滑鼠直接同步點擊／滑動 Android 手機")
            tag = "scrcpy 30FPS + 同步滑鼠" if client.stream_connected else "ADB"
            self.status_label.setText(f"已連線：Android {mode_tag} ({w}x{h}, {tag})")
            self._append_log(f"Android 連線就緒 ({mode_tag})：{w}x{h}（{tag}）")
        self._on_refresh_frame()
        if not self._preview_hidden:
            self._preview_timer.start()
        self._ensure_scenario_matches_device()

    def _on_preview_tick(self) -> None:
        if self._preview_hidden:
            return
        if isinstance(self._device, ADBClient) and not self._device.stream_connected:
            if self._adb_refresh_busy or (self._exec_thread and self._exec_thread.is_alive()):
                return
            self._adb_refresh_busy = True
            dev = self._device

            def _adb_tick() -> None:
                try:
                    frame = dev.screenshot()
                    self._bridge.refresh_done_signal.emit(frame, "")
                except Exception:  # noqa: BLE001
                    pass
                finally:
                    self._adb_refresh_busy = False

            threading.Thread(target=_adb_tick, daemon=True).start()
            return
        if not isinstance(self._device, (WDAClient, ADBClient)):
            return
        ts = self._device.latest_frame_timestamp()
        if ts <= self._last_preview_ts:
            return
        frame = self._device.get_latest_frame(copy=True)
        if frame is None:
            return
        self._last_preview_ts = ts
        self.canvas.set_frame(frame)

    def _on_refresh_frame(self) -> None:
        if not self._device:
            return
        if not isinstance(self._device, (WDAClient, ADBClient)):
            try:
                frame = self._device.screenshot()
                self.canvas.set_frame(frame)
            except Exception as exc:  # noqa: BLE001
                self._append_log(f"[錯誤] 擷取畫面失敗：{exc}")
            return

        dev = self._device
        self.act_refresh.setEnabled(False)

        def _refresh_worker() -> None:
            try:
                frame = dev.force_refresh()
                self._bridge.refresh_done_signal.emit(frame, "")
            except Exception as exc:  # noqa: BLE001
                self._bridge.refresh_done_signal.emit(None, str(exc))

        threading.Thread(target=_refresh_worker, daemon=True).start()

    def _on_refresh_finished(self, frame: Optional[np.ndarray], err: str) -> None:
        self.act_refresh.setEnabled(True)
        if err or frame is None:
            self._append_log(f"[錯誤] 刷新畫面失敗：{err}")
            return
        self._last_preview_ts = (
            self._device.latest_frame_timestamp()
            if isinstance(self._device, (WDAClient, ADBClient))
            else 0.0
        )
        self.canvas.set_frame(frame)

    def _update_footer_script_label(self) -> None:
        if self._scenario_path:
            self.script_status_label.setText(f"📄 {Path(self._scenario_path).name}")
        elif self._scenario:
            self.script_status_label.setText(f"📄 {self._scenario.name}")
        else:
            self.script_status_label.setText("📄 尚未載入腳本")

    def _load_scenario_file(self, path: str, auto: bool = False) -> None:
        target_size = self._device.screen_size if self._device else None
        self._scenario = load_klickr_zip(path, target_screen_size=target_size)
        self._scenario_path = path
        self._save_last_scenario_path(path)
        self._update_footer_script_label()
        self._populate_events()
        prefix = "已自動載入上次腳本" if auto else "已匯入腳本"
        self._append_log(
            f"{prefix}「{self._scenario.name}」：共 {len(self._scenario.events)} 個事件 "
            f"({self._scenario.source_screen_width}x{self._scenario.source_screen_height} -> "
            f"{self._scenario.screen_width}x{self._scenario.screen_height})"
        )

    def _save_settings(self) -> None:
        try:
            self._config_path.parent.mkdir(parents=True, exist_ok=True)
            payload: dict = {}
            if self._scenario_path:
                payload["last_scenario_path"] = self._scenario_path
            if self._last_search_area is not None:
                a = self._last_search_area
                payload["last_search_area"] = [a.left, a.top, a.right, a.bottom]
            if self._mini_geometry and len(self._mini_geometry) == 4:
                payload["mini_geometry"] = [int(v) for v in self._mini_geometry]
            payload["preview_scale"] = float(self._preview_scale)
            payload["stealth_grayscale"] = bool(self._stealth_grayscale)
            self._config_path.write_text(
                json.dumps(payload, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _save_last_scenario_path(self, path: str) -> None:
        self._scenario_path = path
        self._save_settings()

    def _auto_load_last_scenario(self) -> None:
        if not self._config_path.exists():
            return
        try:
            data = json.loads(self._config_path.read_text(encoding="utf-8"))
            area = data.get("last_search_area")
            if isinstance(area, list) and len(area) == 4:
                self._last_search_area = Rect(int(area[0]), int(area[1]), int(area[2]), int(area[3]))
            mgeo = data.get("mini_geometry")
            if isinstance(mgeo, list) and len(mgeo) == 4:
                self._mini_geometry = [int(v) for v in mgeo]
            if "preview_scale" in data:
                self._set_preview_scale(float(data["preview_scale"]), save=False)
            if "stealth_grayscale" in data:
                self.act_stealth_gray.setChecked(bool(data["stealth_grayscale"]))
            last_path = data.get("last_scenario_path")
            if last_path and Path(last_path).is_file():
                self._load_scenario_file(last_path, auto=True)
        except Exception:  # noqa: BLE001
            pass

    def _ensure_scenario_matches_device(self) -> None:
        if not self._device or not self._scenario_path or not Path(self._scenario_path).is_file():
            return
        dw, dh = self._device.screen_size
        if self._scenario is None or (self._scenario.screen_width, self._scenario.screen_height) != (dw, dh):
            self._load_scenario_file(self._scenario_path, auto=True)

    def _on_import_zip(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "選擇 Klick'r 腳本 (.zip)", "", "Zip Files (*.zip)")
        if not path:
            return
        self._load_scenario_file(path, auto=False)

    def _schedule_autosave(self) -> None:
        if self._scenario and self._scenario_path:
            self._autosave_timer.start()

    def _perform_autosave(self) -> None:
        if self._scenario and self._scenario_path:
            export_klickr_zip(self._scenario, self._scenario_path)
            self._save_last_scenario_path(self._scenario_path)
            self.status_label.setText(f"已自動儲存：{Path(self._scenario_path).name}")

    def _on_save_zip(self) -> None:
        if not self._scenario:
            return
        if not self._scenario_path:
            self._on_export_zip()
            return
        export_klickr_zip(self._scenario, self._scenario_path)
        self._save_last_scenario_path(self._scenario_path)
        self._append_log(f"已儲存覆寫腳本：{self._scenario_path}")

    def _on_export_zip(self) -> None:
        if not self._scenario:
            return
        path, _ = QFileDialog.getSaveFileName(self, "另存 Klick'r 腳本", "scenario.zip", "Zip Files (*.zip)")
        if not path:
            return
        export_klickr_zip(self._scenario, path)
        self._scenario_path = path
        self._save_last_scenario_path(path)
        self._update_footer_script_label()
        self._append_log(f"已另存腳本至 {path}")

    def _format_event_label(self, ev: Event) -> str:
        prefix = "✓" if ev.enabled_on_start else "○(忽略)"
        return f"[{ev.priority}] {prefix} {ev.name}  (條件:{len(ev.conditions)}, 動作:{len(ev.actions)})"

    def _style_event_item(self, item: QListWidgetItem, ev: Event) -> None:
        item.setText(self._format_event_label(ev))
        item.setData(Qt.ItemDataRole.UserRole, ev.id)
        item.setForeground(QColor("#F1F5F9") if ev.enabled_on_start else QColor("#64748B"))

    def _populate_events(self, select_row: int = 0) -> None:
        self.event_list.blockSignals(True)
        self.event_list.clear()
        if self._scenario:
            for ev in self._scenario.events:
                item = QListWidgetItem()
                self._style_event_item(item, ev)
                self.event_list.addItem(item)
        self.event_list.blockSignals(False)
        self._update_footer_script_label()

        if self._scenario and self._scenario.events:
            row = max(0, min(select_row, len(self._scenario.events) - 1))
            self.event_list.setCurrentRow(row)
            self._on_event_selected(row)
        else:
            self._on_event_selected(-1)

    def _on_events_reordered(self, ordered_ids: list[int], selected_row: int) -> None:
        if not self._scenario:
            return
        if scenario_ops.reorder_events_by_ids(self._scenario, ordered_ids):
            self._populate_events(max(0, selected_row))
            self._append_log("已透過拖曳調整事件優先順序")
            self._schedule_autosave()

    def _update_detail_tab_titles(self) -> None:
        ev = self._current_event()
        cond_n = len(ev.conditions) if ev else 0
        act_n = len(ev.actions) if ev else 0
        self.detail_tabs.setTabText(0, f"條件設定 ({cond_n})")
        self.detail_tabs.setTabText(1, f"動作設定 ({act_n})")

    def _current_event(self) -> Optional[Event]:
        if not self._scenario:
            return None
        row = self.event_list.currentRow()
        if 0 <= row < len(self._scenario.events):
            return self._scenario.events[row]
        return None

    def _on_event_selected(self, row: int) -> None:
        ev = self._current_event()
        for w in (self.ev_name_edit, self.ev_op_combo, self.ev_cooldown_spin, self.ev_keep_chk):
            w.blockSignals(True)
        if ev:
            self.ev_name_edit.setText(ev.name)
            self.ev_op_combo.setCurrentIndex(0 if ev.condition_operator == ConditionOperator.AND else 1)
            self.ev_cooldown_spin.setValue(ev.detection_cooldown_ms)
            self.ev_keep_chk.setChecked(ev.keep_detecting)
        else:
            self.ev_name_edit.clear()
        for w in (self.ev_name_edit, self.ev_op_combo, self.ev_cooldown_spin, self.ev_keep_chk):
            w.blockSignals(False)

        self._refresh_cond_combo()
        self._refresh_act_combo()
        self._update_detail_tab_titles()

    def _refresh_cond_combo(self, select_idx: int = 0) -> None:
        self.cond_combo.blockSignals(True)
        self.cond_combo.clear()
        ev = self._current_event()
        if ev:
            for c in ev.conditions:
                flag = "" if c.should_be_detected else "[消失]"
                self.cond_combo.addItem(f"{flag}{c.name} (#{c.id})")
        self.cond_combo.blockSignals(False)
        self._update_detail_tab_titles()
        if ev and ev.conditions:
            idx = max(0, min(select_idx, len(ev.conditions) - 1))
            self.cond_combo.setCurrentIndex(idx)
            self._on_condition_selected(idx)
        else:
            self._on_condition_selected(-1)

    def _refresh_act_combo(self, select_idx: int = 0) -> None:
        self.act_combo.blockSignals(True)
        self.act_combo.clear()
        ev = self._current_event()
        if ev:
            for a in ev.actions:
                self.act_combo.addItem(f"{a.type}: {a.name} (#{a.id})")
        self.act_combo.blockSignals(False)
        self._update_detail_tab_titles()
        if ev and ev.actions:
            idx = max(0, min(select_idx, len(ev.actions) - 1))
            self.act_combo.setCurrentIndex(idx)
            self._on_action_selected(idx)
        else:
            self._on_action_selected(-1)

    def _sync_current_event_row(self) -> None:
        ev = self._current_event()
        row = self.event_list.currentRow()
        if ev and row >= 0:
            item = self.event_list.item(row)
            if item:
                self._style_event_item(item, ev)
        self._update_detail_tab_titles()

    def _on_ev_add(self) -> None:
        sc = self._ensure_scenario()
        scenario_ops.add_event(sc)
        self._populate_events(len(sc.events) - 1)
        self._append_log("已新增事件")
        self._schedule_autosave()

    def _on_ev_dup(self) -> None:
        if not self._scenario:
            return
        row = self.event_list.currentRow()
        if scenario_ops.duplicate_event(self._scenario, row):
            self._populate_events(row + 1)
            self._append_log("已複製事件")
            self._schedule_autosave()

    def _on_ev_toggle(self) -> None:
        ev = self._current_event()
        if not ev:
            return
        ev.enabled_on_start = not ev.enabled_on_start
        self._sync_current_event_row()
        state = "啟用" if ev.enabled_on_start else "忽略"
        self._append_log(f"事件「{ev.name}」已設為：{state}")
        self._schedule_autosave()

    def _on_ev_move(self, delta: int) -> None:
        if not self._scenario:
            return
        row = self.event_list.currentRow()
        new_row = scenario_ops.move_event(self._scenario, row, delta)
        if new_row is not None:
            self._populate_events(new_row)
            self._schedule_autosave()

    def _on_ev_del(self) -> None:
        if not self._scenario:
            return
        row = self.event_list.currentRow()
        if scenario_ops.delete_event(self._scenario, row):
            self._populate_events(max(0, row - 1))
            self._append_log("已刪除事件")
            self._schedule_autosave()

    def _on_ev_props_changed(self) -> None:
        ev = self._current_event()
        if not ev:
            return
        ev.name = self.ev_name_edit.text().strip() or ev.name
        ev.condition_operator = (
            ConditionOperator.AND if self.ev_op_combo.currentIndex() == 0 else ConditionOperator.OR
        )
        ev.detection_cooldown_ms = self.ev_cooldown_spin.value()
        ev.keep_detecting = self.ev_keep_chk.isChecked()
        self._sync_current_event_row()
        self._schedule_autosave()

    def _current_condition(self) -> Optional[Condition]:
        ev = self._current_event()
        idx = self.cond_combo.currentIndex()
        if ev and 0 <= idx < len(ev.conditions):
            return ev.conditions[idx]
        return None

    @staticmethod
    def _step_combo(combo: QComboBox, delta: int) -> None:
        count = combo.count()
        if count <= 0:
            return
        new_idx = max(0, min(count - 1, combo.currentIndex() + delta))
        if new_idx != combo.currentIndex():
            combo.setCurrentIndex(new_idx)

    def _on_condition_selected(self, idx: int) -> None:
        ev = self._current_event()
        total = len(ev.conditions) if ev else 0
        self.cond_count_label.setText(f"{idx + 1 if total > 0 and idx >= 0 else 0} / {total}")
        self.btn_cond_prev.setEnabled(total > 1 and idx > 0)
        self.btn_cond_next.setEnabled(total > 1 and 0 <= idx < total - 1)
        cond = self._current_condition()
        for w in (self.cond_name_edit, self.cond_should_combo, self.threshold_spin, self.det_type_combo):
            w.blockSignals(True)
        if not cond:
            self.cond_thumb.setText("無條件縮圖")
            self.cond_name_edit.clear()
            self.canvas.set_search_area_overlay(None)
            self.btn_search_area.setVisible(False)
            self.btn_apply_default_area.setVisible(False)
        else:
            self.cond_name_edit.setText(cond.name)
            self.cond_should_combo.setCurrentIndex(0 if cond.should_be_detected else 1)
            self.threshold_spin.setValue(cond.threshold)
            self.det_type_combo.setCurrentIndex(int(cond.detection_type) - 1)
            is_in_area = cond.detection_type == DetectionType.IN_AREA
            self.btn_search_area.setVisible(is_in_area)
            self.btn_apply_default_area.setVisible(is_in_area)
            if is_in_area and cond.detection_area is not None:
                self.canvas.set_search_area_overlay(cond.detection_area)
            else:
                self.canvas.set_search_area_overlay(None)
            if cond.image_bytes:
                pix = QPixmap()
                pix.loadFromData(cond.image_bytes)
                self.cond_thumb.setPixmap(
                    pix.scaled(74, 74, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                )
            else:
                self.cond_thumb.setText("無圖片資料")
        for w in (self.cond_name_edit, self.cond_should_combo, self.threshold_spin, self.det_type_combo):
            w.blockSignals(False)

    def _on_inspect_condition(self) -> None:
        """Open a detail dialog showing the full uncropped condition image and coordinates."""
        cond = self._current_condition()
        if not cond:
            return
        dlg = self._build_condition_detail_dialog(cond)
        dlg.exec()

    def _build_condition_detail_dialog(self, cond: Condition) -> QDialog:
        dlg = QDialog(self)
        dlg.setWindowTitle(f"條件細節檢視 - {cond.name} (#{cond.id})")
        dlg.setMinimumWidth(460)
        layout = QVBoxLayout(dlg)
        layout.setSpacing(12)

        img_box = QLabel()
        img_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        img_box.setMinimumSize(320, 180)
        img_box.setStyleSheet(
            "background-color: #0B1018; border: 1px solid #263348; border-radius: 10px; padding: 12px;"
        )
        size_text = "無圖片資料"
        if cond.image_bytes:
            pix = QPixmap()
            pix.loadFromData(cond.image_bytes)
            if not pix.isNull():
                size_text = f"{pix.width()} × {pix.height()} px"
                # Scale up tiny icons gently (up to 2x) or shrink oversized images to fit
                target_w = min(440, max(pix.width() * 2, pix.width()))
                target_h = min(360, max(pix.height() * 2, pix.height()))
                img_box.setPixmap(
                    pix.scaled(
                        target_w,
                        target_h,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
        else:
            img_box.setText("無圖片資料")
        layout.addWidget(img_box)

        det_labels = {
            DetectionType.EXACT: "精確位置 (EXACT)",
            DetectionType.WHOLE_SCREEN: "全螢幕 (WHOLE_SCREEN)",
            DetectionType.IN_AREA: "指定區域 (IN_AREA)",
        }
        area_str = f"({cond.area.left}, {cond.area.top}) → ({cond.area.right}, {cond.area.bottom})"
        search_str = (
            f"({cond.detection_area.left}, {cond.detection_area.top}) → "
            f"({cond.detection_area.right}, {cond.detection_area.bottom})"
            if cond.detection_area is not None
            else "未指定（依模式預設）"
        )
        info = QLabel(
            f"<b>條件名稱：</b>{cond.name}（ID: #{cond.id}）<br>"
            f"<b>圖片尺寸：</b>{size_text}<br>"
            f"<b>擷取位置：</b>{area_str}<br>"
            f"<b>觸發方式：</b>{'出現時觸發' if cond.should_be_detected else '消失時觸發'}　｜　"
            f"<b>容許誤差：</b>{cond.threshold}%<br>"
            f"<b>比對範圍：</b>{det_labels.get(cond.detection_type, str(cond.detection_type))}<br>"
            f"<b>搜尋區域：</b>{search_str}"
        )
        info.setTextFormat(Qt.TextFormat.RichText)
        info.setWordWrap(True)
        info.setStyleSheet(
            "background-color: #131B28; border: 1px solid #263348; border-radius: 8px; padding: 10px; line-height: 1.5;"
        )
        layout.addWidget(info)

        btns = QHBoxLayout()
        btn_recap = QPushButton("📷 重拍此條件圖")
        btn_close = QPushButton("關閉")
        btn_close.setObjectName("primaryBtn")
        btn_recap.clicked.connect(lambda: (dlg.accept(), self._on_recapture_clicked()))
        btn_close.clicked.connect(dlg.accept)
        btns.addStretch()
        btns.addWidget(btn_recap)
        btns.addWidget(btn_close)
        layout.addLayout(btns)
        return dlg

    def _on_cond_props_changed(self) -> None:
        cond = self._current_condition()
        if not cond:
            return
        cond.name = self.cond_name_edit.text().strip() or cond.name
        cond.should_be_detected = self.cond_should_combo.currentIndex() == 0
        self._refresh_cond_combo(self.cond_combo.currentIndex())
        self._schedule_autosave()

    def _on_threshold_changed(self, val: int) -> None:
        cond = self._current_condition()
        if cond:
            cond.threshold = val
            self._schedule_autosave()

    def _on_det_type_changed(self, idx: int) -> None:
        cond = self._current_condition()
        if cond and 0 <= idx <= 2:
            cond.detection_type = DetectionType(idx + 1)
            is_in_area = cond.detection_type == DetectionType.IN_AREA
            self.btn_search_area.setVisible(is_in_area)
            self.btn_apply_default_area.setVisible(is_in_area)
            if is_in_area:
                if cond.detection_area is None and self._last_search_area is not None:
                    a = self._last_search_area
                    cond.detection_area = Rect(a.left, a.top, a.right, a.bottom)
                self.canvas.set_search_area_overlay(cond.detection_area)
            else:
                self.canvas.set_search_area_overlay(None)
            self._schedule_autosave()

    def _on_cond_add_clicked(self) -> None:
        if not self._current_event():
            return
        self._pending_roi_mode = "new_cond"
        self._pending_roi_cond = None
        self.canvas.set_mode(InteractionMode.SELECT_ROI)
        self._append_log("請在左側畫面拖曳框選新條件的目標圖片...")

    def _on_cond_del_clicked(self) -> None:
        ev = self._current_event()
        idx = self.cond_combo.currentIndex()
        if ev and scenario_ops.delete_condition(ev, idx):
            self._refresh_cond_combo(max(0, idx - 1))
            self._sync_current_event_row()
            self._append_log("已刪除條件")
            self._schedule_autosave()

    def _on_recapture_clicked(self) -> None:
        cond = self._current_condition()
        if not cond:
            return
        self._pending_roi_mode = "recapture"
        self._pending_roi_cond = cond
        self.canvas.set_mode(InteractionMode.SELECT_ROI)
        self._append_log(f"請在左側畫面拖曳框選「{cond.name}」的新條件圖...")

    def _on_search_area_clicked(self) -> None:
        cond = self._current_condition()
        if not cond:
            return
        self._pending_roi_mode = "search_area"
        self._pending_roi_cond = cond
        self.canvas.set_mode(InteractionMode.SELECT_ROI)
        self._append_log(f"請在左側畫面拖曳框選「{cond.name}」的指定搜尋區域...")

    def _on_apply_default_area_clicked(self) -> None:
        cond = self._current_condition()
        if not cond:
            return
        a = self._last_search_area
        rect = Rect(a.left, a.top, a.right, a.bottom)
        cond.detection_type = DetectionType.IN_AREA
        cond.detection_area = rect
        self.det_type_combo.blockSignals(True)
        self.det_type_combo.setCurrentIndex(int(DetectionType.IN_AREA) - 1)
        self.det_type_combo.blockSignals(False)
        self.canvas.set_search_area_overlay(rect)
        self._append_log(
            f"已套用預設搜尋區域至「{cond.name}」：({rect.left},{rect.top})-({rect.right},{rect.bottom})"
        )
        self._schedule_autosave()

    def _on_roi_captured(self, rect: Rect, png_bytes: bytes) -> None:
        mode = self._pending_roi_mode
        cond = self._pending_roi_cond
        self._pending_roi_mode = None
        self._pending_roi_cond = None

        if mode == "new_cond":
            ev = self._current_event()
            sc = self._ensure_scenario()
            if not ev:
                return
            scenario_ops.add_condition(
                sc,
                ev,
                rect,
                png_bytes,
                default_search_area=self._last_search_area,
            )
            if self._executor:
                self._executor.matcher.clear_cache()
            self._refresh_cond_combo(len(ev.conditions) - 1)
            self._sync_current_event_row()
            self._append_log(f"已新增條件 ({rect.left},{rect.top})-({rect.right},{rect.bottom})")
            self._schedule_autosave()
            return

        if not cond:
            return

        if mode == "search_area":
            cond.detection_type = DetectionType.IN_AREA
            cond.detection_area = rect
            self._last_search_area = Rect(rect.left, rect.top, rect.right, rect.bottom)
            self._save_settings()
            self.det_type_combo.blockSignals(True)
            self.det_type_combo.setCurrentIndex(int(DetectionType.IN_AREA) - 1)
            self.det_type_combo.blockSignals(False)
            self.canvas.set_search_area_overlay(rect)
            self._append_log(
                f"已設定條件「{cond.name}」搜尋區域為 ({rect.left},{rect.top})-({rect.right},{rect.bottom})"
            )
            self._schedule_autosave()
            return

        cond.area = rect
        cond.image_bytes = png_bytes
        if self._executor:
            self._executor.matcher.clear_cache()
        self._on_condition_selected(self.cond_combo.currentIndex())
        self._append_log(f"已更新條件「{cond.name}」區域為 ({rect.left},{rect.top})-({rect.right},{rect.bottom})")
        self._schedule_autosave()

    def _current_action(self) -> Optional[Action]:
        ev = self._current_event()
        idx = self.act_combo.currentIndex()
        if ev and 0 <= idx < len(ev.actions):
            return ev.actions[idx]
        return None

    def _on_action_selected(self, idx: int) -> None:
        ev = self._current_event()
        total = len(ev.actions) if ev else 0
        self.act_count_label.setText(f"{idx + 1 if total > 0 and idx >= 0 else 0} / {total}")
        self.btn_act_prev.setEnabled(total > 1 and idx > 0)
        self.btn_act_next.setEnabled(total > 1 and 0 <= idx < total - 1)
        act = self._current_action()
        self.act_click_mode_combo.blockSignals(True)
        self.act_dur_spin.blockSignals(True)
        self.canvas.set_swipe_overlay(None)
        if not act:
            self.act_info_label.setText("")
            self.act_click_mode_combo.setVisible(False)
            self.btn_pick_point.setVisible(False)
            self.btn_pick_swipe.setVisible(False)
            self.act_dur_label.setVisible(False)
            self.act_dur_spin.setVisible(False)
        elif act.type == "CLICK":
            self.act_click_mode_combo.setVisible(True)
            self.btn_pick_point.setVisible(True)
            self.btn_pick_swipe.setVisible(False)
            self.act_dur_label.setText("按住(ms):")
            self.act_dur_label.setVisible(True)
            self.act_dur_spin.setVisible(True)
            is_cond = act.click_position_type == "ON_DETECTED_CONDITION"
            self.act_click_mode_combo.setCurrentIndex(0 if is_cond else 1)
            self.act_dur_spin.setValue(act.press_duration)
            if not is_cond and act.x is not None and act.y is not None:
                self.act_info_label.setText(f"({act.x}, {act.y})")
                self.canvas.set_debug_overlays([], highlight_point=(act.x, act.y))
            else:
                self.act_info_label.setText("自動點條件中心")
        elif act.type == "SWIPE":
            self.act_click_mode_combo.setVisible(False)
            self.btn_pick_point.setVisible(False)
            self.btn_pick_swipe.setVisible(True)
            self.act_dur_label.setText("滑動(ms):")
            self.act_dur_label.setVisible(True)
            self.act_dur_spin.setVisible(True)
            self.act_dur_spin.setValue(act.swipe_duration)
            if None not in (act.from_x, act.from_y, act.to_x, act.to_y):
                self.act_info_label.setText(f"({act.from_x},{act.from_y})→({act.to_x},{act.to_y})")
                self.canvas.set_swipe_overlay((act.from_x, act.from_y, act.to_x, act.to_y))  # type: ignore[arg-type]
        else:  # PAUSE
            self.act_click_mode_combo.setVisible(False)
            self.btn_pick_point.setVisible(False)
            self.btn_pick_swipe.setVisible(False)
            self.act_dur_label.setText("等待(ms):")
            self.act_dur_label.setVisible(True)
            self.act_dur_spin.setVisible(True)
            self.act_dur_spin.setValue(act.pause_duration)
            self.act_info_label.setText("")
        self.act_click_mode_combo.blockSignals(False)
        self.act_dur_spin.blockSignals(False)

    def _on_act_add(self, action_type: str) -> None:
        ev = self._current_event()
        if not ev:
            return
        sc = self._ensure_scenario()
        scenario_ops.add_action(sc, ev, action_type)
        self._refresh_act_combo(len(ev.actions) - 1)
        self._sync_current_event_row()
        self._append_log(f"已新增 {action_type} 動作")
        self._schedule_autosave()

    def _on_act_move(self, delta: int) -> None:
        ev = self._current_event()
        idx = self.act_combo.currentIndex()
        if ev:
            new_idx = scenario_ops.move_action(ev, idx, delta)
            if new_idx is not None:
                self._refresh_act_combo(new_idx)
                self._schedule_autosave()

    def _on_act_del(self) -> None:
        ev = self._current_event()
        idx = self.act_combo.currentIndex()
        if ev and scenario_ops.delete_action(ev, idx):
            self._refresh_act_combo(max(0, idx - 1))
            self._sync_current_event_row()
            self._append_log("已刪除動作")
            self._schedule_autosave()

    def _on_act_props_changed(self) -> None:
        act = self._current_action()
        if not act:
            return
        dur = self.act_dur_spin.value()
        if act.type == "CLICK":
            act.press_duration = dur
            act.click_position_type = (
                "ON_DETECTED_CONDITION" if self.act_click_mode_combo.currentIndex() == 0 else "USER_SELECTED"
            )
            if act.click_position_type == "ON_DETECTED_CONDITION":
                ev = self._current_event()
                if ev and ev.conditions and act.click_on_condition_id is None:
                    act.click_on_condition_id = ev.conditions[0].id
        elif act.type == "SWIPE":
            act.swipe_duration = dur
        else:
            act.pause_duration = dur
        self._on_action_selected(self.act_combo.currentIndex())
        self._schedule_autosave()

    def _on_pick_point_clicked(self) -> None:
        act = self._current_action()
        if not act or act.type != "CLICK":
            return
        self._pending_pick_action = act
        self.canvas.set_mode(InteractionMode.PICK_POINT)
        self._append_log(f"請在左側畫面點擊「{act.name}」的新目標座標...")

    def _on_point_captured(self, x: int, y: int) -> None:
        act = self._pending_pick_action
        self._pending_pick_action = None
        if not act:
            return
        act.click_position_type = "USER_SELECTED"
        act.x = x
        act.y = y
        self._on_action_selected(self.act_combo.currentIndex())
        self._append_log(f"已更新動作「{act.name}」座標為 ({x}, {y})")
        self._schedule_autosave()

    def _on_pick_swipe_clicked(self) -> None:
        act = self._current_action()
        if not act or act.type != "SWIPE":
            return
        self._pending_swipe_action = act
        self.canvas.set_mode(InteractionMode.PICK_SWIPE)
        self._append_log(f"請在左側畫面拖曳畫出「{act.name}」的滑動路徑...")

    def _on_swipe_captured(self, fx: int, fy: int, tx: int, ty: int) -> None:
        act = self._pending_swipe_action
        self._pending_swipe_action = None
        if not act:
            return
        act.from_x, act.from_y, act.to_x, act.to_y = fx, fy, tx, ty
        self._on_action_selected(self.act_combo.currentIndex())
        self._append_log(f"已更新滑動路徑：({fx},{fy}) -> ({tx},{ty})")
        self._schedule_autosave()

    def _build_executor_config(self) -> ExecutorConfig:
        if self.btn_mhn_guard.isChecked():
            return ExecutorConfig(
                allowed_bundle_id=MHN_BUNDLE_ID,
                top_safe_zone_ratio=0.12,
            )
        return ExecutorConfig(allowed_bundle_id=None, top_safe_zone_ratio=0.0)

    def _on_mhn_guard_toggled(self, checked: bool) -> None:
        if self._executor is not None:
            self._executor.config.allowed_bundle_id = (
                MHN_BUNDLE_ID if checked else None
            )
            self._executor.config.top_safe_zone_ratio = 0.12 if checked else 0.0
        state_msg = (
            "已開啟「僅限 MHN + 頂部 12% 通知安全區」防護"
            if checked
            else "⚠ 已關閉 MHN 前景與通知安全區防護"
        )
        self._append_log(state_msg)

    def _on_start(self) -> None:
        if not self._device or not self._scenario:
            QMessageBox.warning(self, "無法啟動", "請先連線裝置並匯入腳本。")
            return
        if self._exec_thread and self._exec_thread.is_alive():
            return

        self._executor = ScenarioExecutor(
            self._scenario, self._device, self._build_executor_config()
        )
        self._consecutive_errors = 0
        self._trigger_count = 0
        self.trigger_count_label.setText("⚡ 觸發 0 次")
        self.btn_run.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self._append_log("開始執行自動化腳本...")

        def _recover() -> bool:
            if not isinstance(self._device, WDAClient):
                return False
            self._bridge.info_signal.emit("🔄 偵測到 WDA 斷線，正在自動喚醒並重新連線...")
            try:
                self._device.close()
                if self.mode_combo.currentIndex() == 1:
                    target_wifi = self._connected_wifi_dev
                    if target_wifi is not None:
                        matches = [d for d in self._connector.discover_wifi_devices() if d[0] == target_wifi[0]]
                        wifi_dev = matches[0] if matches else target_wifi
                    else:
                        wifi_dev = self._connector.discover_wifi_device()
                    if not wifi_dev:
                        return False
                    if not self._connector.ensure_wifi_wda_running(
                        wifi_dev[0], wifi_dev[1], timeout_s=20.0, force_restart=True
                    ):
                        return False
                else:
                    devices = self._connector.list_devices()
                    if not devices:
                        return False
                    target_usb = devices[0]
                    if self._connected_usb_dev is not None:
                        matched = [d for d in devices if d.udid == self._connected_usb_dev.udid]
                        if matched:
                            target_usb = matched[0]
                    if not self._connector.ensure_wda_running(
                        target_usb, timeout_s=20.0, force_restart=True
                    ):
                        return False
                self._device.connect()
                self._last_preview_ts = 0.0
                self._bridge.info_signal.emit("✓ WDA 已自動恢復連線，繼續執行腳本！")
                return True
            except Exception as exc:  # noqa: BLE001
                self._bridge.info_signal.emit(f"⚠ 自動重連失敗：{exc}")
                return False

        def _worker() -> None:
            assert self._executor is not None
            try:
                self._executor.run(
                    on_step=lambda rep, frm: self._bridge.step_signal.emit(rep, frm),
                    on_error=lambda exc: self._bridge.error_signal.emit(str(exc)),
                    on_recover=_recover if isinstance(self._device, WDAClient) else None,
                )
            finally:
                self._bridge.stopped_signal.emit()

        self._exec_thread = threading.Thread(target=_worker, daemon=True)
        self._exec_thread.start()

    def _on_stop(self) -> None:
        if self._executor:
            self._executor.stop()

    def _on_step_report(self, report: StepReport, frame: np.ndarray) -> None:
        self._consecutive_errors = 0
        if report.triggered_events:
            self._trigger_count += len(report.triggered_events)
            self.trigger_count_label.setText(f"⚡ 觸發 {self._trigger_count} 次")
        if not self._preview_hidden:
            if not isinstance(self._device, WDAClient):
                self.canvas.set_frame(frame)
            self.canvas.set_debug_overlays(report.match_results)
        for line in report.logs:
            self._append_log(line)

    def _on_worker_error(self, err: str) -> None:
        self._consecutive_errors += 1
        self._append_log(f"[執行錯誤 {self._consecutive_errors}] {err}")

    def _on_worker_stopped(self) -> None:
        self.btn_run.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self._append_log("自動化腳本已停止。")

    def closeEvent(self, event) -> None:  # noqa: N802, ANN001
        if self._mini_mode:
            self._mini_geometry = [self.x(), self.y(), self.width(), self.height()]
            self._save_settings()
        if self._autosave_timer.isActive():
            self._autosave_timer.stop()
            self._perform_autosave()
        self._preview_timer.stop()
        self._on_stop()
        if isinstance(self._device, WDAClient):
            self._device.close()
        self._connector.stop_all()
        super().closeEvent(event)
