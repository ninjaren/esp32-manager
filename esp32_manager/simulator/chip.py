"""模擬晶片本體：重置電路、收發緩衝區，以及 bootloader 協定。

bootloader 部分照 ESP32 ROM 與 esptool stub 的 SLIP 協定回應，
flash 內容放在記憶體裡，所以讀取、寫入、清除都會真的改變它。
"""

from __future__ import annotations

import hashlib
import struct
import threading
import zlib

from ..partitions import Partition, build_table
from .repl import Repl, SimulatorReset

FLASH_SIZE = 4 * 1024 * 1024
MAC = bytes.fromhex("240AC4123456")

_EFUSE = 0x3FF5A000
_SPI = 0x3FF42000
_ROM_OK, _STUB_OK = b"\0\0\0\0", b"\0\0"

PARTITIONS = [
    Partition("nvs", 1, 0x02, 0x9000, 0x6000),
    Partition("phy_init", 1, 0x01, 0xF000, 0x1000),
    Partition("factory", 0, 0x00, 0x10000, 0x1F0000),
    Partition("vfs", 1, 0x81, 0x200000, 0x200000),
]


def _initial_flash() -> bytearray:
    flash = bytearray(b"\xff" * FLASH_SIZE)
    header = struct.pack("<BBBBI", 0xE9, 1, 2, 0x20, 0x40080000) + b"\xee\0\0\0" + struct.pack("<H", 0) + b"\0" * 10
    flash[0x1000 : 0x1000 + len(header)] = header
    table = build_table(PARTITIONS)
    flash[0x8000 : 0x8000 + len(table)] = table
    desc = struct.pack("<II8x", 0xABCD5432, 0)
    for text, size in (("simulated", 32), ("micropython", 32), ("12:00:00", 16), ("Jan 01 2026", 16), ("simulated", 32)):
        desc += text.encode().ljust(size, b"\0")
    app = header.ljust(0x20, b"\0") + desc
    flash[0x10000 : 0x10000 + len(app)] = app
    return flash


def _registers() -> dict[int, int]:
    return {
        0x40001000: 0x00F01D83,  # 晶片辨識值：ESP32
        _EFUSE + 0x04: int.from_bytes(MAC[2:], "big"),
        _EFUSE + 0x08: 0x00A50000 | int.from_bytes(MAC[:2], "big"),
        _EFUSE + 0x0C: (1 << 9) | (1 << 13) | (1 << 15),  # D0WD、240 MHz
        _EFUSE + 0x10: 200,  # 振盪器校正值，和下一行合起來代表 40 MHz 石英
        0x3FF5F06C: 512 << 7,
        _EFUSE + 0x14: (1 << 20) | (1 << 24),
        0x3FF6607C: 1 << 31,
    }


class SimulatedChip:
    def __init__(self):
        self.flash = _initial_flash()
        self.repl = Repl()
        self._cond = threading.Condition()
        self._rx, self._tx = bytearray(), bytearray()
        self._generation = 0
        self._in_reset = False
        self._started = False

    # --- 電腦這一端 -----------------------------------------------------

    def attach(self) -> None:
        with self._cond:
            if not self._started:
                self._boot(download=False)

    def set_lines(self, dtr: bool, rts: bool) -> None:
        """開發板的自動重置電路：RTS 拉住 EN，放開時 DTR 決定是否進燒錄模式。"""
        with self._cond:
            if rts and not dtr:
                self._in_reset = True
                self._generation += 1
                self._cond.notify_all()
            elif self._in_reset and not rts:
                self._in_reset = False
                self._boot(download=dtr)

    def host_waiting(self) -> int:
        with self._cond:
            return len(self._tx)

    def host_read(self, size: int, timeout: float | None) -> bytes:
        with self._cond:
            self._cond.wait_for(lambda: len(self._tx) >= size, timeout)
            data = bytes(self._tx[:size])
            del self._tx[:size]
            return data

    def host_write(self, data: bytes) -> None:
        with self._cond:
            if not self._in_reset:
                self._rx += self.repl.intercept(data)
                self._cond.notify_all()

    def host_flush(self) -> None:
        with self._cond:
            self._tx.clear()

    # --- 晶片這一端 -----------------------------------------------------

    def _boot(self, download: bool) -> None:
        self._started = True
        self._generation += 1
        self._rx.clear()
        self._cond.notify_all()
        threading.Thread(target=self._cpu, args=(self._generation, download), daemon=True).start()

    def alive(self, generation: int) -> bool:
        return generation == self._generation

    def _cpu(self, generation: int, download: bool) -> None:
        def write(data: bytes) -> None:
            with self._cond:
                if not self.alive(generation):
                    raise SimulatorReset
                self._tx += data
                self._cond.notify_all()

        def read() -> int:
            with self._cond:
                self._cond.wait_for(lambda: self._rx or not self.alive(generation))
                if not self.alive(generation):
                    raise SimulatorReset
                return self._rx.pop(0)

        def restart() -> None:
            with self._cond:
                if self.alive(generation):
                    self._boot(download=False)
            raise SimulatorReset

        try:
            write(b"ets Jul 29 2019 12:21:46\r\n\r\n")
            if download:
                write(b"rst:0x1 (POWERON_RESET),boot:0x3 (DOWNLOAD_BOOT(UART0/UART1/SDIO_REI_REO_V2))\r\n")
                write(b"waiting for download\r\n")
                _Bootloader(self.flash, read, write, self.repl.fs.format).serve()
            else:
                write(b"rst:0x1 (POWERON_RESET),boot:0x13 (SPI_FAST_FLASH_BOOT)\r\n")
                if self.flash[0x1000] != 0xE9:
                    while True:
                        write(b"invalid header: 0xffffffff\r\n")
                        read()
                self.repl.power_on(read, write, restart, lambda: self.alive(generation))
        except SimulatorReset:
            pass


