"""狀態頁：晶片與 flash（任何韌體）、執行狀態（MicroPython）。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QProgressBar,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import chip
from ..partitions import flash_layout, human_size
from . import theme
from .common import Facts, Page, button, label
from .flash_map import FlashMap
from .worker import DeviceWorker

_RESET_CAUSES = {1: "上電或按下 RESET", 2: "硬體重置", 3: "看門狗逾時", 4: "從深度睡眠醒來", 5: "軟體重新啟動"}


def _usage(used: int, total: int) -> QWidget:
    """用量長條加上文字。"""
    box = QWidget()
    layout = QVBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(4)
    layout.addWidget(label(f"已用 {human_size(used)}，剩下 {human_size(total - used)}"))
    bar = QProgressBar(textVisible=False, maximum=1000, value=round(used / total * 1000) if total else 0)
    layout.addWidget(bar)
    return box


def _duration(ms: int) -> str:
    s = ms // 1000
    d, h, m = s // 86400, s // 3600 % 24, s // 60 % 60
    if d:
        return f"{d} 天 {h} 小時"
    if h:
        return f"{h} 小時 {m} 分"
    return f"{m} 分 {s % 60} 秒" if m else f"{s} 秒"


def _signal(rssi: int) -> str:
    return "強" if rssi >= -60 else "普通" if rssi >= -75 else "弱"


class StatusPage(Page):
    def __init__(self, worker: DeviceWorker):
        super().__init__("狀態")
        self.worker = worker
        self.chip_info: chip.ChipInfo | None = None

        self.read_chip = button("讀取晶片資訊", self._read_chip, "primary", "任何韌體都可以用。讀取時會重置板子。")
        self.read_runtime = button(
            "讀取執行狀態", self._read_runtime, "primary", "需要 MicroPython。會中斷板子上正在執行的程式。"
        )
        self.header.addWidget(self.read_chip)
        self.header.addWidget(self.read_runtime)

        self.flash_title = label("Flash 配置", "section")
        self.flash_hint = label("", "muted", wrap=True)
        self.map = FlashMap()
        self.table_title = label("Flash 明細", "section")
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["名稱", "類型", "起始位址", "大小"])
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.currentCellChanged.connect(lambda row, *_: self.map.set_current(row))
        self.map.selected.connect(self._show_segment)

        self.chip_facts, self.runtime_facts = Facts(), Facts()
        columns = QHBoxLayout()
        columns.setSpacing(40)
        for title, facts in (("晶片", self.chip_facts), ("執行狀態", self.runtime_facts)):
            column = QVBoxLayout()
            column.setSpacing(self.body.spacing())  # 不設的話會沿用 columns 的 40
            column.addWidget(label(title, "section"))
            column.addWidget(facts)
            column.addStretch(1)
            columns.addLayout(column, 1)

        self.body.addWidget(self.flash_title)
        self.body.addWidget(self.flash_hint)
        self.body.addWidget(self.map)
        self.body.addSpacing(6)
        self.body.addLayout(columns)
        self.body.addSpacing(10)
        self.body.addWidget(self.table_title)
        self.body.addWidget(self.table)
        self.body.addStretch(1)
        self.clear()

    def set_state(self, connected: bool, busy: bool) -> None:
        self.read_chip.setEnabled(connected and not busy)
        self.read_runtime.setEnabled(connected and not busy)

    def _show_segment(self, row: int) -> None:
        self.table.selectRow(row)
        self.area.ensureWidgetVisible(self.table)

    def clear(self) -> None:
        self.chip_info = None
        self.flash_title.setText("Flash 配置")
        self._show_layout([], "按「讀取晶片資訊」，這裡會畫出 flash 裡每一塊的用途和大小。")
        self.chip_facts.set_rows([("尚未讀取", "按「讀取晶片資訊」。讀取時會重置板子。")])
        self.runtime_facts.set_rows([("尚未讀取", "按「讀取執行狀態」。需要板子上有 MicroPython，會中斷正在執行的程式。")])

    def _show_layout(self, segments, hint: str) -> None:
        self.flash_hint.setText(hint)
        self.flash_hint.setVisible(bool(hint))
        self.map.setVisible(bool(segments))
        self.table_title.setVisible(bool(segments))
        self.table.setVisible(bool(segments))
        self.map.set_segments(segments)
        self.table.clearSelection()
        self.table.setRowCount(len(segments))
        for row, s in enumerate(segments):
            for col, text in enumerate((s.name, s.detail, f"0x{s.offset:X}", human_size(s.size))):
                item = QTableWidgetItem(text)
                if s.kind == "free":
                    item.setForeground(Qt.GlobalColor.darkGray)
                if col == 2:
                    item.setFont(theme.code_font())
                self.table.setItem(row, col, item)
        self.table.resizeRowsToContents()
        height = self.table.horizontalHeader().sizeHint().height() + 4
        self.table.setFixedHeight(height + sum(self.table.rowHeight(r) for r in range(len(segments))))

    def _read_chip(self) -> None:
        def work(session):
            with session.bootloader(460800) as esp:
                return chip.read_chip_info(esp)

        self.worker.submit("讀取晶片資訊", work, self.show_chip)

    def show_chip(self, info: chip.ChipInfo) -> None:
        self.chip_info = info
        yes_no = {True: "已啟用", False: "未啟用", None: "無法讀取"}
        rows = [("型號", info.description), ("功能", "、".join(info.features) or "無法讀取")]
        for part, app in info.apps.items():
            detail = f"{app.project} {app.version}".strip()
            rows.append((f"韌體（{part}）", f"{detail}\n編譯於 {app.built}，ESP-IDF {app.idf}"))
        rows += [
            ("MAC 位址", info.mac or "無法讀取"),
            ("石英振盪器", f"{info.crystal_mhz} MHz" if info.crystal_mhz else "無法讀取"),
            ("Flash 晶片", info.flash_chip or "無法讀取"),
            ("Secure Boot", yes_no[info.secure_boot]),
            ("Flash 加密", yes_no[info.flash_encryption]),
        ]
        self.chip_facts.set_rows(rows)
        self.flash_title.setText(f"Flash 配置（{human_size(info.flash_size)}）" if info.flash_size else "Flash 配置")
        if info.partitions and info.flash_size:
            self._show_layout(flash_layout(info.partitions, info.flash_size, info.boot_offset), "")
        else:
            reason = info.partition_error or "讀不到 flash 容量"
            self._show_layout([], f"沒有可顯示的配置：{reason}。板子可能還沒燒錄韌體，可以到「韌體」頁燒錄。")

    def _read_runtime(self) -> None:
        def work(session):
            with session.board() as board:
                return board.status()

        self.worker.submit("讀取執行狀態", work, self.show_runtime)

    def show_runtime(self, s: dict) -> None:
        rows: list = [("MicroPython", s.get("release", s.get("version", "未知")))]
        if "board" in s:
            rows.append(("板子", s["board"]))
        if "freq" in s:
            rows.append(("CPU 頻率", f"{s['freq'] // 1_000_000} MHz"))
        rows.append(("記憶體", _usage(s["mem_used"], s["mem_used"] + s["mem_free"])))
        if "fs" in s:
            total, free = s["fs"]
            rows.append(("檔案空間", _usage(total - free, total)))
        if "temp" in s:
            rows.append(("晶片溫度", f"{s['temp']} °C（晶片內部，會比室溫高）"))
        if "uptime_ms" in s:
            rows.append(("已執行", _duration(s["uptime_ms"])))
        if "reset_cause" in s:
            rows.append(("上次啟動原因", _RESET_CAUSES.get(s["reset_cause"], f"代碼 {s['reset_cause']}")))
        sta = s.get("sta", {})
        if sta.get("connected"):
            rows.append(("Wi-Fi", f"已連上 {sta['ssid']}\n{sta['ip']}，訊號{_signal(sta['rssi'])}（{sta['rssi']} dBm）"))
        elif sta:
            rows.append(("Wi-Fi", "已開啟，還沒連上" if sta.get("active") else "關閉"))
        ap = s.get("ap", {})
        if ap:
            rows.append(("基地台", f"{ap.get('ssid')}（{ap.get('ip')}）" if ap.get("active") else "關閉"))
        self.runtime_facts.set_rows(rows)
