"""設定頁：裝置名稱、Wi-Fi、基地台、CPU 頻率。"""

from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLineEdit, QVBoxLayout

from .. import board_config as bc
from .common import Page, button, confirm, field_row, label
from .worker import DeviceWorker


class _Password:
    def __init__(self):
        self.edit = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        show = QCheckBox("顯示")
        show.toggled.connect(
            lambda on: self.edit.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password)
        )
        self.row = field_row(self.edit, show)


class SettingsPage(Page):
    def __init__(self, worker: DeviceWorker):
        super().__init__("設定")
        self.worker = worker
        self._connected = self._busy = False

        self.load_button = button("從板子讀取", self._load)
        self.save_button = button("儲存到板子", self._save, "primary")
        self.header.addWidget(self.load_button)
        self.header.addWidget(self.save_button)

        self.hostname = QLineEdit(placeholderText="例如 desk-lamp")
        self.cpu = QComboBox()
        self.cpu.addItem("不變更", 0)
        for mhz in bc.CPU_CHOICES:
            self.cpu.addItem(f"{mhz} MHz", mhz)

        self.wifi_on = QCheckBox("開機時連上 Wi-Fi")
        self.wifi_ssid = QComboBox(editable=True)
        self.wifi_ssid.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.wifi_ssid.lineEdit().setPlaceholderText("Wi-Fi 名稱")
        self.wifi_ssid.activated.connect(self._pick_network)
        self.scan_button = button("掃描", self._scan, tip="由板子搜尋附近的 Wi-Fi")
        self.wifi_password = _Password()

        self.ap_on = QCheckBox("讓板子自己開一個 Wi-Fi 基地台")
        self.ap_ssid = QLineEdit(placeholderText="基地台名稱")
        self.ap_password = _Password()

        self._inputs = {
            "hostname": self.hostname,
            "wifi_ssid": self.wifi_ssid.lineEdit(),
            "wifi_password": self.wifi_password.edit,
            "ap_ssid": self.ap_ssid,
            "ap_password": self.ap_password.edit,
        }
        self._errors = {name: label("", "error") for name in self._inputs}

        self.message = label("", "muted", wrap=True)
        column = QVBoxLayout()
        column.setSpacing(8)
        column.addWidget(
            label(
                "設定會存在板子上，每次開機時套用。需要板子上有 MicroPython。"
                "Wi-Fi 密碼是以明碼存在板子裡，拿到板子的人都讀得到。",
                "muted", wrap=True,
            )
        )
        column.addWidget(self.message)
        for title, switch, rows in (
            ("一般", None, [("裝置名稱", self.hostname, "hostname"), ("CPU 頻率", self.cpu, "")]),
            ("Wi-Fi", self.wifi_on, [("名稱", field_row(self.wifi_ssid, self.scan_button), "wifi_ssid"), ("密碼", self.wifi_password.row, "wifi_password")]),
            ("基地台", self.ap_on, [("名稱", self.ap_ssid, "ap_ssid"), ("密碼", self.ap_password.row, "ap_password")]),
        ):
            column.addSpacing(8)
            column.addWidget(label(title, "section"))
            if switch:
                column.addWidget(switch)
                switch.toggled.connect(self._refresh)
            form = QFormLayout()
            form.setHorizontalSpacing(18)
            form.setVerticalSpacing(8)
            for text, widget, field in rows:
                name = label(text)
                name.setMinimumWidth(70)
                form.addRow(name, widget)
                if field:
                    self._errors[field].hide()
                    form.addRow("", self._errors[field])
            column.addLayout(form)
        column.addSpacing(16)
        self.remove_button = button("移除板子上的設定", self._remove, "danger")
        footer = QHBoxLayout()
        footer.addWidget(self.remove_button)
        footer.addStretch(1)
        column.addLayout(footer)

        self.add_column(column, 620)
        self._refresh()

    # --- 表單 ---------------------------------------------------------

    def set_state(self, connected: bool, busy: bool) -> None:
        self._connected, self._busy = connected, busy
        self._refresh()

    def _refresh(self) -> None:
        ready = self._connected and not self._busy
        for w in (self.load_button, self.save_button, self.remove_button):
            w.setEnabled(ready)
        self.wifi_ssid.setEnabled(self.wifi_on.isChecked())
        self.wifi_password.row.setEnabled(self.wifi_on.isChecked())
        self.scan_button.setEnabled(ready and self.wifi_on.isChecked())
        self.ap_ssid.setEnabled(self.ap_on.isChecked())
        self.ap_password.row.setEnabled(self.ap_on.isChecked())

    def config(self) -> bc.BoardConfig:
        return bc.BoardConfig(
            hostname=self.hostname.text().strip(),
            wifi_enabled=self.wifi_on.isChecked(),
            wifi_ssid=self.wifi_ssid.currentText(),
            wifi_password=self.wifi_password.edit.text(),
            ap_enabled=self.ap_on.isChecked(),
            ap_ssid=self.ap_ssid.text(),
            ap_password=self.ap_password.edit.text(),
            cpu_mhz=self.cpu.currentData(),
        )

    def set_config(self, c: bc.BoardConfig) -> None:
        self.hostname.setText(c.hostname)
        self.wifi_on.setChecked(c.wifi_enabled)
        self.wifi_ssid.setEditText(c.wifi_ssid)
        self.wifi_password.edit.setText(c.wifi_password)
        self.ap_on.setChecked(c.ap_enabled)
        self.ap_ssid.setText(c.ap_ssid)
        self.ap_password.edit.setText(c.ap_password)
        if self.cpu.findData(c.cpu_mhz) < 0:
            self.cpu.addItem(f"{c.cpu_mhz} MHz", c.cpu_mhz)
        self.cpu.setCurrentIndex(self.cpu.findData(c.cpu_mhz))
        self._show_problems({})

    def _show_problems(self, problems: dict[str, str]) -> None:
        for name, widget in self._inputs.items():
            text = problems.get(name, "")
            self._errors[name].setText(text)
            self._errors[name].setVisible(bool(text))
            widget.setProperty("invalid", bool(text))
            widget.style().unpolish(widget)
            widget.style().polish(widget)
        if problems:
            self._inputs[next(iter(problems))].setFocus()

    # --- 板子 ---------------------------------------------------------

    def _load(self) -> None:
        def work(session):
            with session.board() as board:
                return bc.load(board)

        def done(config):
            self.set_config(config or bc.BoardConfig())
            self.message.setText("已從板子讀取設定。" if config else "板子上還沒有設定。填好後按「儲存到板子」。")

        self.worker.submit("讀取設定", work, done)

    def _save(self) -> None:
        config = self.config()
        problems = config.problems()
        self._show_problems(problems)
        if problems:
            self.message.setText("有欄位需要修正，還沒有儲存。")
            return

        def work(session):
            with session.board() as board:
                return bc.save(board, config)

        def done(errors):
            if errors:
                self.message.setText("設定已儲存，但有項目套用失敗：" + "；".join(errors))
            else:
                wifi = "Wi-Fi 要幾秒才會連上，可以到「狀態」頁確認。" if config.wifi_enabled else ""
                self.message.setText("設定已儲存到板子並套用。" + wifi)

        self.worker.submit("儲存設定", work, done)

    def _remove(self) -> None:
        if not confirm(
            self, "移除設定",
            "會刪除板子上的 esp32_config.json 和 esp32_setup.py，並移除 boot.py 裡由本工具加上的區塊。"
            "你自己寫的程式不受影響。",
            "移除設定",
        ):
            return

        def work(session):
            with session.board() as board:
                bc.remove(board)

        self.worker.submit("移除設定", work, lambda _r: self.message.setText("已移除板子上的設定。"))

    def _scan(self) -> None:
        def work(session):
            with session.board() as board:
                return board.scan_wifi()

        def done(networks):
            typed = self.wifi_ssid.currentText()
            self.wifi_ssid.clear()
            for ssid, rssi, locked in networks:
                self.wifi_ssid.addItem(f"{ssid}（{rssi} dBm{'' if locked else '，沒有密碼'}）", ssid)
            self.wifi_ssid.setCurrentIndex(-1)
            self.wifi_ssid.setEditText(typed)
            self.message.setText(f"找到 {len(networks)} 個 Wi-Fi，從名稱欄的選單挑選。" if networks else "附近沒有找到 Wi-Fi。")

        self.worker.submit("掃描 Wi-Fi", work, done)

    def _pick_network(self, index: int) -> None:
        # 選單顯示訊號強度，欄位裡只留名稱
        self.wifi_ssid.setEditText(self.wifi_ssid.itemData(index))
