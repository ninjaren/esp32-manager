"""韌體頁：燒錄、備份、清除。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLineEdit, QVBoxLayout

from .. import chip
from ..firmware import FirmwareImage, inspect_image
from ..partitions import human_size
from .common import Page, button, confirm, field_row, label
from .worker import DeviceWorker

MICROPYTHON_URL = "https://micropython.org/download/?port=esp32"


class FirmwarePage(Page):
    def __init__(self, worker: DeviceWorker):
        super().__init__("韌體")
        self.worker = worker
        self.image: FirmwareImage | None = None
        self._connected = self._busy = False

        self.path = QLineEdit(readOnly=True, placeholderText="尚未選擇檔案")
        self.address = QLineEdit(placeholderText="例如 0x1000")
        self.address.textChanged.connect(self._refresh)
        self.speed = QComboBox()
        for baud, note in ((115200, "最穩定"), (460800, "建議"), (921600, "最快")):
            self.speed.addItem(f"{baud}（{note}）", baud)
        self.speed.setCurrentIndex(1)
        self.erase_first = QCheckBox("寫入前先清除整個 flash")
        self.erase_first.setToolTip("換成另一種韌體時建議勾選。板子上的檔案和設定會一併清除。")
        self.summary = label("選擇 .bin 檔後，會自動判斷適用的晶片和寫入位址。", "muted", wrap=True)
        self.summary.setMinimumWidth(560)
        self.message = label("", "muted", wrap=True)

        form = QFormLayout()
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(8)
        form.addRow("韌體檔", field_row(self.path, button("選擇檔案", self._choose)))
        form.addRow("", self.summary)
        form.addRow("寫入位址", self.address)
        form.addRow("燒錄速度", self.speed)
        form.addRow("", self.erase_first)

        self.flash_button = button("燒錄韌體", self._flash, "primary")
        get_firmware = button("前往 MicroPython 下載頁", lambda: QDesktopServices.openUrl(QUrl(MICROPYTHON_URL)))
        actions = QHBoxLayout()
        actions.addWidget(self.flash_button)
        actions.addWidget(get_firmware)
        actions.addStretch(1)

        self.backup_button = button("備份整個 flash", self._backup)
        self.erase_button = button("清除整個 flash", self._erase, "danger")
        care = QHBoxLayout()
        care.addWidget(self.backup_button)
        care.addWidget(self.erase_button)
        care.addStretch(1)

        column = QVBoxLayout()
        column.setSpacing(10)
        column.addWidget(self.message)
        column.addWidget(label("燒錄", "section"))
        column.addLayout(form)
        column.addLayout(actions)
        column.addSpacing(18)
        column.addWidget(label("備份與清除", "section"))
        column.addWidget(
            label("備份檔包含板子上的所有內容，之後可以從位址 0x0 燒回同一塊板子。裡面也包含儲存過的 Wi-Fi 密碼。", "muted", wrap=True)
        )
        column.addLayout(care)
        self.add_column(column, 680)
        self._refresh()

    def set_state(self, connected: bool, busy: bool) -> None:
        self._connected, self._busy = connected, busy
        self._refresh()

    def _address(self) -> int | None:
        try:
            value = int(self.address.text().strip(), 0)
            return value if value >= 0 else None
        except ValueError:
            return None

    def _refresh(self) -> None:
        ready = self._connected and not self._busy
        self.flash_button.setEnabled(ready and self.image is not None and self._address() is not None)
        self.backup_button.setEnabled(ready)
        self.erase_button.setEnabled(ready)

    def _choose(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "選擇韌體檔", "", "韌體 (*.bin);;所有檔案 (*)")
        if path:
            self.set_image(path)

    def set_image(self, path: str) -> None:
        try:
            self.image = inspect_image(path)
        except OSError as e:
            self.image = None
            self.path.clear()
            self.summary.setText(f"無法讀取這個檔案：{e.strerror or e}")
        else:
            self.path.setText(str(self.image.path))
            self.summary.setText(f"{human_size(self.image.size)}。{self.image.summary}")
            self.address.setText("" if self.image.address is None else f"0x{self.image.address:X}")
        self._refresh()

    def _flash(self) -> None:
        image, address, erase = self.image, self._address(), self.erase_first.isChecked()
        baud = self.speed.currentData()
        lines = [f"要把 {image.path.name} 寫到 0x{address:X} 嗎？"]
        if image.address is None:
            lines.append("看不出這個檔案是哪一種韌體，寫錯的話板子會無法開機，需要重新燒錄。")
        elif address != image.address:
            lines.append(f"注意：依檔案內容判斷，位址應該是 0x{image.address:X}。位址不對的話，板子會無法開機。")
        lines.append(
            "板子上的檔案和設定會全部清除，無法復原。" if erase else "寫入範圍內原本的內容會被覆蓋，無法復原。"
        )
        lines.append("過程中不要拔掉 USB 線。")
        if not confirm(self, "燒錄韌體", "\n\n".join(lines), "燒錄韌體"):
            return

        def work(session):
            with session.bootloader(baud) as esp:
                chip.write_firmware(esp, str(image.path), address, erase)

        self.message.setText("")
        self.worker.submit(
            "燒錄韌體", work, lambda _r: self.message.setText(f"已燒錄 {image.path.name}，並通過驗證。")
        )

    def _backup(self) -> None:
        name = f"esp32-backup-{datetime.now():%Y%m%d-%H%M}.bin"
        path, _ = QFileDialog.getSaveFileName(self, "儲存備份", name, "韌體 (*.bin)")
        if not path:
            return
        baud = self.speed.currentData()

        def work(session):
            with session.bootloader(baud) as esp:
                return chip.backup_flash(esp, path)

        self.worker.submit(
            "備份 flash", work, lambda size: self.message.setText(f"已備份 {human_size(size)} 到 {Path(path).name}。")
        )

    def _erase(self) -> None:
        if not confirm(
            self, "清除整個 flash",
            "板子上的韌體、檔案和設定會全部刪除，無法復原。清除後要重新燒錄韌體，板子才能使用。\n\n"
            "如果裡面有需要的東西，請先取消並備份。",
            "清除整個 flash",
        ):
            return

        def work(session):
            with session.bootloader() as esp:
                chip.erase_all(esp)

        self.worker.submit(
            "清除 flash", work, lambda _r: self.message.setText("已清除整個 flash。請燒錄新的韌體。")
        )
