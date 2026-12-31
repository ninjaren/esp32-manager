"""各頁共用的小元件。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..errors import DeviceError


def button(text: str, on_click=None, role: str = "", tip: str = "") -> QPushButton:
    b = QPushButton(text)
    if role:
        b.setProperty("role", role)
    if tip:
        b.setToolTip(tip)
    if on_click:
        b.clicked.connect(lambda: on_click())
    return b


def label(text: str = "", name: str = "", wrap: bool = False) -> QLabel:
    w = QLabel(text)
    if name:
        w.setObjectName(name)
    w.setWordWrap(wrap)
    return w


def field_row(*widgets: QWidget) -> QWidget:
    """表單裡並排的元件；第一個佔滿剩餘寬度。"""
    box = QWidget()
    layout = QHBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    for i, w in enumerate(widgets):
        layout.addWidget(w, 0 if i else 1)
    return box


class Page(QWidget):
    """有標題列與捲動內容的頁面。"""

    def __init__(self, title: str, scroll: bool = True):
        super().__init__()
        self.setObjectName("page")
        self.header = QHBoxLayout()
        self.header.addWidget(label(title, "title"))
        self.header.addStretch(1)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 18, 24, 8)
        outer.setSpacing(12)
        outer.addLayout(self.header)
        if scroll:
            content = QWidget()
            content.setObjectName("page")
            self.area = area = QScrollArea()
            area.setWidgetResizable(True)
            area.setFrameShape(QFrame.Shape.NoFrame)
            area.setWidget(content)
            outer.addWidget(area, 1)
            self.body = QVBoxLayout(content)
            self.body.setContentsMargins(0, 0, 8, 8)
            self.body.setSpacing(10)
        else:
            self.body = outer

    def add_column(self, column: QVBoxLayout, max_width: int) -> None:
        """加入限制寬度、靠左的一欄。

        要放在水平排版裡：直接放進垂直排版的話，Qt 估算換行文字的高度時
        不會考慮寬度上限，高度會少算，欄位就被壓扁。
        """
        holder = QWidget()
        holder.setMaximumWidth(max_width)
        column.setContentsMargins(0, 0, 0, 0)
        holder.setLayout(column)
        row = QHBoxLayout()
        row.addWidget(holder, 100)
        row.addStretch(1)
        self.body.addLayout(row)
        self.body.addStretch(1)

    def set_state(self, connected: bool, busy: bool) -> None:
        """連線或忙碌狀態改變時，更新哪些按鈕可以按。"""


class Facts(QWidget):
    """一組「名稱：值」。值可以選取複製。"""

    def __init__(self):
        super().__init__()
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(18)
        self._grid.setVerticalSpacing(7)
        self._grid.setColumnStretch(1, 1)

    def set_rows(self, rows: list[tuple[str, str | QWidget]]) -> None:
        self._grid.setRowStretch(self._grid.rowCount() - 1, 0)
        while item := self._grid.takeAt(0):
            item.widget().hide()
            item.widget().deleteLater()
        for i, (name, value) in enumerate(rows):
            self._grid.addWidget(label(name, "muted"), i, 0, Qt.AlignmentFlag.AlignTop)
            if isinstance(value, str):
                value = label(value, wrap=True)
                value.setTextInteractionFlags(
                    Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard
                )
            self._grid.addWidget(value, i, 1, Qt.AlignmentFlag.AlignTop)
        self._grid.setRowStretch(self._grid.rowCount(), 1)  # 多出來的高度留在最下面


def show_error(parent: QWidget, error: DeviceError) -> None:
    box = QMessageBox(QMessageBox.Icon.Warning, "無法完成", error.message, parent=parent)
    if error.detail:
        box.setDetailedText(error.detail)
    box.addButton("關閉", QMessageBox.ButtonRole.AcceptRole)
    box.exec()


def confirm(parent: QWidget, title: str, text: str, action: str) -> bool:
    """確認無法復原的操作。預設停在「取消」。"""
    box = QMessageBox(QMessageBox.Icon.Warning, title, text, parent=parent)
    yes = box.addButton(action, QMessageBox.ButtonRole.DestructiveRole)
    no = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(no)
    box.setEscapeButton(no)
    box.exec()
    return box.clickedButton() is yes
