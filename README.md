# ESP32 管理工具

在 Windows 上查看 ESP32 狀態、修改設定、編輯板子上的檔案、燒錄韌體。

點兩下 `start.bat` 啟動。第一次執行會自動安裝需要的套件（需要 Python 3.10 以上）。

沒有板子時，連接埠選「模擬裝置」就能試用所有功能。模擬裝置的數值不是真的，
程式碼也是由電腦上的 Python 執行，不能用來確認程式在板子上會不會動。

## 功能

| 頁面 | 內容 | 板子需要的韌體 | 對板子的影響 |
| --- | --- | --- | --- |
| 狀態：晶片資訊 | 型號、MAC、flash 配置、目前的韌體 | 都可以 | 重置板子 |
| 狀態：執行狀態 | 記憶體、檔案空間、溫度、Wi-Fi | MicroPython | 中斷正在執行的程式 |
| 設定 | 裝置名稱、Wi-Fi、基地台、CPU 頻率 | MicroPython | 寫入檔案並立即套用 |
| 檔案 | 瀏覽、編輯、上傳、下載、執行 | MicroPython | 中斷正在執行的程式 |
| 韌體 | 燒錄、備份、清除 | 都可以 | 重置板子；燒錄和清除會改變內容 |
| 序列埠輸出 | 看輸出、送文字 | 都可以 | 無 |

程式被中斷後，按「重新啟動」就會從頭執行。

## 設定存在哪裡

「設定」頁會在板子上建立 `esp32_config.json` 和 `esp32_setup.py`，並在 `boot.py` 加上一段
有標記的程式，讓設定在開機時套用。`boot.py` 其他內容不會變動；按「移除板子上的設定」就會拿掉這些檔案和程式。
Wi-Fi 密碼以明碼存在 `esp32_config.json`。

## 連不上板子時

- 連接埠清單沒有板子：換一條可以傳資料的 USB 線，或安裝板子 USB 晶片（CP210x 或 CH340）的驅動程式。
- 連接埠被占用：關閉 Arduino IDE、Thonny 等程式。
- 無法進入燒錄模式：按住 BOOT，按一下 EN（RESET），放開 BOOT，再試一次。

## 開發

```powershell
.venv\Scripts\python.exe -m pip install pytest
.venv\Scripts\python.exe -m pytest
```

- `chip.py`：透過 esptool 操作晶片
- `micropython.py`：透過 raw REPL 操作 MicroPython
- `session.py`：輪流使用同一個序列埠
- `simulator/`：模擬裝置，測試也使用它
- `ui/`：視窗介面
