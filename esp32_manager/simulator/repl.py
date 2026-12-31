"""模擬 MicroPython：檔案系統、REPL 協定，以及幾個板子專用模組。

程式碼其實是由電腦上的 Python 執行，所以只適合試用本工具，
不能用來驗證程式在真正的 MicroPython 上會不會動。
"""

from __future__ import annotations

import builtins
import importlib
import io
import posixpath
import sys
import threading
import time
import traceback
from types import ModuleType, SimpleNamespace

VERSION = (1, 26, 0)
MACHINE = "Simulated ESP32 module with ESP32"
BANNER = (
    "MicroPython v1.26.0 (simulated); " + MACHINE + "\r\n"
    'Type "help()" for more information.\r\n'
)
RAW_BANNER = b"raw REPL; CTRL-B to exit\r\n>"
FS_SIZE = 2 * 1024 * 1024
BLOCK = 4096
HEAP = 164 * 1024

_REAL_MODULES = {"json", "math", "random", "re", "struct", "binascii", "collections", "hashlib", "io"}

_DEMO_MAIN = """\
# 示範程式：每秒印一次計數。這是模擬裝置，不是真的板子。
import time

n = 0
while True:
    n += 1
    print('第', n, '次閃爍')
    time.sleep(1)
"""


class SimulatorReset(BaseException):
    """板子被重置，結束目前的模擬執行緒。"""


