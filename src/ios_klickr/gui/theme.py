"""Modern dark-slate + warm-orange design system and vertically centered FlowLayout."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QLayout, QLayoutItem, QWidget


APP_STYLESHEET = """
QMainWindow, QDialog {
    background-color: #0B1018;
    color: #F1F5F9;
    font-family: "Noto Sans CJK TC", "Microsoft JhengHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}

QWidget {
    color: #F1F5F9;
}

QWidget#rootWidget,
QWidget#rightBox,
QScrollArea,
QScrollArea > QWidget,
QScrollArea > QWidget > QWidget,
QSplitter {
    background-color: #0B1018;
}

QWidget#detailTabPanel {
    background-color: #131B28;
}

QLabel {
    background-color: transparent;
    color: #CBD5E1;
}

/* Top commercial toolbar container */
QFrame#toolbarBar {
    background-color: #131A26;
    border: 1px solid #222E40;
    border-radius: 10px;
}
QFrame#toolbarDivider {
    background-color: #263348;
    max-width: 1px;
    min-width: 1px;
}

/* Bottom status dashboard bar */
QFrame#footerStatusBar {
    background-color: #111824;
    border: 1px solid #1F2A3B;
    border-radius: 8px;
}
QLabel#statusBarLabel {
    background-color: transparent;
    color: #E2E8F0;
    font-weight: 600;
    font-size: 12px;
}
QLabel#scriptStatusLabel {
    background-color: #182233;
    border: 1px solid #28364C;
    border-radius: 6px;
    padding: 3px 9px;
    color: #FDBA74;
    font-size: 12px;
    font-weight: 600;
}
QLabel#triggerCountLabel {
    background-color: #182233;
    border: 1px solid #28364C;
    border-radius: 6px;
    padding: 3px 9px;
    color: #6EE7B7;
    font-size: 12px;
    font-weight: 600;
}

/* Cards / GroupBoxes */
QGroupBox, QFrame#cardPanel {
    background-color: #131B28;
    border: 1px solid #233044;
    border-radius: 10px;
}
QGroupBox {
    margin-top: 12px;
    padding: 14px 10px 10px 10px;
    font-weight: 600;
    color: #FB923C;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 0 7px;
    color: #FB923C;
    background-color: #131B28;
}

QLabel#sectionTitle {
    color: #FB923C;
    font-weight: 700;
    font-size: 13px;
    background-color: transparent;
}
QLabel#mutedHint {
    color: #64748B;
    font-size: 12px;
    background-color: transparent;
}

/* Tabs for Condition / Action detail editor */
QTabWidget {
    background-color: #0B1018;
}
QTabWidget::pane {
    background-color: #131B28;
    border: 1px solid #233044;
    border-radius: 10px;
    border-top-left-radius: 0px;
    padding: 8px;
    top: -1px;
}
QTabBar::tab {
    background-color: #0E1520;
    color: #94A3B8;
    border: 1px solid #233044;
    border-bottom: 2px solid transparent;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    padding: 7px 16px;
    margin-right: 4px;
    font-weight: 600;
}
QTabBar::tab:hover {
    color: #F1F5F9;
    background-color: #182233;
}
QTabBar::tab:selected {
    background-color: #131B28;
    color: #FB923C;
    border-bottom: 2px solid #F97316;
}

/* ScrollArea & ScrollBars */
QScrollArea {
    background-color: transparent;
    border: none;
}
QScrollBar:vertical {
    background: #0D131D;
    width: 8px;
    border-radius: 4px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: #2C3A50;
    min-height: 28px;
    border-radius: 4px;
}
QScrollBar::handle:vertical:hover {
    background: #F97316;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    height: 0px;
    width: 0px;
}
QScrollBar:horizontal {
    background: #0D131D;
    height: 8px;
    border-radius: 4px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: #2C3A50;
    min-width: 28px;
    border-radius: 4px;
}
QScrollBar::handle:horizontal:hover {
    background: #F97316;
}

