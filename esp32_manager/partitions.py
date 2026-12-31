"""ESP-IDF 分割表的解析，以及換算成 flash 配置圖。"""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass

TABLE_OFFSET = 0x8000
TABLE_SIZE = 0xC00
SECTOR = 0x1000

_ENTRY = struct.Struct("<2sBBLL16sL")
_MAGIC = b"\xaa\x50"
_MD5_MAGIC = b"\xeb\xeb"

_DATA_SUBTYPES = {
    0x00: "ota",
    0x01: "phy",
    0x02: "nvs",
    0x03: "coredump",
    0x04: "nvs_keys",
    0x05: "efuse",
    0x06: "undefined",
    0x80: "esphttpd",
    0x81: "fat",
    0x82: "spiffs",
    0x83: "littlefs",
}
_FILESYSTEMS = {"fat", "spiffs", "littlefs"}


@dataclass(frozen=True)
class Partition:
    name: str
    type: int
    subtype: int
    offset: int
    size: int
    flags: int = 0

    @property
    def subtype_name(self) -> str:
        if self.type == 0:
            if self.subtype == 0x00:
                return "factory"
            if 0x10 <= self.subtype <= 0x1F:
                return f"ota_{self.subtype - 0x10}"
            if self.subtype == 0x20:
                return "test"
        elif self.type == 1 and self.subtype in _DATA_SUBTYPES:
            return _DATA_SUBTYPES[self.subtype]
        return f"0x{self.subtype:02x}"

    @property
    def kind(self) -> str:
        """配置圖用的分類：app / fs / data。"""
        if self.type == 0:
            return "app"
        return "fs" if self.subtype_name in _FILESYSTEMS else "data"


@dataclass(frozen=True)
class Segment:
    """flash 上連續的一段；kind 多了 boot（開機程式）與 free（未使用）。"""

    name: str
    kind: str
    detail: str
    offset: int
    size: int


def parse_table(data: bytes) -> list[Partition]:
    """解析分割表。不是有效的表就丟 ValueError。"""
    parts: list[Partition] = []
    for pos in range(0, len(data) - _ENTRY.size + 1, _ENTRY.size):
        raw = data[pos : pos + _ENTRY.size]
        if raw == b"\xff" * _ENTRY.size:
            break
        if raw[:2] == _MD5_MAGIC:
            if hashlib.md5(data[:pos]).digest() != raw[16:32]:
                raise ValueError("分割表的 MD5 不符")
            continue
        magic, ptype, subtype, offset, size, name, flags = _ENTRY.unpack(raw)
        if magic != _MAGIC:
            raise ValueError("這個位置沒有分割表")
        parts.append(
            Partition(name.rstrip(b"\0").decode("utf-8", "replace"), ptype, subtype, offset, size, flags)
        )
    if not parts:
        raise ValueError("分割表是空的")
    return parts


def build_table(parts: list[Partition]) -> bytes:
    """parse_table 的反向，模擬裝置與測試使用。"""
    body = b"".join(
        _ENTRY.pack(_MAGIC, p.type, p.subtype, p.offset, p.size, p.name.encode(), p.flags) for p in parts
    )
    body += _MD5_MAGIC + b"\xff" * 14 + hashlib.md5(body).digest()
    return body.ljust(TABLE_SIZE, b"\xff")


def flash_layout(parts: list[Partition], flash_size: int, boot_offset: int) -> list[Segment]:
    """把分割表補上開機程式、分割表本身與空隙，得到完整的 flash 配置。"""
    known = [
        Segment("bootloader", "boot", "開機程式", boot_offset, TABLE_OFFSET - boot_offset),
        Segment("分割表", "boot", "partition table", TABLE_OFFSET, SECTOR),
    ]
    known += [Segment(p.name, p.kind, p.subtype_name, p.offset, p.size) for p in parts]
    known.sort(key=lambda s: s.offset)

    layout: list[Segment] = []
    cursor = 0
    for seg in known:
        if seg.offset > cursor:
            layout.append(Segment("未使用", "free", "", cursor, seg.offset - cursor))
        layout.append(seg)
        cursor = max(cursor, seg.offset + seg.size)
    if cursor < flash_size:
        layout.append(Segment("未使用", "free", "", cursor, flash_size - cursor))
    return layout


def human_size(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / 1024 / 1024:.2f}".rstrip("0").rstrip(".") + " MB"
    if n >= 1024:
        return f"{n / 1024:.1f}".rstrip("0").rstrip(".") + " KB"
    return f"{n} B"
