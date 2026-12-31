import struct

import pytest

from esp32_manager import board_config as bc
from esp32_manager.firmware import inspect_image
from esp32_manager.partitions import Partition, build_table, flash_layout, human_size, parse_table
from esp32_manager.simulator.chip import FLASH_SIZE, PARTITIONS


def test_partition_table_round_trip():
    assert parse_table(build_table(PARTITIONS)) == PARTITIONS


@pytest.mark.parametrize("data", [b"\xff" * 0xC00, b"\x00" * 0xC00, b""])
def test_missing_partition_table(data):
    with pytest.raises(ValueError):
        parse_table(data)


def test_corrupt_partition_table_is_rejected():
    table = bytearray(build_table(PARTITIONS))
    table[5] ^= 0x10
    with pytest.raises(ValueError, match="MD5"):
        parse_table(bytes(table))


def test_layout_covers_flash_without_gaps():
    layout = flash_layout(PARTITIONS, FLASH_SIZE, 0x1000)
    assert layout[0].offset == 0
    for a, b in zip(layout, layout[1:]):
        assert a.offset + a.size == b.offset
    assert layout[-1].offset + layout[-1].size == FLASH_SIZE


def test_partition_kinds():
    assert Partition("a", 0, 0x11, 0, 0).subtype_name == "ota_1"
    assert Partition("a", 1, 0x82, 0, 0).kind == "fs"
    assert Partition("a", 1, 0x02, 0, 0).kind == "data"
    assert Partition("a", 0x40, 0x7, 0, 0).subtype_name == "0x07"


def test_human_size():
    assert [human_size(n) for n in (100, 1536, 4 << 20, 0x1F0000)] == ["100 B", "1.5 KB", "4 MB", "1.94 MB"]


def _image(chip_id, app=False):
    head = b"\xe9\x01\x02\x20" + b"\0" * 8 + struct.pack("<H", chip_id) + b"\0" * 10
    body = head.ljust(0x20, b"\0")
    if app:
        body += struct.pack("<II8x", 0xABCD5432, 0) + b"1.2.3".ljust(32, b"\0") + b"blink".ljust(32, b"\0")
    return body.ljust(0x400, b"\0")


@pytest.mark.parametrize(
    "data, chip, address",
    [
        (_image(0), "ESP32", 0x1000),
        (_image(9), "ESP32-S3", 0),
        (_image(5), "ESP32-C3", 0),
        (_image(0, app=True), "ESP32", 0x10000),
        (b"\xff" * 0x1000 + _image(0), "ESP32", 0),
        (b"hello", None, None),
        (b"", None, None),
    ],
)
def test_inspect_image(tmp_path, data, chip, address):
    path = tmp_path / "fw.bin"
    path.write_bytes(data)
    image = inspect_image(path)
    assert (image.chip, image.address) == (chip, address)


def test_boot_block_keeps_user_code():
    user = "import machine\nprint('hi')"
    once = bc.with_boot_block(user)
    assert bc.with_boot_block(once) == once
    assert bc.without_boot_block(once) == user + "\n"
    compile(once, "boot.py", "exec")
    compile(bc._MODULE, "esp32_setup.py", "exec")


@pytest.mark.parametrize(
    "values, field",
    [
        ({"hostname": "有中文"}, "hostname"),
        ({"hostname": "-x"}, "hostname"),
        ({"wifi_enabled": True}, "wifi_ssid"),
        ({"wifi_enabled": True, "wifi_ssid": "網" * 11}, "wifi_ssid"),
        ({"wifi_enabled": True, "wifi_ssid": "a", "wifi_password": "short"}, "wifi_password"),
        ({"ap_enabled": True, "ap_ssid": "a", "ap_password": "1234567"}, "ap_password"),
    ],
)
def test_config_problems(values, field):
    assert list(bc.BoardConfig(**values).problems()) == [field]


def test_config_ok():
    assert not bc.BoardConfig(hostname="my-esp32", wifi_enabled=True, wifi_ssid="家", ap_enabled=True, ap_ssid="x").problems()
    # 沒啟用的區塊不檢查
    assert not bc.BoardConfig(wifi_password="123").problems()
