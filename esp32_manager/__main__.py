import sys
import traceback

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from .errors import DeviceError
from .ui import theme
from .ui.common import show_error
from .ui.main_window import MainWindow


def create_app() -> QApplication:
    app = QApplication(sys.argv)
    app.setApplicationName("ESP32 管理工具")
    app.setStyle("Fusion")
    app.setPalette(theme.palette())
    app.setFont(QFont(theme.UI_FONT, 10))
    app.setStyleSheet(theme.STYLE)
    return app


def main() -> int:
    app = create_app()
    window = MainWindow()
    # 沒有主控台時，未處理的例外會無聲消失，所以改用對話框顯示
    sys.excepthook = lambda kind, error, tb: show_error(
        window, DeviceError(f"程式發生錯誤：{error}", "".join(traceback.format_exception(kind, error, tb)))
    )
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
