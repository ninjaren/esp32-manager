"""flash 配置圖：依實際位址順序畫出每一塊的用途與大小。"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from ..partitions import Segment, human_size
from . import theme

_BAR_HEIGHT = 64
_MIN_WIDTH = 14


class FlashMap(QWidget):
    selected = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._segments: list[Segment] = []
        self._current = -1
        self.setFixedHeight(_BAR_HEIGHT + 24)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.setAccessibleName("Flash 配置圖")

    def set_segments(self, segments: list[Segment]) -> None:
        self._segments, self._current = segments, -1
        self.update()

    def set_current(self, index: int) -> None:
        if index != self._current:
            self._current = index
            self.update()

    def _rects(self) -> list[QRectF]:
        """寬度照比例分配；太小的區塊放大到看得見，差額由大區塊吸收。"""
        if not self._segments:
            return []
        usable = self.width() - 2
        fixed: set[int] = set()
        while True:
            left = usable - _MIN_WIDTH * len(fixed)
            total = sum(s.size for i, s in enumerate(self._segments) if i not in fixed) or 1
            small = {
                i for i, s in enumerate(self._segments) if i not in fixed and s.size / total * left < _MIN_WIDTH
            }
            if not small or len(fixed | small) == len(self._segments):
                break
            fixed |= small
        rects, x = [], 1.0
        for i, s in enumerate(self._segments):
            w = _MIN_WIDTH if i in fixed else s.size / total * left
            rects.append(QRectF(x, 1, w, _BAR_HEIGHT - 2))
            x += w
        return rects

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        metrics = QFontMetrics(self.font())
        for i, (seg, rect) in enumerate(zip(self._segments, self._rects())):
            fill, text = theme.SEGMENT_COLORS[seg.kind]
            p.fillRect(rect, QColor(fill))
            if seg.kind == "free":
                p.fillRect(rect, QBrush(QColor(theme.LINE), Qt.BrushStyle.BDiagPattern))
            p.setPen(QPen(QColor(theme.SHIELD), 1))
            p.drawRect(rect)
            inner = rect.adjusted(8, 8, -6, -8)
            p.setPen(QColor(text))
            if inner.width() >= metrics.horizontalAdvance(seg.name):
                p.drawText(inner, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, seg.name)
                size = human_size(seg.size)
                if inner.width() >= metrics.horizontalAdvance(size):
                    p.drawText(inner, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom, size)
            if i == self._current:
                p.setPen(QPen(QColor(theme.INK), 3))
                p.drawRect(rect.adjusted(1, 1, -2, -2))
        if self._segments:
            last = self._segments[-1]
            base = QRectF(1, _BAR_HEIGHT + 4, self.width() - 2, 18)
            p.setPen(QColor(theme.MUTED))
            p.drawText(base, Qt.AlignmentFlag.AlignLeft, "0x0")
            p.drawText(base, Qt.AlignmentFlag.AlignRight, f"0x{last.offset + last.size:X}")

    def _index_at(self, pos) -> int:
        return next((i for i, r in enumerate(self._rects()) if r.contains(pos)), -1)

    def mouseMoveEvent(self, event) -> None:
        i = self._index_at(event.position())
        if i < 0:
            QToolTip.hideText()
            return
        s = self._segments[i]
        detail = f"（{s.detail}）" if s.detail else ""
        QToolTip.showText(
            event.globalPosition().toPoint(), f"{s.name}{detail}\n從 0x{s.offset:X} 開始，{human_size(s.size)}", self
        )

    def mousePressEvent(self, event) -> None:
        i = self._index_at(event.position())
        if i >= 0:
            self.selected.emit(i)
