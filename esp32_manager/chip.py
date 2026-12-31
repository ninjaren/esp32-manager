"""透過 bootloader 操作晶片（esptool）。任何韌體的板子都適用，但過程中會重置板子。"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

import serial
from esptool import cmds
from esp_pylib.logger import EspLog, EspLogBase
from esptool.util import FatalError

from . import partitions as pt
from .errors import DeviceError
from .firmware import AppDescription, inspect_image, parse_app_description

LogFn = Callable[[str], None]
ProgressFn = Callable[[int, int], None]

_FLASH_VENDORS = {
    0xEF: "Winbond",
    0xC8: "GigaDevice",
    0x20: "XMC",
    0xC2: "Macronix",
    0x9D: "ISSI",
    0x68: "Boya",
    0x85: "Puya",
    0x5E: "Zbit",
    0xCD: "TH",
}


@dataclass
class ChipInfo:
    chip: str
    description: str
    features: list[str] = field(default_factory=list)
    crystal_mhz: int | None = None
    mac: str | None = None
    flash_size: int | None = None
    flash_chip: str | None = None
    secure_boot: bool | None = None
    flash_encryption: bool | None = None
    partitions: list[pt.Partition] = field(default_factory=list)
    partition_error: str = ""
    boot_offset: int = 0
    apps: dict[str, AppDescription] = field(default_factory=dict)


class _LogBridge(EspLogBase):
    """把 esptool 的輸出轉成一行一行的文字與進度。"""

    def __init__(self, on_log: LogFn, on_progress: ProgressFn):
        self._on_log, self._on_progress, self._line = on_log, on_progress, ""

    def print(self, *args, **kwargs) -> None:
        text = kwargs.get("sep", " ").join(str(a) for a in args) + kwargs.get("end", "\n")
        *lines, self._line = (self._line + text).split("\n")
        for line in lines:
            if line.strip():
                self._on_log(line.rstrip())

    def _message(self, *args, **_kwargs) -> None:
        if "VID/PID" not in str(args[0] if args else ""):  # 對使用者沒有意義的提示
            self.print(*args)

    err = warn = note = hint = warning = error = _message

    def debug(self, *args) -> None:
        pass

    def set_verbosity(self, mode) -> None:
        pass

    def progress_bar(self, cur_iter, total_iters, prefix="", suffix="", bar_length=30) -> None:
        self._on_progress(cur_iter, total_iters)


def _explain(error: BaseException) -> DeviceError:
    text = str(error)
    if "Could not open" in text:
        message = "無法開啟連接埠。請確認 USB 線已接好，而且沒有其他程式正在使用它。"
    elif "Failed to connect" in text or "No serial data" in text:
        message = (
            "板子沒有進入燒錄模式。請按住板子上的 BOOT 鍵，再按一下 EN（RESET）鍵，"
            "放開 BOOT 後重試。也請確認 USB 線不是只能充電的那種。"
        )
    elif "will not fit" in text:
        message = "韌體放不進這塊板子的 flash。請確認檔案和寫入位址。"
    elif "Active security features" in text or "encryption enabled" in text.lower():
        message = "這顆晶片啟用了 Secure Boot 或 flash 加密。為了避免板子報廢，已停止操作。"
    elif "is not an " in text or "requires chip revision" in text:
        message = "韌體和這顆晶片不相容，沒有寫入。請換成對應型號的韌體。"
    elif "MD5 of file does not match" in text or "Write failed" in text:
        message = "寫入後的驗證沒有通過。請降低燒錄速度，或換一條 USB 線再試。"
    else:
        message = "和晶片通訊時發生錯誤。"
    return DeviceError(message, text)


@contextmanager
def bootloader(device: str, baud: int, on_log: LogFn, on_progress: ProgressFn) -> Iterator:
    """進入 bootloader，yield esptool 的 loader；結束後重置板子並關閉連接埠。"""
    previous = EspLog.instance
    EspLog.set_logger(_LogBridge(on_log, on_progress))
    esp = None
    try:
        esp = cmds.detect_chip(device)
        port = esp._port
        try:
            esp = cmds.run_stub(esp)
            if baud > port.baudrate:
                esp.change_baud(baud)
            cmds.attach_flash(esp)
            yield esp
        finally:
            try:
                if port.is_open:
                    cmds.reset_chip(esp, "hard-reset")
            except (FatalError, serial.SerialException, OSError) as e:
                on_log(f"無法自動重置板子，請按一下 EN（RESET）鍵：{e}")
            finally:
                port.close()
    except (FatalError, serial.SerialException, OSError, SystemExit) as e:
        raise _explain(e) from e
    finally:
        EspLog.instance = previous


def _try(fn, default=None):
    """有些晶片或安全模式不支援某些查詢；那一欄留空就好。"""
    try:
        return fn()
    except (FatalError, NotImplementedError, KeyError):
        return default


def flash_size_bytes(esp) -> int | None:
    text = _try(lambda: cmds.detect_flash_size(esp))
    match = re.fullmatch(r"(\d+)(KB|MB)", text or "")
    return int(match[1]) * (1024 if match[2] == "KB" else 1024 * 1024) if match else None


def read_chip_info(esp) -> ChipInfo:
    info = ChipInfo(
        chip=esp.CHIP_NAME,
        description=_try(esp.get_chip_description, esp.CHIP_NAME),
        features=list(_try(esp.get_chip_features, [])),
        crystal_mhz=_try(esp.get_crystal_freq),
        flash_size=flash_size_bytes(esp),
        boot_offset=esp.BOOTLOADER_FLASH_OFFSET,
    )
    mac = _try(esp.read_mac)
    if mac:
        info.mac = ":".join(f"{b:02X}" for b in mac)
    flash_id = _try(esp.flash_id)
    if flash_id:
        vendor = flash_id & 0xFF
        info.flash_chip = f"{_FLASH_VENDORS.get(vendor, f'廠商 0x{vendor:02X}')}（ID {flash_id & 0xFFFFFF:06X}）"
    secure = _try(esp.get_secure_boot_enabled)
    info.secure_boot = None if secure is None else bool(secure)
    encrypted = _try(esp.get_flash_encryption_enabled)
    info.flash_encryption = None if encrypted is None else bool(encrypted)

    try:
        info.partitions = pt.parse_table(esp.read_flash(pt.TABLE_OFFSET, pt.TABLE_SIZE))
    except ValueError as e:
        info.partition_error = str(e)
    except FatalError as e:
        info.partition_error = f"讀取失敗：{e}"
    for part in info.partitions:
        if part.type == 0:
            app = parse_app_description(_try(lambda p=part: esp.read_flash(p.offset, 0x100), b""))
            if app:
                info.apps[part.name] = app
    return info


def write_firmware(esp, path: str, address: int, erase_all: bool) -> None:
    # esptool 只在 bootloader 的位址擋下型號不符的韌體，其他位址只會提示，所以先自己檢查
    image = inspect_image(path)
    if image.chip and image.chip != esp.CHIP_NAME:
        raise DeviceError(
            f"這個韌體是給 {image.chip} 用的，但接上的是 {esp.CHIP_NAME}。沒有寫入任何資料。"
        )
    cmds.write_flash(esp, [(address, str(path))], erase_all=erase_all)


def erase_all(esp) -> None:
    cmds.erase_flash(esp)


def backup_flash(esp, path: str) -> int:
    size = flash_size_bytes(esp)
    if not size:
        raise DeviceError("讀不到 flash 容量，無法備份。")
    data = cmds.read_flash(esp, 0, size)
    with open(path, "wb") as f:
        f.write(data)
    return size
