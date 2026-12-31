"""給使用者看的錯誤。message 是說明與解法，detail 是原始訊息。"""

from __future__ import annotations


class DeviceError(Exception):
    def __init__(self, message: str, detail: str = ""):
        super().__init__(message)
        self.message = message
        self.detail = detail


class NotMicroPython(DeviceError):
    """板子沒有回應 MicroPython 的 raw REPL。"""


class ScriptError(DeviceError):
    """板子上執行的 Python 程式丟出例外。detail 是 traceback。"""


class Stopped(DeviceError):
    """使用者按了停止。"""
