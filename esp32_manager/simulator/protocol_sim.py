"""sim:// 的 pyserial 介面，另一端接 SimulatedChip。"""

from __future__ import annotations

from serial.serialutil import PortNotOpenError, SerialBase

from .chip import CHIP


class Serial(SerialBase):
    def __init__(self, *args, **kwargs):
        self._dtr = self._rts = False
        super().__init__(*args, **kwargs)

    def open(self) -> None:
        self.name = self.portstr
        self.is_open = True
        CHIP.attach()
        self._lines()

    def close(self) -> None:
        self.is_open = False

    def _reconfigure_port(self) -> None:
        pass

    def _check(self) -> None:
        if not self.is_open:
            raise PortNotOpenError()

    @property
    def in_waiting(self) -> int:
        self._check()
        return CHIP.host_waiting()

    def read(self, size: int = 1) -> bytes:
        self._check()
        return CHIP.host_read(size, self._timeout)

    def write(self, data) -> int:
        self._check()
        CHIP.host_write(bytes(data))
        return len(data)

    def flush(self) -> None:
        pass

    def reset_input_buffer(self) -> None:
        self._check()
        CHIP.host_flush()

    def reset_output_buffer(self) -> None:
        self._check()

    def _lines(self) -> None:
        if self.is_open:
            CHIP.set_lines(dtr=bool(self._dtr_state), rts=bool(self._rts_state))

    _update_dtr_state = _update_rts_state = _lines
    _update_break_state = _reconfigure_port
    cts = dsr = ri = cd = property(lambda self: False)
