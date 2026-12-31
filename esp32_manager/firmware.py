"""判讀 .bin 韌體檔：給哪顆晶片、該寫到哪個位址。"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

from esptool.targets import ROM_LIST

IMAGE_MAGIC = 0xE9
APP_DESC_MAGIC = 0xABCD5432
APP_DESC_OFFSET = 0x20
APP_OFFSET = 0x10000

_BY_ID = {c.IMAGE_CHIP_ID: c for c in ROM_LIST if getattr(c, "IMAGE_CHIP_ID", None) is not None}


@dataclass(frozen=True)
class AppDescription:
    project: str
    version: str
    built: str
    idf: str


@dataclass(frozen=True)
class FirmwareImage:
    path: Path
    size: int
    chip: str | None  # 例如 "ESP32-S3"；判讀不出來是 None
    address: int | None  # 建議寫入位址
    summary: str


def parse_app_description(data: bytes) -> AppDescription | None:
    """data 從 app 映像檔的開頭算起，至少 0xB0 bytes。"""
    if len(data) < APP_DESC_OFFSET + 0x90 or data[0] != IMAGE_MAGIC:
        return None
    desc = data[APP_DESC_OFFSET:]
    if struct.unpack_from("<I", desc)[0] != APP_DESC_MAGIC:
        return None

    def text(start: int, length: int) -> str:
        return desc[start : start + length].split(b"\0")[0].decode("utf-8", "replace")

    return AppDescription(
        project=text(0x30, 32),
        version=text(0x10, 32),
        built=f"{text(0x60, 16)} {text(0x50, 16)}".strip(),
        idf=text(0x70, 32),
    )


def _chip_at(data: bytes, pos: int):
    if len(data) < pos + 24 or data[pos] != IMAGE_MAGIC:
        return None
    return _BY_ID.get(struct.unpack_from("<H", data, pos + 12)[0])


def inspect_image(path: str | Path) -> FirmwareImage:
    path = Path(path)
    size = path.stat().st_size
    with open(path, "rb") as f:
        head = f.read(0x3000)

    chip = _chip_at(head, 0)
    if chip:
        app = parse_app_description(head)
        if app:
            return FirmwareImage(
                path, size, chip.CHIP_NAME, APP_OFFSET,
                f"{chip.CHIP_NAME} 的應用程式「{app.project}」{app.version}。"
                "只含程式本體，板子上要已經有 bootloader 和分割表。",
            )
        return FirmwareImage(
            path, size, chip.CHIP_NAME, chip.BOOTLOADER_FLASH_OFFSET,
            f"{chip.CHIP_NAME} 的韌體，從 bootloader 開始。",
        )

    # 合併檔從 0x0 開始；bootloader 不在 0x0 的晶片，前面會用 0xFF 補滿
    for pos in (0x1000, 0x2000):
        chip = _chip_at(head, pos)
        if chip and chip.BOOTLOADER_FLASH_OFFSET == pos and head[:pos].strip(b"\xff") == b"":
            return FirmwareImage(path, size, chip.CHIP_NAME, 0, f"{chip.CHIP_NAME} 的完整合併檔。")

    return FirmwareImage(path, size, None, None, "看不出這是哪一種韌體。請確認檔案，並自行填寫位址。")
