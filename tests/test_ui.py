"""實際操作視窗（不顯示在螢幕上），另一端是模擬裝置。"""

import sys
import time
from collections import Counter

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QComboBox, QLabel

from esp32_manager.__main__ import create_app
from esp32_manager.simulator import chip as sim
from esp32_manager.ui import files_page, firmware_page, main_window, theme
from esp32_manager.ui.main_window import MainWindow


class Driver:
    def __init__(self, window, app):
        self.w, self.app = window, app

    def wait(self, condition, seconds=15):
        end = time.monotonic() + seconds
        while not condition():
            assert time.monotonic() < end, "等待逾時"
            self.app.processEvents()
            time.sleep(0.005)
        self.app.processEvents()

    def idle(self):
        worker = self.w.worker
        self.wait(lambda: worker._jobs.empty() and worker.current is None)
        for _ in range(5):
            self.app.processEvents()
            time.sleep(0.01)
        self.wait(lambda: worker._jobs.empty() and worker.current is None and not self.w._busy)

    def open(self, name):
        files = self.w.files
        count = files.tabs.count()
        files._open_item(files.tree.findItems(name, Qt.MatchFlag.MatchExactly | Qt.MatchFlag.MatchRecursive)[0])
        self.wait(lambda: files.tabs.count() > count)
        self.idle()
        return files._current()


@pytest.fixture(scope="session")
def app():
    return create_app()


@pytest.fixture
def ui(app, tmp_path, monkeypatch):
    vars(sim.CHIP).update(vars(sim.SimulatedChip()))
    problems = []
    monkeypatch.setattr(sys, "excepthook", lambda *a: problems.append(a))
    monkeypatch.setattr(main_window, "show_error", lambda _p, e: problems.append((e.message, e.detail)))
    window = MainWindow(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    window.port.setCurrentIndex(window.port.count() - 1)
    driver = Driver(window, app)
    window.connect_button.click()
    driver.wait(lambda: window._connected)
    driver.idle()
    driver.problems = problems
    yield driver
    window.worker.shutdown()
    assert window.worker.isFinished()
    assert not problems


def test_status(ui):
    ui.w.status.read_chip.click()
    ui.idle()
    assert ui.w.status.chip_info.chip == "ESP32"
    assert ui.w.status.table.rowCount() == 7
    ui.w.status.read_runtime.click()
    ui.idle()


def test_status_titles_sit_close_to_their_content(ui):
    """「晶片」「執行狀態」和下方內容的距離，要和頁面其他標題一樣。"""
    page = ui.w.status
    page.read_chip.click()
    page.read_runtime.click()
    ui.idle()
    titles = {t.text(): t.geometry() for t in page.findChildren(QLabel, "section")}
    for name, facts in (("晶片", page.chip_facts), ("執行狀態", page.runtime_facts)):
        assert facts.y() - (titles[name].y() + titles[name].height()) == page.body.spacing()


def test_settings(ui):
    page = ui.w.config
    page.wifi_on.setChecked(True)
    page.scan_button.click()
    ui.idle()
    assert page.wifi_ssid.count() == 3
    page._pick_network(0)
    assert page.wifi_ssid.currentText() == "Demo-Home"
    page.wifi_password.edit.setText("123")
    page.save_button.click()
    assert "還沒有儲存" in page.message.text()
    page.wifi_password.edit.setText("12345678")
    page.save_button.click()
    ui.idle()
    assert "已儲存" in page.message.text()
    saved = page.config()
    page.set_config(type(saved)())
    page.load_button.click()
    ui.idle()
    assert page.config() == saved


def test_form_fields_are_not_squashed(ui):
    """視窗縮到最小、錯誤訊息全部出現時，欄位仍要完整顯示。"""
    ui.w.resize(ui.w.minimumSize())
    ui.w.nav[1].click()
    page = ui.w.config
    page._show_problems(dict.fromkeys(page._inputs, "有問題"))
    ui.idle()
    for field in page._inputs.values():
        assert field.parentWidget().height() >= field.sizeHint().height()
    ui.w.nav[3].click()
    ui.idle()
    assert ui.w.firmware.path.parentWidget().height() >= ui.w.firmware.path.sizeHint().height()


def test_dropdown_highlight_is_readable(ui):
    """選到的那一列要有深色底和白字，不能只有字變白。"""
    combos = ui.w.findChildren(QComboBox)
    assert len(combos) >= 5
    for combo in combos:
        if not combo.count():
            combo.addItem("Demo")
        view = combo.view()
        view.window().setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        combo.showPopup()
        view.setCurrentIndex(combo.model().index(combo.count() - 1, 0))
        ui.idle()
        row = view.visualRect(view.currentIndex())
        image = view.viewport().grab(row).toImage()
        colors = Counter(image.pixelColor(x, y).name() for x in range(image.width()) for y in range(image.height()))
        assert colors.most_common(1)[0][0] == theme.MASK.lower(), combo.accessibleName()
        assert colors["#ffffff"], combo.accessibleName()
        combo.hidePopup()


def test_edit_save_run_stop(ui):
    files = ui.w.files
    files.reload()
    ui.idle()
    doc = ui.open("main.py")
    doc.insertPlainText("print('改過了')\n")
    assert files.unsaved() == ["/main.py"]
    files.save_current()
    ui.idle()
    assert files.unsaved() == []
    assert sim.CHIP.repl.fs.files["/main.py"].startswith("print('改過了')\n".encode())
    files.run_current()
    ui.wait(lambda: "改過了" in ui.w.console.view.toPlainText())
    assert files.stop_button.isEnabled()
    files.stop_button.click()
    ui.idle()
    assert "程式已停止" in ui.w.console.view.toPlainText()


def test_new_file_folder_rename_delete(ui, monkeypatch):
    files = ui.w.files
    names = iter(["lib", "blink.py", "led.py"])
    monkeypatch.setattr(files, "_ask_name", lambda *_a: next(names))
    monkeypatch.setattr(files_page, "confirm", lambda *_a: True)
    files.reload()
    ui.idle()
    files._new_folder()
    ui.idle()
    select = lambda name: files.tree.setCurrentItem(  # noqa: E731
        files.tree.findItems(name, Qt.MatchFlag.MatchExactly | Qt.MatchFlag.MatchRecursive)[0]
    )
    select("lib")
    files._new_file()
    files._current().insertPlainText("x = 1\r\n")
    files.save_current()
    ui.idle()
    assert files._current().path == "/lib/blink.py"
    select("blink.py")
    files._rename()
    ui.idle()
    assert files._current().path == "/lib/led.py"
    select("lib")
    files._delete()
    ui.idle()
    assert not [f for f in files._files if f.path.startswith("/lib")]


def test_flash_firmware(ui, tmp_path, monkeypatch):
    monkeypatch.setattr(firmware_page, "confirm", lambda *_a: True)
    path = tmp_path / "fw.bin"
    path.write_bytes(b"\xe9\x01\x02\x20" + b"\0" * 5000)
    page = ui.w.firmware
    page.set_image(str(path))
    assert page.address.text() == "0x1000"
    page.flash_button.click()
    ui.idle()
    assert "通過驗證" in page.message.text()
    assert sim.CHIP.flash[0x1000 : 0x1000 + 5004] == path.read_bytes()


def test_unplug_updates_ui(ui, monkeypatch):
    def gone():
        raise OSError("gone")

    monkeypatch.setattr(sim.CHIP, "host_waiting", gone)
    ui.wait(lambda: not ui.w._connected)
    assert ui.w.connect_button.text() == "連線"
    assert "連線中斷" in ui.w.console.view.toPlainText()
