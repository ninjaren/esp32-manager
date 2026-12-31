"""和一塊板子的連線。序列埠同一時間只能有一個使用者，

所以監看輸出、MicroPython 操作和 bootloader 操作都由這裡輪流使用它。
這個類別不處理執行緒；介面透過 worker 在背景執行緒呼叫。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import serial

from . import chip
from .errors import DeviceError
from .micropython import Board
from .ports import is_native_usb, open_serial


class ConnectionLost(DeviceError):
    pass


class Session:
    def __init__(
        self,
        on_log: Callable[[str], None] = lambda _t: None,
        on_progress: Callable[[int, int], None] = lambda _c, _t: None,
    ):
        self.on_log, self.on_progress = on_log, on_progress
        self.device = ""
        self.baud = 115200
        self._ser = None

    @property
    def is_open(self) -> bool:
        return self._ser is not None

    def open(self, device: str, baud: int) -> None:
        self.close()
        self._ser = open_serial(device, baud)
        self.device, self.baud = device, baud

    def close(self) -> None:
        ser, self._ser = self._ser, None
        if ser is not None:
            try:
                ser.close()
            except (serial.SerialException, OSError):
                pass

    @contextmanager
    def _serial(self) -> Iterator:
        if self._ser is None:
            raise DeviceError("還沒有連線。請先選擇連接埠，再按「連線」。")
        try:
            yield self._ser
        except (serial.SerialException, OSError) as e:
            self.close()
            raise ConnectionLost("和板子的連線中斷了。請檢查 USB 線，再重新連線。", str(e)) from e

    def read_available(self) -> bytes:
        with self._serial() as ser:
            waiting = ser.in_waiting
            return ser.read(min(waiting, 65536)) if waiting else b""

    def write(self, data: bytes) -> None:
        with self._serial() as ser:
            ser.write(data)

    @contextmanager
    def board(self, soft_reset: bool = False) -> Iterator[Board]:
        """中斷板子上的程式，進入 MicroPython 的操作模式。"""
        with self._serial() as ser:
            board = Board(ser)
            board.enter(soft_reset)
            try:
                yield board
            finally:
                board.leave()

    @contextmanager
    def bootloader(self, baud: int = 115200) -> Iterator:
        """暫時把序列埠交給 esptool，結束後接回來。"""
        if self._ser is None:
            raise DeviceError("還沒有連線。請先選擇連接埠，再按「連線」。")
        self.close()
        try:
            with chip.bootloader(self.device, baud, self.on_log, self.on_progress) as esp:
                yield esp
        finally:
            self._reopen()

    def _reopen(self) -> None:
        # 內建 USB 的板子重置後會從系統消失一下，所以要等它回來
        deadline = time.monotonic() + 6
        while True:
            try:
                self.open(self.device, self.baud)
                return
            except DeviceError as e:
                if time.monotonic() > deadline:
                    self.on_log(f"無法重新連線：{e.message}")
                    return
                time.sleep(0.3)

    def restart_program(self) -> None:
        """重新啟動 MicroPython，執行 boot.py 和 main.py。"""
        self.write(b"\r\x03\x03")
        time.sleep(0.1)
        self.write(b"\x02\x04")

    def hard_reset(self) -> None:
        """用 RTS 拉 EN 腳重置板子，任何韌體都適用。"""
        with self._serial() as ser:
            ser.dtr = False
            ser.rts = True
            time.sleep(0.1)
            ser.rts = False
        if is_native_usb(self.device):
            self.close()
            self._reopen()
