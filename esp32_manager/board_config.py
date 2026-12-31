"""板子的基本設定：存成 JSON，開機時由 boot.py 套用。"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, fields

from .micropython import Board

CONFIG_PATH = "/esp32_config.json"
MODULE_PATH = "/esp32_setup.py"
BOOT_PATH = "/boot.py"
CPU_CHOICES = (80, 160, 240)

_BEGIN = "# >>> esp32-manager"
_END = "# <<< esp32-manager"
_BLOCK = f"""{_BEGIN}
try:
    import esp32_setup
    esp32_setup.apply()
except Exception as e:
    print('esp32_setup:', e)
{_END}
"""

# 在板子上執行。每一段各自處理例外，一項設定失敗不影響其他項，也不會讓板子開不了機。
_MODULE = '''\
# 由 ESP32 管理工具產生。設定內容在 esp32_config.json。
import json


def load():
    with open('/esp32_config.json') as f:
        return json.load(f)


def _cpu(c):
    if c.get('cpu_mhz'):
        import machine
        machine.freq(c['cpu_mhz'] * 1000000)


def _hostname(c):
    if c.get('hostname'):
        import network
        network.hostname(c['hostname'])


def _wifi(c):
    import network
    w = network.WLAN(network.STA_IF)
    if not c.get('wifi_enabled'):
        w.active(False)
        return
    w.active(True)
    try:
        w.disconnect()
    except OSError:
        pass
    w.connect(c['wifi_ssid'], c.get('wifi_password') or None)


def _ap(c):
    import network
    a = network.WLAN(network.AP_IF)
    if not c.get('ap_enabled'):
        a.active(False)
        return
    a.active(True)
    key = c.get('ap_password')
    try:
        if key:
            a.config(ssid=c['ap_ssid'], security=3, key=key)
        else:
            a.config(ssid=c['ap_ssid'], security=0)
    except (ValueError, TypeError):
        if key:
            a.config(essid=c['ap_ssid'], authmode=3, password=key)
        else:
            a.config(essid=c['ap_ssid'], authmode=0)


def apply():
    c = load()
    errors = []
    for name, step in (('cpu', _cpu), ('hostname', _hostname), ('wifi', _wifi), ('ap', _ap)):
        try:
            step(c)
        except Exception as e:
            errors.append('%s: %s' % (name, e))
            print('esp32_setup:', errors[-1])
    return errors
'''


@dataclass
class BoardConfig:
    hostname: str = ""
    wifi_enabled: bool = False
    wifi_ssid: str = ""
    wifi_password: str = ""
    ap_enabled: bool = False
    ap_ssid: str = ""
    ap_password: str = ""
    cpu_mhz: int = 0  # 0 = 不變更

    def problems(self) -> dict[str, str]:
        """欄位名稱 → 問題說明；空的代表可以儲存。"""
        bad: dict[str, str] = {}
        if self.hostname and not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,30}[A-Za-z0-9])?", self.hostname):
            bad["hostname"] = "只能用英文字母、數字和連字號，最多 32 個字，頭尾不能是連字號。"
        for prefix, what in (("wifi", "Wi-Fi"), ("ap", "基地台")):
            if not getattr(self, f"{prefix}_enabled"):
                continue
            ssid, password = getattr(self, f"{prefix}_ssid"), getattr(self, f"{prefix}_password")
            if not ssid:
                bad[f"{prefix}_ssid"] = f"請填寫{what}名稱。"
            elif len(ssid.encode()) > 32:
                bad[f"{prefix}_ssid"] = "名稱太長，最多 32 個位元組（中文字一個算 3 個）。"
            if password and not 8 <= len(password.encode()) <= 63:
                bad[f"{prefix}_password"] = "密碼要 8 到 63 個字。沒有密碼就留空。"
        return bad

    @classmethod
    def from_json(cls, text: str) -> BoardConfig:
        raw = json.loads(text)
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in raw.items() if k in names})


def with_boot_block(boot: str) -> str:
    """在 boot.py 加上（或更新）我們的區塊，其他內容原封不動。"""
    boot = without_boot_block(boot)
    if boot and not boot.endswith("\n"):
        boot += "\n"
    return boot + _BLOCK


def without_boot_block(boot: str) -> str:
    return re.sub(re.escape(_BEGIN) + r".*?" + re.escape(_END) + r"\n?", "", boot, flags=re.S)


def load(board: Board) -> BoardConfig | None:
    if not board.exists(CONFIG_PATH):
        return None
    return BoardConfig.from_json(board.read_file(CONFIG_PATH).decode("utf-8"))


def _read_boot(board: Board) -> str:
    return board.read_file(BOOT_PATH).decode("utf-8") if board.exists(BOOT_PATH) else ""


def save(board: Board, config: BoardConfig) -> list[str]:
    """寫入設定並立即套用，回傳套用時失敗的項目。"""
    text = json.dumps(asdict(config), ensure_ascii=False)
    board.write_file(CONFIG_PATH, text.encode("utf-8"))
    board.write_file(MODULE_PATH, _MODULE.encode("utf-8"))
    old = _read_boot(board)
    new = with_boot_block(old)
    if new != old:
        board.write_file(BOOT_PATH, new.encode("utf-8"))
    out = board.exec(
        "import sys, json\nsys.modules.pop('esp32_setup', None)\nimport esp32_setup\n"
        "print('@@' + json.dumps(esp32_setup.apply()))\n",
        timeout=20,
    )
    result = [line for line in out.splitlines() if line.startswith("@@")]
    return json.loads(result[-1][2:]) if result else []


def remove(board: Board) -> None:
    """拿掉本工具加上的設定，boot.py 其他內容保留。"""
    old = _read_boot(board)
    new = without_boot_block(old)
    if new != old:
        board.write_file(BOOT_PATH, new.encode("utf-8"))
    for path in (CONFIG_PATH, MODULE_PATH):
        if board.exists(path):
            board.remove(path)
