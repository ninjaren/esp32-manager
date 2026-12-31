"""背景執行緒：獨占 Session，讓介面不會因為等待板子而卡住。"""

from __future__ import annotations

import queue
import threading
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QThread, Signal, Slot

from ..errors import DeviceError, Stopped
from ..session import ConnectionLost, Session


@dataclass
class Job:
    label: str
    work: Callable[[Session], Any]
    on_done: Callable[[Any], None] | None
    on_error: Callable[[DeviceError], None] | None
    stoppable: bool  # 可以隨時停止；其他工作要等它完成才能關閉視窗


class DeviceWorker(QThread):
    output = Signal(bytes)  # 板子送出的資料
    log = Signal(str)  # esptool 的訊息
    progress = Signal(int, int)
    busy = Signal(str)  # 目前工作的名稱，空字串代表閒置
    connection = Signal(bool, str)  # 是否連線、斷線原因
    failed = Signal(object)  # 沒有自訂 on_error 的 DeviceError
    _finished = Signal(object, object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._session = Session(self.log.emit, self.progress.emit)
        self._jobs: queue.Queue[Job] = queue.Queue()
        self._typed: queue.Queue[bytes] = queue.Queue()
        self._stop = threading.Event()
        self._quit = threading.Event()
        self._was_open = False
        self.current: Job | None = None
        self._finished.connect(self._deliver)

    # --- 介面執行緒呼叫 -------------------------------------------------

    def submit(self, label, work, on_done=None, on_error=None, stoppable=False) -> None:
        self._jobs.put(Job(label, work, on_done, on_error, stoppable))

    def send(self, data: bytes) -> None:
        self._typed.put(data)

    def stop_program(self) -> None:
        self._stop.set()

    def shutdown(self) -> None:
        self._stop.set()
        self._quit.set()
        if not self.wait(10_000):
            self._session.close()  # 讓卡在讀取的執行緒結束
            self.wait(5000)

    def run_program(self, source: str, on_done, on_error) -> None:
        def work(session: Session):
            self._stop.clear()
            with session.board(soft_reset=True) as board:
                board.run(source, self.output.emit, self._stop.is_set, self._take_typed)

        self.submit("執行程式", work, on_done, on_error, stoppable=True)

    @Slot(object, object, object)
    def _deliver(self, job: Job, result, error) -> None:
        if error is None:
            if job.on_done:
                job.on_done(result)
        elif job.on_error:
            job.on_error(error)
        elif not isinstance(error, (ConnectionLost, Stopped)):  # 斷線由 connection 訊號通知
            self.failed.emit(error)

    # --- 背景執行緒 -----------------------------------------------------

    def _take_typed(self) -> bytes:
        data = b""
        while not self._typed.empty():
            data += self._typed.get_nowait()
        return data

    def run(self) -> None:
        while not self._quit.is_set():
            try:
                job = self._jobs.get(timeout=0.03)
            except queue.Empty:
                self._monitor()
                continue
            self._execute(job)
        self._session.close()

    def _monitor(self) -> None:
        if not self._session.is_open:
            self._take_typed()
            return
        try:
            typed = self._take_typed()
            if typed:
                self._session.write(typed)
            data = self._session.read_available()
            if data:
                self.output.emit(data)
        except ConnectionLost as e:
            self._report_connection(e.message)

    def _execute(self, job: Job) -> None:
        self.current = job
        self.busy.emit(job.label)
        result, error = None, None
        try:
            result = job.work(self._session)
        except DeviceError as e:
            error = e
        except Exception as e:  # 程式錯誤也要讓使用者看到，不能讓背景執行緒無聲結束
            error = DeviceError(f"「{job.label}」發生未預期的錯誤：{e}", traceback.format_exc())
        self.current = None
        self.busy.emit("")
        self._report_connection(error.message if isinstance(error, ConnectionLost) else "")
        self._finished.emit(job, result, error)

    def _report_connection(self, reason: str) -> None:
        if self._session.is_open != self._was_open:
            self._was_open = self._session.is_open
            self.connection.emit(self._was_open, reason)
