import threading
import time

import pytest

from esp32_manager import board_config as bc
from esp32_manager.errors import DeviceError, NotMicroPython, ScriptError, Stopped
from esp32_manager.micropython import Board
from esp32_manager.session import ConnectionLost
from esp32_manager.simulator.chip import CHIP


def _collect(session, token, seconds=5):
    seen, end = b"", time.monotonic() + seconds
    while token not in seen and time.monotonic() < end:
        seen += session.read_available()
        time.sleep(0.01)
    assert token in seen, seen
    return seen


def test_status_interrupts_running_program(session):
    _collect(session, "次閃爍".encode())
    with session.board() as board:
        status = board.status()
    assert status["release"] == "1.26.0"
    assert status["freq"] == 160_000_000
    assert status["mem_free"] > 0 and status["fs"][0] > status["fs"][1] > 0
    assert status["temp"] == 47.8
    assert status["sta"] == {"active": False, "connected": False}


@pytest.mark.parametrize("size", [0, 1, 383, 384, 385, 3072, 3073, 10_000])
def test_file_round_trip(session, size):
    data = bytes(i * 7 % 256 for i in range(size))
    with session.board() as board:
        board.write_file("/測試.bin", data)
        assert board.read_file("/測試.bin") == data
        assert not board.exists("/測試.bin.tmp")


def test_file_management(session):
    with session.board() as board:
        board.mkdir("/lib")
        board.write_file("/lib/a.py", b"x = 1\n")
        assert ("/lib/a.py", False, 6) in [(f.path, f.is_dir, f.size) for f in board.list_files()]
        board.rename("/lib", "/lib2")
        with pytest.raises(DeviceError, match="同名"):
            board.rename("/lib2/a.py", "/boot.py")
        board.remove("/lib2")
        assert not [f for f in board.list_files() if f.path.startswith("/lib")]
        with pytest.raises(ScriptError, match="找不到"):
            board.read_file("/nope")


def test_run_streams_output_and_errors(session):
    out = bytearray()
    with session.board(soft_reset=True) as board:
        board.run("print('嗨')\n", out.extend, lambda: False, lambda: b"")
        assert out.decode() == "嗨\r\n"
        with pytest.raises(ScriptError, match="ZeroDivisionError") as e:
            board.run("def f():\n    return 1/0\nf()\n", out.extend, lambda: False, lambda: b"")
        assert "line 2, in f" in e.value.detail


@pytest.mark.parametrize("body", ["time.sleep(1)", "pass"])
def test_stop_running_program(session, body):
    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    with session.board() as board:
        with pytest.raises(Stopped):
            board.run(f"import time\nwhile True:\n    {body}\n", lambda b: None, stop.is_set, lambda: b"")
        assert board.exec("print(1+1)") == "2\n"


def test_input_while_running(session):
    out, typed = bytearray(), [b"abc\r"]
    with session.board() as board:
        board.run("print('got', input('? '))\n", out.extend, lambda: False, lambda: typed.pop() if typed else b"")
    assert b"got abc" in out


def test_restart_runs_main(session):
    with session.board() as board:
        board.write_file("/main.py", b"print('main ran')\n")
    session.restart_program()
    _collect(session, b"main ran")
    session.hard_reset()
    _collect(session, b"main ran")


def test_settings_survive_reboot(session):
    config = bc.BoardConfig(
        hostname="desk-lamp", wifi_enabled=True, wifi_ssid="Demo-Home", wifi_password="p'a\"ss\\word", cpu_mhz=240
    )
    with session.board() as board:
        board.write_file("/main.py", b"print('ready')\n")
        board.write_file("/boot.py", b"mine = 1\n")
        assert bc.load(board) is None
        assert bc.save(board, config) == []
        assert bc.load(board) == config
    session.hard_reset()
    _collect(session, b"ready")
    time.sleep(1.2)
    with session.board() as board:
        status = board.status()
        assert status["freq"] == 240_000_000
        assert status["sta"]["ssid"] == "Demo-Home" and status["sta"]["connected"]
        bc.remove(board)
        assert board.read_file("/boot.py") == b"mine = 1\n"
        assert bc.load(board) is None


def test_failed_setting_is_reported(session):
    with session.board() as board:
        errors = bc.save(board, bc.BoardConfig(cpu_mhz=123, hostname="ok"))
        assert len(errors) == 1 and errors[0].startswith("cpu")


def test_scan(session):
    with session.board() as board:
        assert board.scan_wifi()[0] == ("Demo-Home", -48, True)
        assert board.status()["sta"]["active"] is False


def test_not_micropython():
    class Noisy:
        in_waiting = 0

        def read(self, n):
            time.sleep(0.01)
            return b"I (123) app: tick\r\n"

        def write(self, data):
            return len(data)

    with pytest.raises(NotMicroPython):
        Board(Noisy()).enter()


def test_unplugged(session, monkeypatch):
    def gone():
        raise OSError("ClearCommError failed")

    monkeypatch.setattr(CHIP, "host_waiting", gone)
    with pytest.raises(ConnectionLost):
        session.read_available()
    assert not session.is_open


def test_program_that_ignores_stop():
    """一直不理會 Ctrl-C 的程式，不能讓介面永遠等下去。"""

    class Stubborn:
        in_waiting = 0
        reply = [b"OK"]

        def read(self, n):
            time.sleep(0.01)
            return self.reply.pop() if self.reply else b"still here\r\n"

        def write(self, data):
            return len(data)

    with pytest.raises(DeviceError, match="RESET"):
        Board(Stubborn()).run("", lambda b: None, lambda: True, lambda: b"")
