"""Painted headings and controls shared by the cabinet rooms and dialogs."""

from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .icons import nav_icon
from .widgets import label

ART = Path(__file__).parent / "assets"

NAV = """
#top {background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #214942,stop:1 #102e2a); border-bottom:2px solid #b69250;}
#top QLabel {color:#ecd6a5;}
#top QPushButton {background:transparent;color:#fff0cc;border:1px solid transparent;padding:5px 10px;}
#top QPushButton:checked {background:#376258;color:#ffdfa0;border:1px solid #c69a56;}
#top QPushButton[kind="primary"] {background:#8d3523;border:1px solid #cf9f5e;}
#top QPushButton:hover,#top QPushButton:focus {background:#44675b;border-color:#e9c988;}
"""

PAPER = """
QFrame#roomPaper,QFrame#scrollPaper {background:#faf2de;border:4px double #967142;}
QFrame#card {background:#fffaed;border:1px solid #d5ba88;border-radius:3px;}
QLabel#cardTitle {font:bold 15pt 'KaiTi';color:#183f35;}
QLabel#sub {color:#675842;}
QLabel#heading {font:bold 22pt 'KaiTi';color:#163e35;}
QLabel#accent {color:#973d27;font-weight:bold;}
QLabel#imprint {font:bold 12pt 'KaiTi';color:#ffe8b6;background:#a53920;border:3px double #f5c288;border-radius:5px;padding:1px;}
QLabel#scrollTitle {font:bold 26pt 'KaiTi';color:#162f28;}
QLabel#byline {color:#64311c;font-weight:600;}
QLabel#caption {font:bold 13pt 'KaiTi';color:#994426;}
QFrame#counts {background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #244e45,stop:1 #16352f);border:3px double #d2aa64;}
QFrame#counts QLabel {color:#f6deb0;}
QLabel#value {font:bold 18pt 'Georgia';}
QPushButton {background:#fff9e8;border:1px solid #b19661;color:#263f38;padding:6px 12px;border-radius:3px;}
QPushButton:hover,QPushButton:focus {background:#f9e4b9;border-color:#985026;color:#693018;}
QPushButton[kind="primary"],QDialogButtonBox QPushButton:default {
background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #ae422b,stop:1 #872d1d);color:#fff3d9;border:1px solid #b06239;}
QPushButton[kind="primary"]:hover,QPushButton[kind="primary"]:focus,QDialogButtonBox QPushButton:default:hover {background:#bd5636;border-color:#78361d;}
QPushButton:pressed {background:#edd59e;}
QPushButton:disabled {color:#877f6d;background:#eee7d6;border-color:#d6c8b0;}
QLineEdit,QComboBox,QPlainTextEdit {border:1px solid #c6ac7f;border-radius:3px;padding:6px;background:#fffdf6;color:#193731;selection-background-color:#346257;}
QLineEdit:focus,QComboBox:focus,QPlainTextEdit:focus {border-color:#347563;}
QComboBox QAbstractItemView {background:#fffaeb;selection-background-color:#225147;selection-color:#fff4ce;}
QTextBrowser {color:#233a34;background:#fffbef;border:1px solid #d6bf97;padding:9px 12px;selection-background-color:#386453;}
QTableWidget {background:#fffcf3;alternate-background-color:#f7efd9;border:1px solid #d0b887;selection-background-color:#d2e3d8;selection-color:#132b26;color:#263632;}
QTableWidget::item {padding:3px 6px;}
QTableWidget::item:hover {background:#f1deb3;color:#442816;}
QTableWidget::item:selected {background:#cee3d6;color:#17392e;border:0;}
QHeaderView::section {background:#244d44;color:#ffebba;padding:5px;border:0;border-bottom:2px solid #c8a267;}
QScrollBar:vertical {background:#f6eedc;width:10px;}
QScrollBar::handle:vertical {background:#b99e72;}
QDialog,QScrollArea {background:#faf2de;}
"""


