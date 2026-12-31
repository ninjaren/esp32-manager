"""序列埠的列舉與開啟。"""

from __future__ import annotations

from dataclasses import dataclass

import serial
from serial.tools import list_ports

from .errors import DeviceError
from .simulator import SIMULATOR_URL

ESPRESSIF_VID = 0x303A

# ESP32 開發板常見的 USB 晶片
_BRIDGES = {
    0x10C4: "CP210x",
    0x1A86: "CH340 / CH9102",
    0x0403: "FTDI",
    ESPRESSIF_VID: "ESP32 內建 USB",
}


@dataclass(frozen=True)
class PortInfo:
    device: str
    label: str
    likely: bool  # 看起來像 ESP32 開發板
    simulated: bool = False


def available_ports() -> list[PortInfo]:
    """列出序列埠，像 ESP32 的排前面，最後加上模擬裝置。"""
    found = []
    for p in list_ports.comports():
        bridge = _BRIDGES.get(p.vid) if p.vid is not None else None
        name = bridge or (p.description or "").replace(f"({p.device})", "").strip()
        found.append(PortInfo(p.device, f"{p.device}  {name}".strip(), bridge is not None))
    found.sort(key=lambda p: (not p.likely, len(p.device), p.device))
    found.append(PortInfo(SIMULATOR_URL, "模擬裝置（不需要板子）", False, simulated=True))
    return found


def is_native_usb(device: str) -> bool:
    return any(p.device == device and p.vid == ESPRESSIF_VID for p in list_ports.comports())


def open_serial(device: str, baud: int) -> serial.SerialBase:
    """開啟序列埠，而且不讓板子因此重置。"""
    try:
        ser = serial.serial_for_url(device, do_not_open=True, timeout=0.05, write_timeout=5)
        ser.baudrate = baud
        if not is_native_usb(device):
            # DTR/RTS 透過電晶體接到 IO0/EN，兩條都放開板子才會照常執行。
            # 內建 USB 的板子相反：沒有 DTR 就不會送出資料，所以保留預設值。
            ser.dtr = False
            ser.rts = False
        ser.open()
        return ser
    except (serial.SerialException, OSError, ValueError) as e:
        text = str(e)
        if "PermissionError" in text or "Access is denied" in text or "存取被拒" in text:
            message = f"{device} 正被其他程式使用。請先關閉 Arduino IDE、Thonny 或其他序列埠工具，再連線一次。"
        elif "FileNotFoundError" in text:
            message = f"找不到 {device}。請確認 USB 線已接好，然後重新整理連接埠。"
        else:
            message = f"無法開啟 {device}。"
        raise DeviceError(message, text) from e
