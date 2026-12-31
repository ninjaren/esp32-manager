"""用 raw REPL 操作跑 MicroPython 的板子：查狀態、讀寫檔案、執行程式。"""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Callable
from dataclasses import dataclass

from .errors import DeviceError, NotMicroPython, ScriptError, Stopped

RAW_BANNER = b"raw REPL; CTRL-B to exit\r\n>"
_MARK = "@@ESP32MGR@@"
_CHUNK = 384  # 3 的倍數，base64 才不會在中間補 "="


@dataclass(frozen=True)
class RemoteFile:
    path: str
    is_dir: bool
    size: int


_STATUS = """
import sys, os, gc, json, time
r = {}
def _t(k, f):
    try:
        r[k] = f()
    except Exception:
        pass
gc.collect()
r['mem_free'] = gc.mem_free()
r['mem_used'] = gc.mem_alloc()
_t('version', lambda: sys.version)
_t('release', lambda: '.'.join(str(x) for x in sys.implementation[1][:3]))
_t('board', lambda: sys.implementation._machine)
_t('uptime_ms', time.ticks_ms)
def _fs():
    s = os.statvfs('/')
    return [s[0] * s[2], s[0] * s[3]]
_t('fs', _fs)
import machine
_t('freq', machine.freq)
_t('reset_cause', machine.reset_cause)
def _temp():
    import esp32
    if hasattr(esp32, 'mcu_temperature'):
        return esp32.mcu_temperature()
    return round((esp32.raw_temperature() - 32) / 1.8, 1)
_t('temp', _temp)
def _mac(w):
    return ':'.join('%02X' % b for b in w.config('mac'))
def _sta():
    import network
    w = network.WLAN(network.STA_IF)
    d = {'active': w.active(), 'connected': w.isconnected()}
    if d['active']:
        d['mac'] = _mac(w)
    if d['connected']:
        d['ip'] = w.ifconfig()[0]
        try:
            d['ssid'] = w.config('ssid')
        except Exception:
            d['ssid'] = w.config('essid')
        d['rssi'] = w.status('rssi')
    return d
_t('sta', _sta)
def _ap():
    import network
    w = network.WLAN(network.AP_IF)
    d = {'active': w.active()}
    if d['active']:
        d['ip'] = w.ifconfig()[0]
        try:
            d['ssid'] = w.config('ssid')
        except Exception:
            d['ssid'] = w.config('essid')
    return d
_t('ap', _ap)
"""

_LIST = """
import os, json
def _w(d):
    for e in os.ilistdir(d or '/'):
        p = d + '/' + e[0]
        k = e[1] == 0x4000
        print(MARK + json.dumps([p, k, e[3] if len(e) > 3 else 0]))
        if k:
            _w(p)
_w('')
"""

_REMOVE = """
import os
def _rm(p):
    if os.stat(p)[0] & 0x4000:
        for e in os.ilistdir(p):
            _rm(p + '/' + e[0])
        os.rmdir(p)
    else:
        os.remove(p)
_rm(PATH)
"""

_SCAN = """
import network, json
def _name(b):
    try:
        return b.decode()
    except Exception:
        return ''
w = network.WLAN(network.STA_IF)
was = w.active()
w.active(True)
try:
    for n in w.scan():
        print(MARK + json.dumps([_name(n[0]), n[3], n[4]]))
finally:
    if not was:
        w.active(False)
"""


