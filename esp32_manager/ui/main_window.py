"""主視窗：左側連線與導覽，右側頁面，下方序列埠輸出。"""

from __future__ import annotations

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..ports import available_ports
from ..simulator import SIMULATOR_URL
from .common import button, label, show_error
from .console import Console
from .files_page import FilesPage
from .firmware_page import FirmwarePage
from .settings_page import SettingsPage
from .status_page import StatusPage
from .worker import DeviceWorker

BAUDS = (9600, 57600, 74880, 115200, 230400, 460800, 921600)


class MainWindow(QMainWindow):
    def __init__(self, settings: QSettings | None = None):
        super().__init__()
        self.settings = settings or QSettings("ESP32 Manager", "ESP32 Manager")
        self.setWindowTitle("ESP32 管理工具")
        self.resize(1180, 820)
        self.setMinimumSize(900, 620)
        self.worker = DeviceWorker(self)
        self._connected = False
        self._busy = ""
        self._running = False
        self._last_device = ""

        self.status = StatusPage(self.worker)
        self.config = SettingsPage(self.worker)
        self.files = FilesPage(self.worker)
        self.firmware = FirmwarePage(self.worker)
        self.pages = [("狀態", self.status), ("設定", self.config), ("檔案", self.files), ("韌體", self.firmware)]
        self.stack = QStackedWidget()
        for _name, page in self.pages:
            self.stack.addWidget(page)
        self.console = Console()

        right = QSplitter(Qt.Orientation.Vertical)
        right.addWidget(self.stack)
        right.addWidget(self.console)
        right.setSizes([560, 260])
        right.setStretchFactor(0, 1)
        right.setCollapsible(0, False)
        root = QWidget()
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_sidebar())
        layout.addWidget(right, 1)
        self.setCentralWidget(root)

        self.worker.output.connect(self.console.append_bytes)
        self.worker.log.connect(self.console.append_log)
        self.worker.progress.connect(self._on_progress)
        self.worker.busy.connect(self._on_busy)
        self.worker.connection.connect(self._on_connection)
        self.worker.failed.connect(lambda e: show_error(self, e))
        self.console.send.connect(self.worker.send)
        self.console.restart.clicked.connect(lambda: self.worker.submit("重新啟動", lambda s: s.hard_reset()))
        self.files.program_running.connect(self._on_running)

        self.refresh_ports()
        self._update_state()
        self.worker.start()

    def _build_sidebar(self) -> QWidget:
        side = QWidget(objectName="sidebar")
        side.setFixedWidth(248)
        layout = QVBoxLayout(side)
        layout.setContentsMargins(0, 20, 0, 16)
        layout.setSpacing(4)

        self.port = QComboBox()
        self.port.setAccessibleName("連接埠")
        self.port.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.port.currentIndexChanged.connect(lambda _i: self._update_state())
        self.refresh = button("重新整理", self.refresh_ports, tip="重新尋找連接埠")
        self.baud = QComboBox()
        self.baud.setAccessibleName("鮑率")
        for b in BAUDS:
            self.baud.addItem(str(b), b)
        self.baud.setCurrentIndex(max(0, self.baud.findData(self.settings.value("baud", 115200, int))))
        self.connect_button = button("連線", self._toggle_connection, "connect")
        self.notice = label("目前是模擬裝置，所有數值都不是真的。", "notice", wrap=True)

        top = QVBoxLayout()
        top.setContentsMargins(16, 0, 16, 14)
        top.setSpacing(6)
        top.addWidget(label("ESP32", "brand"))
        top.addSpacing(6)
        top.addWidget(label("連接埠"))
        top.addWidget(self.port)
        top.addWidget(label("鮑率"))
        top.addWidget(self.baud)
        top.addSpacing(4)
        buttons = QHBoxLayout()
        buttons.addWidget(self.connect_button, 1)
        buttons.addWidget(self.refresh)
        top.addLayout(buttons)
        top.addWidget(self.notice)
        layout.addLayout(top)

        group = QButtonGroup(self)
        self.nav: list[QPushButton] = []
        for i, (name, _page) in enumerate(self.pages):
            nav = QPushButton(name, objectName="nav", checkable=True, checked=i == 0)
            nav.clicked.connect(lambda _c, i=i: self.stack.setCurrentIndex(i))
            group.addButton(nav)
            self.nav.append(nav)
            layout.addWidget(nav)
        layout.addStretch(1)

        self.activity = label("", wrap=True)
        self.progress = QProgressBar(textVisible=False)
        bottom = QVBoxLayout()
        bottom.setContentsMargins(16, 0, 16, 0)
        bottom.addWidget(self.activity)
        bottom.addWidget(self.progress)
        layout.addLayout(bottom)
        return side

    # --- 連線 ---------------------------------------------------------

    def refresh_ports(self) -> None:
        wanted = self.port.currentData() or self.settings.value("port", "")
        ports = available_ports()
        self.port.clear()
        for p in ports:
            self.port.addItem(p.label, p.device)
            self.port.setItemData(self.port.count() - 1, p.label, Qt.ItemDataRole.ToolTipRole)
        index = self.port.findData(wanted)
        # 新插上的 ESP32 優先於上次用的模擬裝置
        if index < 0 or (wanted == SIMULATOR_URL and ports[0].likely):
            index = 0 if ports[0].likely else self.port.count() - 1
        self.port.setCurrentIndex(index)

    def _toggle_connection(self) -> None:
        if self._connected:
            self.worker.submit("中斷連線", lambda s: s.close())
            return
        device, baud = self.port.currentData(), self.baud.currentData()
        self.settings.setValue("port", device)
        self.settings.setValue("baud", baud)
        if device != self._last_device:
            self._last_device = device
            self.status.clear()
            self.files.clear()
        self.worker.submit("連線", lambda s: s.open(device, baud))

    def _on_connection(self, connected: bool, reason: str) -> None:
        self._connected = connected
        self.console.append_log(f"已連線到 {self.port.currentText()}" if connected else reason or "已中斷連線")
        self._update_state()

    # --- 狀態 ---------------------------------------------------------

    def _on_busy(self, name: str) -> None:
        self._busy = name
        self.progress.setRange(0, 0)  # 還不知道進度時顯示跑動的長條
        self._update_state()

    def _on_progress(self, current: int, total: int) -> None:
        if self._busy and total:
            self.progress.setRange(0, 1000)
            self.progress.setValue(round(current / total * 1000))
            self.activity.setText(f"{self._busy}（{current * 100 // total}%）")

    def _on_running(self, running: bool) -> None:
        self._running = running
        self._update_state()

    def _update_state(self) -> None:
        busy = bool(self._busy)
        for _name, page in self.pages:
            page.set_state(self._connected, busy)
        self.console.set_state(self._connected, busy, self._running)
        self.connect_button.setText("中斷連線" if self._connected else "連線")
        self.connect_button.setEnabled(not busy and self.port.count() > 0)
        for w in (self.port, self.baud, self.refresh):
            w.setEnabled(not self._connected and not busy)
        self.notice.setVisible(self.port.currentData() == SIMULATOR_URL)
        self.progress.setVisible(busy)
        self.activity.setText(self._busy or ("已連線" if self._connected else "尚未連線"))

    def closeEvent(self, event) -> None:
        job = self.worker.current
        if job is not None and not job.stoppable:
            QMessageBox.warning(self, "還不能關閉", f"「{job.label}」還在進行，請等它完成再關閉。")
            event.ignore()
            return
        if not self.files.confirm_close():
            event.ignore()
            return
        self.worker.shutdown()
        event.accept()