/* Unified Buttons */
QPushButton {
    background-color: #1B2433;
    color: #F1F5F9;
    border: 1px solid #2D3B50;
    border-radius: 7px;
    padding: 5px 11px;
    min-height: 20px;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #253145;
    border-color: #F97316;
}
QPushButton:pressed {
    background-color: #17202E;
}
QPushButton:disabled {
    background-color: #121822;
    color: #526178;
    border-color: #1D2635;
}
QPushButton:checked {
    background-color: rgba(249, 115, 22, 0.22);
    color: #FDBA74;
    border: 1px solid #F97316;
}
QPushButton::menu-indicator {
    subcontrol-origin: padding;
    subcontrol-position: right center;
    right: 6px;
}

QPushButton#primaryBtn {
    background-color: #F97316;
    color: #0B1018;
    border: 1px solid #FB923C;
    font-weight: 700;
}
QPushButton#primaryBtn:hover {
    background-color: #FB923C;
}
QPushButton#primaryBtn:pressed {
    background-color: #EA580C;
}

QPushButton#runBtn {
    background-color: #10B981;
    color: #05261C;
    border: 1px solid #34D399;
    font-weight: 700;
}
QPushButton#runBtn:hover {
    background-color: #34D399;
}
QPushButton#runBtn:disabled {
    background-color: #132A23;
    color: #487566;
    border-color: #1C3D33;
}

QPushButton#stopBtn {
    background-color: #EF4444;
    color: #FFFFFF;
    border: 1px solid #F87171;
    font-weight: 700;
}
QPushButton#stopBtn:hover {
    background-color: #F87171;
}
QPushButton#stopBtn:disabled {
    background-color: #25171B;
    color: #774950;
    border-color: #392227;
}

QPushButton#dangerBtn {
    color: #FCA5A5;
    border-color: #5B2B31;
}
QPushButton#dangerBtn:hover {
    background-color: rgba(239, 68, 68, 0.18);
    border-color: #EF4444;
    color: #FECACA;
}

QPushButton#subtleBtn {
    background-color: transparent;
    border: 1px solid #253246;
    color: #94A3B8;
    padding: 3px 9px;
    min-height: 16px;
    font-size: 12px;
}
QPushButton#subtleBtn:hover {
    color: #F1F5F9;
    border-color: #F97316;
    background-color: #1B2433;
}

/* Menus */
QMenu {
    background-color: #161F2E;
    color: #F1F5F9;
    border: 1px solid #2D3B50;
    border-radius: 8px;
    padding: 5px;
}
QMenu::item {
    padding: 6px 18px 6px 12px;
    border-radius: 5px;
}
QMenu::item:selected {
    background-color: rgba(249, 115, 22, 0.24);
    color: #FFEDD5;
}
QMenu::separator {
    height: 1px;
    background: #263348;
    margin: 4px 8px;
}

/* Unified Inputs (exact height alignment across LineEdit, ComboBox, SpinBox) */
QComboBox, QLineEdit, QSpinBox {
    background-color: #0C121B;
    color: #F8FAFC;
    border: 1px solid #2B384C;
    border-radius: 7px;
    padding: 4px 9px;
    min-height: 22px;
}
QComboBox:hover, QLineEdit:hover, QSpinBox:hover {
    border-color: #3E4F6B;
}
QComboBox:focus, QLineEdit:focus, QSpinBox:focus {
    border: 1px solid #F97316;
}
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 24px;
    border-left: 1px solid #263348;
    border-top-right-radius: 6px;
    border-bottom-right-radius: 6px;
}
QComboBox::down-arrow {
    width: 0px;
    height: 0px;
    border-left: 5px solid transparent;
    border-right: 5px solid transparent;
    border-top: 6px solid #FB923C;
    margin-right: 2px;
}
QProgressBar {
    background-color: #0D131D;
    border: 1px solid #263348;
    border-radius: 6px;
    text-align: center;
    color: #F8FAFC;
    font-size: 11px;
    font-weight: 600;
    min-height: 16px;
    max-height: 18px;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #EA580C, stop:1 #FB923C);
    border-radius: 5px;
}
QComboBox QAbstractItemView {
    background-color: #161F2E;
    color: #F1F5F9;
    border: 1px solid #303D52;
    selection-background-color: #F97316;
    selection-color: #0B1018;
}

