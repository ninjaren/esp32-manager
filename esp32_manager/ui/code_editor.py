"""程式碼編輯器：行號、Python 語法上色、自動縮排。"""

from __future__ import annotations

import keyword
import re

from PySide6.QtCore import QRect, QRegularExpression, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QSyntaxHighlighter, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QPlainTextEdit, QWidget

from . import theme


class PythonHighlighter(QSyntaxHighlighter):
    def __init__(self, document):
        super().__init__(document)

        def style(color, bold=False):
            f = QTextCharFormat()
            f.setForeground(QColor(color))
            if bold:
                f.setFontWeight(600)
            return f

        self._string, self._comment = style("#8A5A00"), style("#5F746B")
        self._words = [
            (QRegularExpression(r"\b(?:" + "|".join(keyword.kwlist) + r")\b"), style(theme.MASK, True)),
            (QRegularExpression(r"\b0[xX][0-9a-fA-F_]+\b|\b\d[\d_]*(?:\.\d+)?\b"), style(theme.DANGER)),
            (QRegularExpression(r"(?<=\bdef )\w+|(?<=\bclass )\w+"), style(theme.STEEL, True)),
            (QRegularExpression(r"^\s*@[\w.]+"), style(theme.STEEL)),
        ]
        # 字串與註解要從左到右一起掃，才不會把字串裡的 # 當成註解
        self._token = re.compile(
            r"""\"{3}|'{3}|"(?:\\.|[^"\\])*"?|'(?:\\.|[^'\\])*'?|\#.*"""
        )

    def highlightBlock(self, text: str) -> None:
        for pattern, fmt in self._words:
            it = pattern.globalMatch(text)
            while it.hasNext():
                m = it.next()
                self.setFormat(m.capturedStart(), m.capturedLength(), fmt)

        quotes = {1: '"""', 2: "'''"}
        pos, state = 0, max(self.previousBlockState(), 0)
        while True:
            if state:
                end = text.find(quotes[state], pos)
                if end < 0:
                    self.setFormat(pos, len(text) - pos, self._string)
                    break
                self.setFormat(pos, end + 3 - pos, self._string)
                pos, state = end + 3, 0
            m = self._token.search(text, pos)
            if not m:
                break
            if m[0] in ('"""', "'''"):
                state = 1 if m[0] == '"""' else 2
                self.setFormat(m.start(), 3, self._string)
            else:
                self.setFormat(m.start(), len(m[0]), self._comment if m[0][0] == "#" else self._string)
            pos = m.end()
        self.setCurrentBlockState(state)


class _LineNumbers(QWidget):
    def __init__(self, editor: CodeEditor):
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self) -> QSize:
        return QSize(self.editor.gutter_width(), 0)

    def paintEvent(self, event) -> None:
        self.editor.paint_gutter(event)


class CodeEditor(QPlainTextEdit):
    def __init__(self, text: str, python: bool):
        super().__init__()
        self.setFont(theme.code_font(11))
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 4)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self._numbers = _LineNumbers(self)
        self.blockCountChanged.connect(self._resize_gutter)
        self.updateRequest.connect(self._scroll_gutter)
        self._resize_gutter()
        self.python = python
        self._highlighter = PythonHighlighter(self.document()) if python else None
        self.setPlainText(text)
        self.document().setModified(False)

    def gutter_width(self) -> int:
        digits = max(3, len(str(self.blockCount())))
        return 16 + self.fontMetrics().horizontalAdvance("9") * digits

    def _resize_gutter(self, _count: int = 0) -> None:
        self.setViewportMargins(self.gutter_width(), 0, 0, 0)

    def _scroll_gutter(self, rect: QRect, dy: int) -> None:
        if dy:
            self._numbers.scroll(0, dy)
        else:
            self._numbers.update(0, rect.y(), self._numbers.width(), rect.height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        r = self.contentsRect()
        self._numbers.setGeometry(r.left(), r.top(), self.gutter_width(), r.height())

    def paint_gutter(self, event) -> None:
        p = QPainter(self._numbers)
        p.fillRect(event.rect(), QColor("#EEF2F0"))
        p.setFont(self.font())
        block = self.firstVisibleBlock()
        top = self.blockBoundingGeometry(block).translated(self.contentOffset()).top()
        while block.isValid() and top <= event.rect().bottom():
            height = self.blockBoundingRect(block).height()
            if block.isVisible():
                current = block.blockNumber() == self.textCursor().blockNumber()
                p.setPen(QColor(theme.INK if current else "#7C8C85"))
                p.drawText(
                    0, int(top), self._numbers.width() - 8, int(height),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, str(block.blockNumber() + 1),
                )
            block = block.next()
            top += height

    def keyPressEvent(self, event) -> None:
        cursor = self.textCursor()
        if event.key() == Qt.Key.Key_Tab and not event.modifiers():
            if cursor.hasSelection():
                self._indent(1)
            else:
                cursor.insertText(" " * (4 - cursor.positionInBlock() % 4))
        elif event.key() == Qt.Key.Key_Backtab:
            self._indent(-1)
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers():
            before = cursor.block().text()[: cursor.positionInBlock()]
            indent = before[: len(before) - len(before.lstrip())]
            if self.python and before.rstrip().endswith(":"):
                indent += "    "
            cursor.insertText("\n" + indent)
            self.ensureCursorVisible()
        else:
            super().keyPressEvent(event)

    def _indent(self, direction: int) -> None:
        cursor = self.textCursor()
        doc = self.document()
        first = doc.findBlock(cursor.selectionStart()).blockNumber()
        end = doc.findBlock(cursor.selectionEnd())
        last = end.blockNumber()
        if last > first and end.position() == cursor.selectionEnd():
            last -= 1  # 選到下一行開頭時，不縮排那一行
        cursor.beginEditBlock()
        for n in range(first, last + 1):
            edit = QTextCursor(doc.findBlockByNumber(n))
            text = edit.block().text()
            if direction > 0:
                edit.insertText("    ")
            else:
                for _ in range(min(4, len(text) - len(text.lstrip(" ")))):
                    edit.deleteChar()
        cursor.endEditBlock()