class _Bootloader:
    def __init__(self, flash: bytearray, read, write, format_fs):
        self.flash, self._read, self._write, self._format_fs = flash, read, write, format_fs
        self.regs = _registers()
        self.stub = False
        self._address = 0
        self._inflate = None

    def _frame(self) -> bytes:
        while self._read() != 0xC0:
            pass
        out = bytearray()
        while True:
            b = self._read()
            if b == 0xC0:
                if out:
                    return bytes(out)
            elif b == 0xDB:
                out.append(0xC0 if self._read() == 0xDC else 0xDB)
            else:
                out.append(b)

    def _send(self, payload: bytes) -> None:
        self._write(b"\xc0" + payload.replace(b"\xdb", b"\xdb\xdd").replace(b"\xc0", b"\xdb\xdc") + b"\xc0")

    def _reply(self, op: int, value: int = 0, data: bytes = b"", error: int = 0) -> None:
        status = _STUB_OK if self.stub else _ROM_OK
        if error:
            status = bytes([1, error]) + status[2:]
        body = data + status
        self._send(struct.pack("<BBHI", 1, op, len(body), value) + body)

    def serve(self) -> None:
        while True:
            packet = self._frame()
            if len(packet) >= 8 and packet[0] == 0:
                self._handle(packet[1], packet[8:])

    def _handle(self, op: int, d: bytes) -> None:
        u32 = lambda n: struct.unpack_from(f"<{n}I", d)  # noqa: E731
        if op == 0x08:  # SYNC
            for _ in range(8):
                self._reply(op, 0 if self.stub else 0x20120707)
        elif op == 0x0A:  # READ_REG
            self._reply(op, self.regs.get(u32(1)[0], 0))
        elif op == 0x09:  # WRITE_REG
            for i in range(0, len(d), 16):
                address, value, mask, _ = struct.unpack_from("<4I", d, i)
                self._write_register(address, value, mask)
            self._reply(op)
        elif op in (0x05, 0x07, 0x0B, 0x0D, 0x0F):  # RAM 下載、SPI 設定、換鮑率：收下即可
            self._reply(op)
        elif op == 0x06:  # MEM_END：stub 開始執行
            self._reply(op)
            self.stub = True
            self._send(b"OHAI")
        elif op in (0x02, 0x10):  # FLASH_BEGIN / FLASH_DEFL_BEGIN
            size, _, _, self._address = u32(4)
            self._inflate = zlib.decompressobj() if op == 0x10 else None
            self._erase(self._address, size)
            self._reply(op)
        elif op in (0x03, 0x11):  # FLASH_DATA / FLASH_DEFL_DATA
            block = d[16 : 16 + u32(1)[0]]
            if op == 0x11:
                block = self._inflate.decompress(block)
            # NOR flash 只能把 1 寫成 0，沒先清除就寫會壞掉
            old = self.flash[self._address : self._address + len(block)]
            self.flash[self._address : self._address + len(block)] = bytes(a & b for a, b in zip(old, block))
            self._address += len(block)
            self._reply(op)
        elif op in (0x04, 0x12):  # FLASH_END / FLASH_DEFL_END
            self._reply(op)
        elif op == 0x13:  # MD5
            address, size = u32(2)
            digest = hashlib.md5(self.flash[address : address + size])
            self._reply(op, data=digest.digest() if self.stub else digest.hexdigest().encode())
        elif op == 0xD0 and self.stub:
            self._erase(0, len(self.flash))
            self._reply(op)
        elif op == 0xD1 and self.stub:
            self._erase(*u32(2))
            self._reply(op)
        elif op == 0xD2 and self.stub:
            self._read_flash(op, *u32(4))
        else:
            self._reply(op, error=0x05)

    def _write_register(self, address: int, value: int, mask: int) -> None:
        self.regs[address] = (self.regs.get(address, 0) & ~mask) | (value & mask)
        if address == _SPI and value & (1 << 18):  # 送出一個 SPI flash 指令
            command = self.regs.get(_SPI + 0x24, 0) & 0xFF
            offset = self.regs.get(_SPI + 0x04, 0) >> 8
            result = {0x9F: 0x1640EF, 0x5A: 0x50444653 if offset == 0 else 0xEF}.get(command, 0)
            self.regs[_SPI + 0x80] = result
            self.regs[_SPI] = 0

    def _erase(self, address: int, size: int) -> None:
        start = address & ~0xFFF
        end = min((address + size + 0xFFF) & ~0xFFF, len(self.flash))
        self.flash[start:end] = b"\xff" * (end - start)
        if start <= PARTITIONS[-1].offset < end:
            self._format_fs()

    def _read_flash(self, op: int, address: int, length: int, block: int, _window: int) -> None:
        self._reply(op)
        data = bytes(self.flash[address : address + length])
        for i in range(0, length, block):
            self._send(data[i : i + block])
            self._frame()  # 電腦回報已收到多少
        self._send(hashlib.md5(data).digest())


CHIP = SimulatedChip()