class Board:
    """一條已開啟的序列連線。呼叫任何操作前要先 enter()。"""

    def __init__(self, ser):
        self.ser = ser
        self._buf = bytearray()

    # --- 協定 ---------------------------------------------------------

    def _fill(self) -> bool:
        data = self.ser.read(max(1, self.ser.in_waiting))
        self._buf += data
        return bool(data)

    def _drain(self, quiet: float = 0.1) -> None:
        deadline = time.monotonic() + quiet
        while time.monotonic() < deadline:
            if self._fill():
                self._buf.clear()

    def _read_until(self, token: bytes, timeout: float) -> bytes:
        """讀到 token 為止並回傳（含 token）。timeout 是沒有新資料的最長等待時間。"""
        deadline = time.monotonic() + timeout
        while True:
            pos = self._buf.find(token)
            if pos >= 0:
                end = pos + len(token)
                out = bytes(self._buf[:end])
                del self._buf[:end]
                return out
            if self._fill():
                deadline = time.monotonic() + timeout
            elif time.monotonic() > deadline:
                raise TimeoutError(bytes(self._buf[-200:]).decode("utf-8", "replace"))

    def enter(self, soft_reset: bool = False) -> None:
        """中斷正在執行的程式，進入 raw REPL。"""
        for _ in range(3):
            self.ser.write(b"\r\x03\x03")
            self._drain()
            self.ser.write(b"\r\x01")
            # 不是 MicroPython 的韌體可能一直輸出，所以要限制總時間，不能只看有沒有新資料
            end = time.monotonic() + 1.5
            while time.monotonic() < end:
                self._fill()
                if RAW_BANNER in self._buf:
                    self._buf.clear()
                    if soft_reset:
                        self._soft_reset()
                    return
        raise NotMicroPython(
            "板子沒有回應 MicroPython。這項功能需要板子上有 MicroPython 韌體，"
            "可以到「韌體」頁燒錄。如果已經燒錄過，請按板子的 EN（RESET）鍵再試一次。"
        )

    def _soft_reset(self) -> None:
        self.ser.write(b"\x04")
        try:
            self._read_until(b"soft reboot\r\n", 5)
            self._read_until(RAW_BANNER, 10)
        except TimeoutError as e:
            raise DeviceError("重新啟動 MicroPython 時沒有回應。boot.py 可能卡住了。", str(e)) from e

    def leave(self) -> None:
        """回到一般 REPL，並丟掉歡迎訊息。"""
        self.ser.write(b"\r\x02")
        self._drain()

    def _send(self, code: str) -> None:
        data = code.encode("utf-8")
        # UART 接收緩衝區很小，一次送太多會掉字
        for i in range(0, len(data), 256):
            self.ser.write(data[i : i + 256])
            time.sleep(0.01)
        self.ser.write(b"\x04")
        try:
            reply = self._read_until(b"OK", 5)
        except TimeoutError as e:
            raise DeviceError("板子沒有接受指令。請重新連線後再試。", str(e)) from e
        if reply != b"OK":
            raise DeviceError("板子的回應不正確。請重新連線後再試。", reply.decode("utf-8", "replace"))

    def exec(self, code: str, timeout: float = 10) -> str:
        """執行程式並回傳輸出；板子上有例外就丟 ScriptError。"""
        self._send(code)
        try:
            out = self._read_until(b"\x04", timeout)[:-1]
            err = self._read_until(b"\x04", timeout)[:-1]
            self._read_until(b">", timeout)
        except TimeoutError as e:
            raise DeviceError("板子太久沒有回應，操作已取消。", str(e)) from e
        if err:
            raise self._script_error(err)
        return out.decode("utf-8", "replace").replace("\r\n", "\n")

    @staticmethod
    def _script_error(err: bytes) -> ScriptError:
        text = err.decode("utf-8", "replace").replace("\r\n", "\n").strip()
        last = text.splitlines()[-1]
        if "ENOSPC" in last or "Errno 28" in last:
            return ScriptError("板子的儲存空間不足。請先刪除一些檔案。", text)
        if "ENOENT" in last or "Errno 2]" in last:
            return ScriptError("板子上找不到這個檔案或資料夾。請重新整理檔案清單。", text)
        if "EEXIST" in last or "Errno 17" in last:
            return ScriptError("板子上已經有同名的檔案或資料夾。", text)
        if "MemoryError" in last:
            return ScriptError("板子的記憶體不足。請重新啟動板子後再試。", text)
        return ScriptError(f"板子回報錯誤：{last}", text)

    def run(
        self,
        code: str,
        on_output: Callable[[bytes], None],
        should_stop: Callable[[], bool],
        pending_input: Callable[[], bytes],
    ) -> None:
        """執行程式並即時回傳輸出，直到程式結束或使用者停止。"""
        self._send(code)
        stop_sent, attempts = 0.0, 0
        while b"\x04" not in self._buf:
            if self._buf:
                on_output(bytes(self._buf))
                self._buf.clear()
            typed = pending_input()
            if typed:
                self.ser.write(typed)
            if should_stop() and time.monotonic() - stop_sent > 1:
                if attempts == 5:
                    raise DeviceError("程式不理會停止的要求。請按板子上的 EN（RESET）鍵。")
                self.ser.write(b"\x03")
                stop_sent, attempts = time.monotonic(), attempts + 1
            self._fill()
        out = self._read_until(b"\x04", 1)[:-1]
        if out:
            on_output(out)
        err = self._read_until(b"\x04", 10)[:-1]
        self._read_until(b">", 5)
        if err:
            if attempts and b"KeyboardInterrupt" in err:
                raise Stopped("程式已停止。")
            raise self._script_error(err)

    def _marked(self, code: str, timeout: float = 10) -> list:
        """執行程式，取回帶標記的 JSON 行。其他輸出（例如背景計時器）會略過。"""
        out = self.exec(f"MARK = {_MARK!r}\n{code}", timeout)
        return [json.loads(line.split(_MARK, 1)[1]) for line in out.splitlines() if _MARK in line]

    # --- 操作 ---------------------------------------------------------

    def status(self) -> dict:
        rows = self._marked(_STATUS + "\nprint(MARK + json.dumps(r))\n", timeout=15)
        if not rows:
            raise DeviceError("板子沒有回傳狀態。請再試一次。")
        return rows[0]

    def list_files(self) -> list[RemoteFile]:
        return [RemoteFile(p, bool(d), s) for p, d, s in self._marked(_LIST, timeout=20)]

    def exists(self, path: str) -> bool:
        out = self.exec(f"import os\ntry:\n    os.stat({path!r})\n    print('yes')\nexcept OSError:\n    print('no')\n")
        return out.strip() == "yes"

    def read_file(self, path: str, on_progress: Callable[[int, int], None] | None = None) -> bytes:
        size = int(self.exec(f"import os\nprint(os.stat({path!r})[6])\nf = open({path!r}, 'rb')\n").strip())
        data = bytearray()
        step = _CHUNK * 8
        while True:
            out = self.exec(
                "import binascii\n"
                "for _ in range(8):\n"
                f"    b = f.read({_CHUNK})\n"
                "    if not b:\n"
                "        break\n"
                "    print(binascii.b2a_base64(b).decode(), end='')\n"
            )
            block = b"".join(base64.b64decode(line) for line in out.splitlines() if line.strip())
            data += block
            if on_progress and size:
                on_progress(min(len(data), size), size)
            if len(block) < step:
                break
        self.exec("f.close()")
        if len(data) != size:
            raise DeviceError("讀到的檔案大小不對，請再試一次。", f"預期 {size} bytes，收到 {len(data)} bytes")
        return bytes(data)

    def write_file(
        self, path: str, data: bytes, on_progress: Callable[[int, int], None] | None = None
    ) -> None:
        """先寫到暫存檔再換名，中途斷線不會毀掉原本的檔案。"""
        tmp = path + ".tmp"
        try:
            self.exec(f"import os, binascii\nf = open({tmp!r}, 'wb')\n")
            for i in range(0, len(data), _CHUNK):
                block = base64.b64encode(data[i : i + _CHUNK])
                self.exec(f"_ = f.write(binascii.a2b_base64({block!r}))")
                if on_progress:
                    on_progress(min(i + _CHUNK, len(data)), len(data))
            size = int(self.exec(f"f.close()\nprint(os.stat({tmp!r})[6])").strip())
            if size != len(data):
                raise DeviceError("寫入的檔案大小不對，原本的檔案沒有變更。", f"預期 {len(data)}，實際 {size}")
            self.exec(
                f"try:\n    os.remove({path!r})\nexcept OSError:\n    pass\nos.rename({tmp!r}, {path!r})\n"
            )
        except ScriptError:
            self.exec(f"try:\n    f.close()\n    os.remove({tmp!r})\nexcept Exception:\n    pass\n")
            raise

    def remove(self, path: str) -> None:
        self.exec(f"PATH = {path!r}\n{_REMOVE}")

    def mkdir(self, path: str) -> None:
        self.exec(f"import os\nos.mkdir({path!r})")

    def rename(self, old: str, new: str) -> None:
        if self.exists(new):
            raise DeviceError("板子上已經有同名的檔案或資料夾。")
        self.exec(f"import os\nos.rename({old!r}, {new!r})")

    def scan_wifi(self) -> list[tuple[str, int, bool]]:
        """回傳 (名稱, 訊號 dBm, 是否加密)，同名只留訊號最強的。"""
        best: dict[str, tuple[str, int, bool]] = {}
        for ssid, rssi, security in self._marked(_SCAN, timeout=20):
            if ssid and (ssid not in best or rssi > best[ssid][1]):
                best[ssid] = (ssid, rssi, security != 0)
        return sorted(best.values(), key=lambda n: -n[1])
