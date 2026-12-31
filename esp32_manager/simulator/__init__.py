"""模擬的 ESP32：不接板子也能試用與測試。

pyserial 會把 sim:// 開頭的網址交給本套件的 protocol_sim，所以程式其他部分
（包括 esptool）都把它當成一般的序列埠。
"""

import serial

SIMULATOR_URL = "sim://esp32"

if __name__ not in serial.protocol_handler_packages:
    serial.protocol_handler_packages.append(__name__)
