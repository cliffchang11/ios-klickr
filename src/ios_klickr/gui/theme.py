"""Modern Dark + Ember Orange theme stylesheet and responsive FlowLayout for iOS Klick'r."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QLayout, QLayoutItem, QSizePolicy, QWidget

APP_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #0F141C;
    color: #F1F5F9;
    font-family: "Noto Sans CJK TC", "Microsoft JhengHei", "PingFang TC", "Segoe UI", sans-serif;
    font-size: 13px;
}

QGroupBox {
    background-color: #161D29;
    border: 1px solid #263142;
    border-radius: 10px;
    margin-top: 12px;
    padding: 12px 10px 10px 10px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 0 6px;
    color: #FB923C;
    background-color: #161D29;
    border-radius: 4px;
}

QLabel {
    background-color: transparent;
    color: #E2E8F0;
}
QLabel#statusBarLabel {
    background-color: #161D29;
    border: 1px solid #263142;
    border-radius: 8px;
    padding: 6px 10px;
    color: #CBD5E1;
    font-size: 12px;
}

QPushButton {
    background-color: #1E2736;
    color: #F1F5F9;
    border: 1px solid #303D52;
    border-radius: 8px;
    padding: 6px 12px;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #283447;
    border-color: #F97316;
}
QPushButton:pressed {
    background-color: #1A2230;
}
QPushButton:disabled {
    background-color: #141A24;
    color: #64748B;
    border-color: #1E2736;
}
QPushButton:checked {
    background-color: rgba(249, 115, 22, 0.22);
    color: #FDBA74;
    border: 1px solid #F97316;
    font-weight: 600;
}

QPushButton#primaryBtn {
    background-color: #F97316;
    color: #0F141C;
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
    color: #06281E;
    border: 1px solid #34D399;
    font-weight: 700;
}
QPushButton#runBtn:hover {
    background-color: #34D399;
}
QPushButton#runBtn:disabled {
    background-color: #142B24;
    color: #4B7A6B;
    border-color: #1D3E34;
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
    background-color: #26181C;
    color: #7A4B52;
    border-color: #3B2328;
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

QComboBox, QLineEdit, QSpinBox {
    background-color: #0F141C;
    color: #F8FAFC;
    border: 1px solid #2E3A4E;
    border-radius: 7px;
    padding: 5px 9px;
    min-height: 20px;
}
QComboBox:focus, QLineEdit:focus, QSpinBox:focus {
    border: 1px solid #F97316;
}
QComboBox::drop-down {
    border: none;
    width: 22px;
}
QComboBox QAbstractItemView {
    background-color: #161D29;
    color: #F1F5F9;
    border: 1px solid #303D52;
    selection-background-color: #F97316;
    selection-color: #0F141C;
}

QListWidget, QTextEdit {
    background-color: #0F141C;
    color: #E2E8F0;
    border: 1px solid #263142;
    border-radius: 8px;
    padding: 4px;
}
QListWidget::item {
    padding: 6px 8px;
    border-radius: 6px;
    margin: 1px 0;
}
QListWidget::item:hover {
    background-color: #1E2736;
}
QListWidget::item:selected {
    background-color: rgba(249, 115, 22, 0.24);
    color: #FFEDD5;
    border-left: 3px solid #F97316;
}

QCheckBox {
    spacing: 6px;
    color: #E2E8F0;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid #3B4961;
    background-color: #0F141C;
}
QCheckBox::indicator:checked {
    background-color: #F97316;
    border-color: #FB923C;
}

QSplitter::handle {
    background-color: #1E2736;
    border-radius: 2px;
}
QSplitter::handle:hover {
    background-color: #F97316;
}

QScrollArea {
    background-color: transparent;
    border: none;
}
QScrollBar:vertical {
    background: #0F141C;
    width: 8px;
    border-radius: 4px;
}
QScrollBar::handle:vertical {
    background: #2E3A4E;
    min-height: 24px;
    border-radius: 4px;
}
QScrollBar::handle:vertical:hover {
    background: #F97316;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
"""


class FlowLayout(QLayout):
    """Responsive Qt layout that wraps child widgets onto new rows as width shrinks."""

    def __init__(self, parent: QWidget | None = None, margin: int = 0, h_spacing: int = 6, v_spacing: int = 6) -> None:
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

        for item in self._items:
            wid = item.widget()
            if wid is not None and wid.isHidden():
                continue
            hint = item.sizeHint()
            space_x = self._h_space
            space_y = self._v_space
            next_x = x + hint.width() + space_x
            if next_x - space_x > effective.right() + 1 and line_height > 0:
                x = effective.x()
                y = y + line_height + space_y
                next_x = x + hint.width() + space_x
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x = next_x
            line_height = max(line_height, hint.height())

        return y + line_height - rect.y() + m.bottom()