class FileSystem:
    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.dirs: set[str] = set()
        self.format()
        self.files["/main.py"] = _DEMO_MAIN.encode()
        self.files["/data/readme.txt"] = "這個檔案放在模擬裝置的記憶體裡，關閉程式就會消失。\n".encode()
        self.dirs.add("/data")

    def format(self) -> None:
        self.dirs = {"/"}
        self.files = {"/boot.py": b"# This file is executed on every boot\n"}

    @staticmethod
    def norm(path: str) -> str:
        return posixpath.normpath("/" + path.lstrip("/"))

    def _parent(self, path: str) -> None:
        if posixpath.dirname(path) not in self.dirs:
            raise OSError(2, "ENOENT")

    def ilistdir(self, path: str = "/"):
        path = self.norm(path)
        if path not in self.dirs:
            raise OSError(2, "ENOENT")
        for d in sorted(self.dirs - {"/"}):
            if posixpath.dirname(d) == path:
                yield (posixpath.basename(d), 0x4000, 0, 0)
        for f in sorted(self.files):
            if posixpath.dirname(f) == path:
                yield (posixpath.basename(f), 0x8000, 0, len(self.files[f]))

    def listdir(self, path: str = "/"):
        return [e[0] for e in self.ilistdir(path)]

    def stat(self, path: str):
        path = self.norm(path)
        if path in self.dirs:
            return (0x4000, 0, 0, 0, 0, 0, 0, 0, 0, 0)
        if path in self.files:
            return (0x8000, 0, 0, 0, 0, 0, len(self.files[path]), 0, 0, 0)
        raise OSError(2, "ENOENT")

    def statvfs(self, _path: str):
        used = 2 + sum(1 + len(d) // BLOCK for d in self.files.values()) + len(self.dirs)
        total = FS_SIZE // BLOCK
        return (BLOCK, BLOCK, total, total - used, total - used, 0, 0, 0, 0, 255)

    def remove(self, path: str) -> None:
        path = self.norm(path)
        if path not in self.files:
            raise OSError(2, "ENOENT")
        del self.files[path]

    def rmdir(self, path: str) -> None:
        path = self.norm(path)
        if path not in self.dirs:
            raise OSError(2, "ENOENT")
        if self.listdir(path):
            raise OSError(39, "ENOTEMPTY")
        self.dirs.remove(path)

    def mkdir(self, path: str) -> None:
        path = self.norm(path)
        self._parent(path)
        if path in self.dirs or path in self.files:
            raise OSError(17, "EEXIST")
        self.dirs.add(path)

    def rename(self, old: str, new: str) -> None:
        old, new = self.norm(old), self.norm(new)
        self._parent(new)
        if old in self.files:
            self.files[new] = self.files.pop(old)
        elif old in self.dirs:
            move = lambda p: new + p[len(old):] if p == old or p.startswith(old + "/") else p  # noqa: E731
            self.files = {move(p): d for p, d in self.files.items()}
            self.dirs = {move(p) for p in self.dirs}
        else:
            raise OSError(2, "ENOENT")

    def open(self, path: str, mode: str = "r", **_kwargs):
        path = self.norm(path)
        writing = mode[0] in "wa"
        if writing:
            self._parent(path)
        elif path not in self.files:
            raise OSError(2, "ENOENT")
        raw = _File(self, path if writing else None)
        if mode[0] != "w":
            raw.write(self.files.get(path, b""))
        if mode[0] == "r":
            raw.seek(0)
        elif mode[0] == "w":
            self.files[path] = b""
        return raw if "b" in mode else io.TextIOWrapper(raw, encoding="utf-8", newline="", write_through=True)


class _File(io.BytesIO):
    def __init__(self, fs: FileSystem, path: str | None):
        super().__init__()
        self._fs, self._path = fs, path

    def close(self) -> None:
        if not self.closed and self._path:
            self._fs.files[self._path] = self.getvalue()
        super().close()


class _Implementation(tuple):
    _machine = MACHINE
    name, version = "micropython", (*VERSION, "")


class _Wlan:
    NETWORKS = [
        (b"Demo-Home", b"\x02\0\0\0\0\x01", 6, -48, 3, False),
        (b"Demo-Office", b"\x02\0\0\0\0\x02", 11, -67, 4, False),
        (b"Demo-Guest", b"\x02\0\0\0\0\x03", 1, -80, 0, False),
        (b"\xff\xfe", b"\x02\0\0\0\0\x04", 1, -88, 3, False),  # 不是 UTF-8 的名稱
    ]

    def __init__(self, mac: str, ip: str):
        self._mac, self._ip = bytes.fromhex(mac), ip
        self._active, self._ready_at = False, None
        self._config = {"ssid": "", "security": 0}

    def active(self, on=None):
        if on is None:
            return self._active
        self._active = bool(on)
        if not on:
            self._ready_at = None

    def connect(self, ssid, key=None):
        if not self._active:
            raise OSError("Wifi Not Started")
        self._config["ssid"] = ssid
        known = any(n[0].decode() == ssid for n in self.NETWORKS)
        self._ready_at = time.monotonic() + 1 if known else None

    def disconnect(self):
        self._ready_at = None

    def isconnected(self):
        return self._ready_at is not None and time.monotonic() >= self._ready_at

    def ifconfig(self):
        return (self._ip, "255.255.255.0", "192.168.4.1", "192.168.4.1")

    def status(self, what=None):
        return next((n[3] for n in self.NETWORKS if n[0].decode() == self._config["ssid"]), -90)

    def scan(self):
        if not self._active:
            raise OSError("STA must be active")
        return list(self.NETWORKS)

    def config(self, name=None, **values):
        if name == "mac":
            return self._mac
        if name:
            return self._config[name]
        self._config.update(values)


class Repl:
    def __init__(self):
        self.fs = FileSystem()
        self._interrupt = threading.Event()
        self._executing = False

    def intercept(self, data: bytes) -> bytes:
        """程式執行中收到 Ctrl-C 就中斷它；其餘位元組當成一般輸入。"""
        if self._executing and b"\x03" in data:
            self._interrupt.set()
            return data.replace(b"\x03", b"")
        return data

    # --- 直譯器狀態 ---------------------------------------------------

    def power_on(self, read, write, restart, alive) -> None:
        self._read, self._write, self._restart, self._alive = read, write, restart, alive
        self._booted = time.monotonic()
        self._sta = _Wlan("240AC4123456", "192.168.4.23")
        self._ap = _Wlan("240AC4123457", "192.168.4.1")
        self._freq = 160_000_000
        self._hostname = "mpy-esp32"
        raw = False
        while True:
            self._new_interpreter()
            self._run_boot_file("/boot.py")
            if not raw:
                self._run_boot_file("/main.py")
            while True:
                again = self._raw_loop() if raw else self._friendly_loop()
                if again == "reset":
                    self._write(b"MPY: soft reboot\r\n")
                    break
                raw = not raw

    def _new_interpreter(self) -> None:
        self._user_modules: dict = {}
        ticks = lambda: int((time.monotonic() - self._booted) * 1000)  # noqa: E731
        shim_time = SimpleNamespace(
            sleep=self._sleep,
            sleep_ms=lambda ms: self._sleep(ms / 1000),
            sleep_us=lambda us: self._sleep(us / 1e6),
            ticks_ms=ticks,
            ticks_us=lambda: ticks() * 1000,
            ticks_diff=lambda a, b: a - b,
            ticks_add=lambda a, b: a + b,
            time=lambda: int(time.time()) - 946684800,
            localtime=lambda *a: tuple(time.localtime(*a))[:8],
        )
        network = SimpleNamespace(
            STA_IF=0, AP_IF=1, AUTH_OPEN=0, AUTH_WPA2_PSK=3,
            WLAN=lambda which=0: self._ap if which else self._sta,
            hostname=self._set_hostname,
        )
        machine = SimpleNamespace(
            freq=self._set_freq,
            reset=self._restart,
            reset_cause=lambda: 1,
            unique_id=lambda: bytes.fromhex("240AC4123456"),
            Pin=_Pin,
        )
        fs = self.fs
        shim_os = SimpleNamespace(
            ilistdir=fs.ilistdir, listdir=fs.listdir, stat=fs.stat, statvfs=fs.statvfs, remove=fs.remove,
            rmdir=fs.rmdir, mkdir=fs.mkdir, rename=fs.rename,
            uname=lambda: ("esp32", "esp32", "1.26.0", "simulated", MACHINE),
        )
        used = 38 * 1024
        shim_gc = SimpleNamespace(
            collect=lambda: None,
            mem_alloc=lambda: used + sum(map(len, fs.files.values())) // 8,
            mem_free=lambda: HEAP - used - sum(map(len, fs.files.values())) // 8,
        )
        shim_sys = SimpleNamespace(
            platform="esp32",
            version="3.4.0; MicroPython v1.26.0 (simulated)",
            implementation=_Implementation(("micropython", (*VERSION, ""), MACHINE)),
            modules=self._user_modules,
            path=["", "/lib"],
            stdout=SimpleNamespace(write=lambda s: self._print(s, end="")),
            print_exception=lambda e, *_: self._write(self._format(e)),
        )
        self._shims = {
            "sys": shim_sys, "os": shim_os, "gc": shim_gc, "time": shim_time, "machine": machine,
            "network": network, "esp32": SimpleNamespace(raw_temperature=lambda: 118),
        }
        self._shims |= {f"u{n}": self._shims[n] for n in ("sys", "os", "time")}
        self._globals = self._namespace("__main__")

    def _namespace(self, name: str) -> dict:
        shims = {"print": self._print, "open": self.fs.open, "input": self._input, "__import__": self._import}
        return {"__name__": name, "__builtins__": {**vars(builtins), **shims}}

    def _set_freq(self, hz=None):
        if hz is None:
            return self._freq
        if hz not in (80_000_000, 160_000_000, 240_000_000):
            raise ValueError("frequency must be 20MHz, 40MHz, 80Mhz, 160MHz or 240MHz")
        self._freq = hz

    def _set_hostname(self, name=None):
        if name is None:
            return self._hostname
        self._hostname = name

    def _check(self) -> None:
        if not self._alive():
            raise SimulatorReset
        if self._interrupt.is_set():
            self._interrupt.clear()
            raise KeyboardInterrupt

    def _sleep(self, seconds) -> None:
        end = time.monotonic() + seconds
        while True:
            self._check()
            left = end - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(left, 0.02))

    def _print(self, *args, sep=" ", end="\n", file=None) -> None:
        self._check()
        self._write((sep.join(str(a) for a in args) + end).replace("\n", "\r\n").encode("utf-8", "replace"))

    def _input(self, prompt="") -> str:
        self._print(prompt, end="")
        line = bytearray()
        while (c := self._read()) != 0x0D:
            if c != 0x0A:
                line.append(c)
                self._write(bytes([c]))
        self._write(b"\r\n")
        return line.decode("utf-8", "replace")

    def _import(self, name, globals=None, locals=None, fromlist=(), level=0):
        if name in self._shims:
            return self._shims[name]
        if name in self._user_modules:
            return self._user_modules[name]
        for path in (f"/{name}.py", f"/lib/{name}.py"):
            if path in self.fs.files:
                module = self._user_modules[name] = ModuleType(name)
                vars(module).update(self._namespace(name))
                exec(compile(self.fs.files[path].decode("utf-8"), path, "exec"), vars(module))
                return module
        if name in _REAL_MODULES:
            return importlib.import_module(name)
        raise ImportError(f"no module named '{name}'")

    # --- 執行 ---------------------------------------------------------

    def _trace(self, frame, event, arg):
        if frame.f_code.co_filename[0] not in "</":
            return None
        if event == "line":
            self._check()
        return self._trace

    def _execute(self, source: str, filename: str, show: bool = False) -> bytes:
        """執行一段程式，回傳例外訊息（沒有例外就是空的）。"""
        self._interrupt.clear()
        self._executing = True
        sys.settrace(self._trace)
        try:
            if show:
                try:
                    code = compile(source, filename, "eval")
                except SyntaxError:
                    pass
                else:
                    value = eval(code, self._globals)
                    if value is not None:
                        self._print(repr(value))
                    return b""
            exec(compile(source, filename, "exec"), self._globals)
            return b""
        except (Exception, KeyboardInterrupt, SystemExit) as e:
            return self._format(e)
        finally:
            sys.settrace(None)
            self._executing = False

    @staticmethod
    def _format(error: BaseException) -> bytes:
        lines = ["Traceback (most recent call last):"]
        for f in traceback.extract_tb(error.__traceback__):
            if f.filename[0] in "</" and not f.filename.startswith("<frozen"):
                lines.append(f'  File "{f.filename}", line {f.lineno}, in {f.name}')
        name = "OSError" if isinstance(error, OSError) else type(error).__name__
        lines.append(f"{name}: {error}")
        return ("\r\n".join(lines) + "\r\n").encode("utf-8", "replace")

    def _run_boot_file(self, path: str) -> None:
        if path in self.fs.files:
            self._write(self._execute(self.fs.files[path].decode("utf-8", "replace"), path))

    # --- REPL ---------------------------------------------------------

    def _raw_loop(self) -> str:
        self._write(RAW_BANNER)
        source = bytearray()
        while True:
            c = self._read()
            if c == 0x01:
                source.clear()
                self._write(RAW_BANNER)
            elif c == 0x02:
                self._write(b"\r\n")
                return "switch"
            elif c == 0x03:
                source.clear()
            elif c == 0x04:
                self._write(b"OK")
                if not source.strip():
                    self._write(b"\r\n")
                    return "reset"
                error = self._execute(source.decode("utf-8"), "<stdin>")
                source.clear()
                self._write(b"\x04" + error + b"\x04>")
            else:
                source.append(c)

    def _friendly_loop(self) -> str:
        self._write(BANNER.encode() + b">>> ")
        block: list[str] = []
        line = bytearray()
        while True:
            c = self._read()
            if c == 0x01:
                return "switch"
            if c == 0x02:
                self._write(b"\r\n" + BANNER.encode() + b">>> ")
                line.clear()
            elif c == 0x03:
                line.clear()
                block.clear()
                self._write(b"\r\n>>> ")
            elif c == 0x04 and not line:
                self._write(b"\r\n")
                return "reset"
            elif c in (0x08, 0x7F):
                if line:
                    line.pop()
                    self._write(b"\x08 \x08")
            elif c == 0x0D:
                self._write(b"\r\n")
                text = line.decode("utf-8", "replace")
                line.clear()
                if text.rstrip().endswith(":") or (block and text.strip()):
                    block.append(text)
                    self._write(b"... ")
                    continue
                source = "\n".join([*block, text])
                block.clear()
                if source.strip():
                    self._write(self._execute(source, "<stdin>", show=True))
                self._write(b">>> ")
            elif c >= 0x20:
                line.append(c)
                self._write(bytes([c]))


class _Pin:
    IN, OUT, PULL_UP, PULL_DOWN = 1, 3, 2, 1

    def __init__(self, pin, mode=1, pull=None, value=0):
        self._value = value

    def value(self, v=None):
        if v is None:
            return self._value
        self._value = v

    __call__ = value

    def on(self):
        self._value = 1

    def off(self):
        self._value = 0
