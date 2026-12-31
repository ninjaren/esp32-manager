"""序列埠輸出與輸入。"""

from __future__ import annotations

import codecs
import re

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget

from . import theme
from .common import button, label

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_PARTIAL_ANSI = re.compile(r"\x1b(\[[0-9;?]*)?$")


class Console(QWidget):
    send = Signal(bytes)

    def __init__(self):
        super().__init__()
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._pending = ""
        self._history: list[str] = []
        self._history_pos = 0

        self.view = QPlainTextEdit(readOnly=True)
        self.view.setFont(theme.code_font())
        self.view.setMaximumBlockCount(5000)
        self.view.setAccessibleName("序列埠輸出")
        self.follow = QCheckBox("自動捲動", checked=True)
        self.interrupt = button("中斷程式", lambda: self.send.emit(b"\x03"), tip="送出 Ctrl-C")
        self.restart = button("重新啟動", tip="重置板子，讓程式從頭執行")
        self.input = QLineEdit(placeholderText="輸入文字後按 Enter 送到板子")
        self.input.setFont(theme.code_font())
        self.input.returnPressed.connect(self._submit)
        self.input.installEventFilter(self)
        self.send_button = button("傳送", self._submit)

        top = QHBoxLayout()
        top.addWidget(label("序列埠輸出", "section"))
        top.addStretch(1)
        for w in (self.follow, button("清除", self.view.clear), self.interrupt, self.restart):
            top.addWidget(w)
        bottom = QHBoxLayout()
        bottom.addWidget(self.input, 1)
        bottom.addWidget(self.send_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 6, 24, 14)
        layout.addLayout(top)
        layout.addWidget(self.view, 1)
        layout.addLayout(bottom)

    def set_state(self, connected: bool, busy: bool, running: bool) -> None:
        for w in (self.input, self.send_button):
            w.setEnabled(connected and (not busy or running))
        for w in (self.interrupt, self.restart):
            w.setEnabled(connected and not busy)

    def eventFilter(self, obj, event) -> bool:
        if obj is self.input and event.type() == QEvent.Type.KeyPress and self._history:
            step = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}.get(event.key())
            if step:
                self._history_pos = max(0, min(len(self._history), self._history_pos + step))
                self.input.setText((self._history + [""])[self._history_pos])
                return True
        return super().eventFilter(obj, event)

    def _submit(self) -> None:
        text = self.input.text()
        if text:
            self._history.append(text)
        self._history_pos = len(self._history)
        self.input.clear()
        self.send.emit(text.encode("utf-8") + b"\r\n")

    def append_bytes(self, data: bytes) -> None:
        text = self._pending + self._decoder.decode(data)
        cut = _PARTIAL_ANSI.search(text)  # 顏色碼可能被切成兩段送達
        self._pending = text[cut.start():] if cut else ""
        text = _ANSI.sub("", text[: cut.start()] if cut else text)
        self._insert(text.replace("\r", "").replace("\0", ""))

    def append_log(self, text: str) -> None:
        """本工具與 esptool 的訊息，用不同顏色和板子的輸出區分。"""
        doc_end = QTextCursor(self.view.document())
        doc_end.movePosition(QTextCursor.MoveOperation.End)
        prefix = "" if doc_end.atBlockStart() else "\n"
        self._insert(f"{prefix}{text}\n", theme.STEEL)

    def _insert(self, text: str, color: str = theme.INK) -> None:
        if not text:
            return
        bar = self.view.verticalScrollBar()
        position = bar.value()
        cursor = QTextCursor(self.view.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color))
        for i, part in enumerate(text.split("\b")):  # REPL 用退格字元刪字
            if i:
                if not cursor.atBlockStart():
                    cursor.deletePreviousChar()
            cursor.insertText(part, fmt)
        bar.setValue(bar.maximum() if self.follow.isChecked() else position)