QSpinBox {
    padding-right: 22px;
}
QSpinBox::up-button, QSpinBox::down-button {
    subcontrol-origin: border;
    width: 18px;
    background-color: #182233;
    border-left: 1px solid #2B384C;
}
QSpinBox::up-button {
    subcontrol-position: top right;
    border-top-right-radius: 6px;
    border-bottom: 1px solid #2B384C;
}
QSpinBox::down-button {
    subcontrol-position: bottom right;
    border-bottom-right-radius: 6px;
}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {
    background-color: rgba(249, 115, 22, 0.25);
}
QSpinBox::up-arrow {
    width: 0;
    height: 0;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-bottom: 5px solid #94A3B8;
}
QSpinBox::down-arrow {
    width: 0;
    height: 0;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 5px solid #94A3B8;
}

/* Lists & Logs */
QListWidget, QTextEdit {
    background-color: #0C121B;
    color: #E2E8F0;
    border: 1px solid #233044;
    border-radius: 8px;
    padding: 4px;
    outline: 0;
}
QListWidget::item {
    padding: 7px 10px;
    border-radius: 6px;
    margin: 2px 0;
    outline: 0;
}
QListWidget::item:focus {
    outline: none;
}
QListWidget::item:hover {
    background-color: #1A2434;
}
QListWidget::item:selected {
    background-color: rgba(249, 115, 22, 0.22);
    color: #FFEDD5;
    border-left: 3px solid #F97316;
}

/* Transparent CheckBox (eliminates dark box artifact inside GroupBoxes) */
QCheckBox {
    background-color: transparent;
    spacing: 7px;
    color: #E2E8F0;
    padding: 2px 4px;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid #3B4961;
    background-color: #0C121B;
}
QCheckBox::indicator:hover {
    border-color: #F97316;
}
QCheckBox::indicator:checked {
    background-color: #F97316;
    border-color: #FB923C;
}

QSplitter::handle {
    background-color: #1B2536;
    border-radius: 2px;
}
QSplitter::handle:hover {
    background-color: #F97316;
}
"""


class FlowLayout(QLayout):
    """Responsive Qt layout that wraps child widgets cleanly and vertically centers each row."""

    def __init__(
        self,
        parent: QWidget | None = None,
        margin: int = 0,
        h_spacing: int = 6,
        v_spacing: int = 6,
    ) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._h_space = h_spacing
        self._v_space = v_spacing
        self.setContentsMargins(margin, margin, margin, margin)

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int) -> QLayoutItem | None:
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QSize(m.left() + m.right(), m.top() + m.bottom())
        return size

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        m = self.contentsMargins()
        effective = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x = effective.x()
        y = effective.y()
        line_height = 0
        row_items: list[tuple[QLayoutItem, int, QSize]] = []

        def _flush_row(cur_y: int, row_h: int) -> None:
            if test_only or not row_items:
                return
            for r_item, r_x, r_hint in row_items:
                offset_y = (row_h - r_hint.height()) // 2
                r_item.setGeometry(QRect(QPoint(r_x, cur_y + offset_y), r_hint))

        for item in self._items:
            wid = item.widget()
            if wid is not None and wid.isHidden():
                continue
            hint = item.sizeHint()
            space_x = self._h_space
            space_y = self._v_space
            next_x = x + hint.width() + space_x
            if next_x - space_x > effective.right() + 1 and line_height > 0:
                _flush_row(y, line_height)
                row_items.clear()
                x = effective.x()
                y = y + line_height + space_y
                next_x = x + hint.width() + space_x
                line_height = 0
            row_items.append((item, x, hint))
            x = next_x
            line_height = max(line_height, hint.height())

        _flush_row(y, line_height)
        return y + line_height - rect.y() + m.bottom()
