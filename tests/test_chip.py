"""用真正的 esptool 對模擬 bootloader 操作。"""

import struct

import pytest

from esp32_manager import chip
from esp32_manager.errors import DeviceError
from esp32_manager.simulator.chip import CHIP, FLASH_SIZE, PARTITIONS


def _wait_output(session, token, seconds=5):
    import time

    seen, end = b"", time.monotonic() + seconds
    while token not in seen and time.monotonic() < end:
        seen += session.read_available()
        time.sleep(0.01)
    return seen


def test_read_chip_info(session):
    with session.bootloader(460800) as esp:
        info = chip.read_chip_info(esp)
    assert info.chip == "ESP32"
    assert info.description == "ESP32-D0WD-V3 (revision v3.1)"
    assert info.mac == "24:0A:C4:12:34:56"
    assert info.flash_size == FLASH_SIZE
    assert info.crystal_mhz == 40
    assert info.secure_boot is False and info.flash_encryption is False
    assert info.partitions == PARTITIONS
    assert info.apps["factory"].project == "micropython"
    # 結束後要自動重置並接回監看
    assert session.is_open
    assert b"SPI_FAST_FLASH_BOOT" in _wait_output(session, b"SPI_FAST_FLASH_BOOT")


def test_write_firmware(session, tmp_path):
    data = b"\xe9\x01\x02\x20" + b"\0" * 20 + bytes(range(256)) * 300
    path = tmp_path / "fw.bin"
    path.write_bytes(data)
    with session.bootloader(460800) as esp:
        chip.write_firmware(esp, str(path), 0x1000, erase_all=True)
    assert CHIP.flash[0x1000 : 0x1000 + len(data)] == data
    assert CHIP.flash[0x200000] == 0xFF
    assert session.progress[-1][0] == session.progress[-1][1]


@pytest.mark.parametrize("address", [0x1000, 0x10000])
def test_wrong_chip_firmware_is_refused(session, tmp_path, address):
    path = tmp_path / "s3.bin"
    path.write_bytes(b"\xe9\x01\x02\x20" + b"\0" * 8 + struct.pack("<H", 9) + b"\0" * 1000)
    before = bytes(CHIP.flash)
    with pytest.raises(DeviceError, match="ESP32-S3"):
        with session.bootloader() as esp:
            chip.write_firmware(esp, str(path), address, erase_all=True)
    assert bytes(CHIP.flash) == before
    assert session.is_open


def test_firmware_too_big(session, tmp_path):
    path = tmp_path / "big.bin"
    path.write_bytes(b"\0" * 0x2000)
    with pytest.raises(DeviceError, match="放不進"):
        with session.bootloader() as esp:
            chip.write_firmware(esp, str(path), FLASH_SIZE - 0x1000, erase_all=False)


def test_backup_and_erase(session, tmp_path):
    before = bytes(CHIP.flash)
    path = tmp_path / "backup.bin"
    with session.bootloader() as esp:
        assert chip.backup_flash(esp, str(path)) == FLASH_SIZE
    assert path.read_bytes() == before
    with session.bootloader() as esp:
        chip.erase_all(esp)
    assert set(CHIP.flash) == {0xFF}
    with session.bootloader() as esp:
        info = chip.read_chip_info(esp)
    assert not info.partitions and info.partition_error
