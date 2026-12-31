"""配色與樣式。取材自開發板：防焊綠、鍍金焊盤、金屬屏蔽罩的灰。"""

from pathlib import Path

from PySide6.QtGui import QColor, QFont, QPalette

_ASSETS = (Path(__file__).parent / "assets").as_posix()

SHIELD = "#E4E9E7"
PAPER = "#FAFBFA"
INK = "#16241F"
MASK = "#0E4F3F"
MASK_DEEP = "#0A3B2F"
GOLD = "#C79A3B"
LINE = "#C3CDC8"
MUTED = "#51625B"
DANGER = "#A8322A"
STEEL = "#33708F"
GRAPHITE = "#5B6B65"

# flash 配置圖：分類 → (底色, 字色)
SEGMENT_COLORS = {
    "app": (MASK, "#FFFFFF"),
    "fs": (STEEL, "#FFFFFF"),
    "data": (GOLD, INK),
    "boot": (GRAPHITE, "#FFFFFF"),
    "free": (PAPER, MUTED),
}

UI_FONT = "Microsoft JhengHei UI"
CODE_FAMILIES = ["Cascadia Mono", "Consolas", UI_FONT]


def code_font(size: int = 10) -> QFont:
    font = QFont()
    font.setFamilies(CODE_FAMILIES)
    font.setPointSize(size)
    font.setStyleHint(QFont.StyleHint.Monospace)
    return font


def palette() -> QPalette:
    p = QPalette()
    roles = QPalette.ColorRole
    for role, color in (
        (roles.Window, SHIELD), (roles.Base, PAPER), (roles.AlternateBase, SHIELD), (roles.Button, PAPER),
        (roles.WindowText, INK), (roles.Text, INK), (roles.ButtonText, INK), (roles.ToolTipText, INK),
        (roles.ToolTipBase, PAPER), (roles.PlaceholderText, MUTED),
        (roles.Highlight, MASK), (roles.HighlightedText, "#FFFFFF"),
    ):
        p.setColor(role, QColor(color))
    for role in (roles.Text, roles.ButtonText, roles.WindowText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor("#8D9A95"))
    return p