class Banner(QWidget):
    """Use a bounded section of the scroll painting. Keep all text selectable."""

    def __init__(self, key, title, subtitle="", *, compact=False):
        super().__init__()
        self.setObjectName("roomBanner")
        self.compact = compact
        self.art = QPixmap(str(ART / "scrolls.png"))
        row, stamp = {"library": (0, "藏"), "home": (1, "御"), "briefings": (2, "奏")}[
            key
        ]
        h = self.art.height() / 3
        self.source = QRectF(0, h * row + 3, self.art.width(), h - 6)
        self.col = QVBoxLayout(self)
        self.col.setContentsMargins(18 if compact else 25, 8, 16, 8)
        self.col.setSpacing(5)
        self.col.addStretch()
        self.line = QHBoxLayout()
        self.line.setSpacing(10)
        self.line.addWidget(
            label(title, "heading" if compact else "scrollTitle", wrap=False)
        )
        self.line.addWidget(label(stamp, "imprint", wrap=False))
        self.line.addStretch()
        self.col.addLayout(self.line)
        if subtitle:
            self.col.addWidget(label(subtitle, "byline", wrap=False))
        self.col.addStretch()
        self.setFixedHeight(70 if compact else 108)

    def resizeEvent(self, event):
        if not self.compact:
            height = 86 if event.size().width() < 825 else 108
            if self.height() != height:
                self.setFixedHeight(height)
                self.col.setGeometry(self.rect())
        super().resizeEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor("#f8e6c2"))
        if not self.art.isNull():
            width = min(w, int(h * 6.0))
            source = QRectF(self.source)
            if width > h * 4.55:
                source.setTop(source.top() + source.height() * 0.08)
                source.setBottom(source.bottom() - source.height() * 0.09)
            p.drawPixmap(QRectF(w - width, 0, width, h), self.art, source)
            fade = QLinearGradient(w - width, 0, w - width * 0.45, 0)
            fade.setColorAt(0, QColor("#f8e6c2"))
            fade.setColorAt(1, QColor(248, 230, 194, 0))
            p.fillRect(self.rect(), fade)
        p.setPen(QPen(QColor("#996936"), 1))
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        p.setPen(QPen(QColor("#e7c185"), 1))
        p.drawRect(self.rect().adjusted(4, 4, -5, -5))
        p.end()


def emblem(key, size=36, gold=False):
    mark = QLabel()
    mark.setPixmap(nav_icon(key, "#edd197" if gold else "#88552d").pixmap(size, size))
    mark.setFixedSize(size, size)
    mark.setAlignment(Qt.AlignCenter)
    return mark


class Relic(QWidget):
    """One item from a six-piece painted collection, sized to the available row."""

    def __init__(self, index, earned):
        super().__init__()
        self.setMinimumHeight(43)
        self.setMaximumHeight(105)
        self.art = QPixmap(str(ART / "relics.png"))
        top, bottom = (
            (0, 510),
            (0, 482),
            (0, 507),
            (515, 1024),
            (483, 1024),
            (508, 1024),
        )[index]
        self.part = QRectF((index % 3) * 512, top, 512, bottom - top)
        self.earned = earned

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        side = min(self.height(), self.width())
        slot = QRectF((self.width() - side) / 2, 0, side, side)
        if not self.earned:
            p.setOpacity(0.55)
        p.drawPixmap(slot, self.art, self.part)
        p.end()


def totals(items):
    band = QFrame()
    band.setObjectName("counts")
    line = QHBoxLayout(band)
    line.setContentsMargins(12, 9, 12, 9)
    for key, title, n in items:
        line.addStretch()
        line.addWidget(emblem(key, 28, True))
        values = QVBoxLayout()
        values.setSpacing(1)
        values.addWidget(label(title, wrap=False))
        values.addWidget(label(f"{n:,}", "value", wrap=False))
        line.addLayout(values)
        line.addStretch()
    return band


def counsel(title, message, action=None):
    frame = QFrame()
    frame.setObjectName("card")
    line = QHBoxLayout(frame)
    line.setContentsMargins(12, 6, 18, 0)
    portrait = QLabel()
    portrait.setPixmap(
        QPixmap(str(ART / "minister.png")).scaledToHeight(138, Qt.SmoothTransformation)
    )
    line.addWidget(portrait, 0, Qt.AlignBottom)
    words = QVBoxLayout()
    words.setContentsMargins(8, 10, 0, 16)
    words.addStretch()
    words.addWidget(label(title, "cardTitle"))
    words.addWidget(label(message))
    words.addStretch()
    line.addLayout(words, 1)
    if action:
        line.addWidget(action)
    return frame