STYLE = f"""
QToolTip {{ background: {PAPER}; color: {INK}; border: 1px solid {LINE}; padding: 4px; }}

#sidebar {{ background: {MASK}; }}
#sidebar QLabel {{ color: #DCE8E3; }}
#sidebar #brand {{ color: white; font-size: 17pt; font-weight: 700; }}
#sidebar #notice {{ background: {GOLD}; color: {INK}; border-radius: 3px; padding: 6px 8px; }}
#sidebar QPushButton#nav {{
    background: transparent; color: #DCE8E3; border: none; border-left: 4px solid transparent;
    border-radius: 0; text-align: left; padding: 10px 14px; font-size: 11pt;
}}
#sidebar QPushButton#nav:hover {{ background: {MASK_DEEP}; }}
#sidebar QPushButton#nav:checked {{ background: {MASK_DEEP}; color: white; border-left-color: {GOLD}; font-weight: 600; }}
#sidebar QPushButton#nav:focus {{ border-left-color: white; }}

QPushButton {{
    background: {PAPER}; border: 1px solid #9FADA7; border-radius: 4px; padding: 6px 14px;
}}
QPushButton:hover {{ border-color: {MASK}; }}
QPushButton:pressed {{ background: #DDE5E1; }}
QPushButton:focus {{ border: 2px solid {MASK}; padding: 5px 13px; }}
QPushButton:disabled {{ background: transparent; border-color: {LINE}; color: #8D9A95; }}
QPushButton[role="primary"] {{ background: {MASK}; color: white; border-color: {MASK}; }}
QPushButton[role="primary"]:hover {{ background: {MASK_DEEP}; }}
QPushButton[role="primary"]:focus {{ border: 2px solid {GOLD}; }}
QPushButton[role="primary"]:disabled {{ background: transparent; color: #8D9A95; border-color: {LINE}; }}
QPushButton[role="danger"] {{ color: {DANGER}; border-color: {DANGER}; }}
QPushButton[role="danger"]:disabled {{ color: #8D9A95; border-color: {LINE}; }}
#sidebar QPushButton[role="connect"] {{ background: {GOLD}; color: {INK}; border-color: {GOLD}; font-weight: 600; }}
#sidebar QPushButton[role="connect"]:hover {{ background: #D8AE55; }}
#sidebar QPushButton[role="connect"]:focus {{ border: 2px solid white; }}
#sidebar QPushButton[role="connect"]:disabled {{ background: {MASK_DEEP}; color: #8FAAA0; border-color: {MASK_DEEP}; }}

QLineEdit, QComboBox, QSpinBox {{
    background: {PAPER}; border: 1px solid #9FADA7; border-radius: 4px; padding: 5px 8px; min-height: 20px;
}}
QLineEdit:focus, QComboBox:focus {{ border: 2px solid {MASK}; padding: 4px 7px; }}
QLineEdit:disabled, QComboBox:disabled {{ background: transparent; border-color: {LINE}; }}
QLineEdit[invalid="true"] {{ border: 2px solid {DANGER}; padding: 4px 7px; }}
/* 預設的彈出選單不理會選取色，選到的那一列會變成白底白字；0 代表改用一般清單 */
QComboBox {{ combobox-popup: 0; }}
QComboBox::drop-down {{ border: none; width: 26px; }}
QComboBox::down-arrow {{ image: url("{_ASSETS}/chevron.svg"); width: 12px; height: 12px; }}
QCheckBox {{ spacing: 7px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid #71827B; border-radius: 3px; background: {PAPER}; }}
QCheckBox::indicator:checked {{ background: {MASK}; border-color: {MASK}; image: url("{_ASSETS}/check.svg"); }}
QCheckBox::indicator:focus {{ border: 2px solid {GOLD}; }}
#sidebar QComboBox:disabled, #sidebar QPushButton:disabled {{ color: #B4CAC1; border-color: #3F7565; }}
QComboBox QAbstractItemView {{
    background: {PAPER}; color: {INK}; border: 1px solid {LINE};
    outline: 0;
}}
QComboBox QAbstractItemView::item {{ min-height: 20px; padding: 3px 7px; }}
QComboBox QAbstractItemView::item:selected {{ background: {MASK}; color: white; }}

#title {{ font-size: 18pt; font-weight: 700; }}
#section {{ font-size: 12pt; font-weight: 600; }}
#muted {{ color: {MUTED}; }}
#error {{ color: {DANGER}; }}

QTreeWidget, QTableWidget, QPlainTextEdit {{ background: {PAPER}; border: 1px solid {LINE}; }}
QTreeWidget::item, QTableWidget::item {{ padding: 3px 4px; }}
QTreeWidget::item:selected, QTableWidget::item:selected {{ background: {MASK}; color: white; }}
QHeaderView::section {{
    background: transparent; color: {MUTED}; border: none; border-bottom: 1px solid {LINE}; padding: 5px 6px; text-align: left;
}}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: transparent; border: 1px solid transparent; border-bottom: none; padding: 6px 10px; }}
QTabBar::tab:selected {{ background: {PAPER}; border-color: {LINE}; }}
QSplitter::handle {{ background: {SHIELD}; }}
QScrollArea, #page {{ background: {SHIELD}; border: none; }}
QProgressBar {{ background: #D3DBD7; border: none; border-radius: 3px; max-height: 8px; text-align: center; }}
QProgressBar::chunk {{ background: {MASK}; border-radius: 3px; }}
#sidebar QProgressBar {{ background: {MASK_DEEP}; }}
#sidebar QProgressBar::chunk {{ background: {GOLD}; }}
"""
