"""The courtyard's custom-painted, keyboard-accessible controls."""

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import QPushButton, QWidget

from .icons import STROKES
from .study import ART

GOLD = "#f4d798"
CREAM = "#fff3d2"
CENTER = Qt.AlignCenter


def font(size, family="KaiTi", bold=True):
    f = QFont(family)
    f.setPixelSize(round(size))
    f.setBold(bold)
    return f


def icon(p, key, x, y, size, color=GOLD):
    p.save()
    p.translate(x - size / 2, y - size / 2)
    p.scale(size / 16, size / 16)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(color), 1.12, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    for line in STROKES[key]:
        p.drawPolyline(QPolygonF([QPointF(*point) for point in line]))
    p.restore()


def cut(rect, n):
    x, y, w, h = rect.getRect()
    path = QPainterPath()
    path.moveTo(x + n, y)
    for a, b in [
        (w - n, 0),
        (w, n),
        (w, h - n),
        (w - n, h),
        (n, h),
        (0, h - n),
        (0, n),
    ]:
        path.lineTo(x + a, y + b)
    path.closeSubpath()
    return path


def panel(p, rect, red=False, hot=False):
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.fillPath(cut(rect.translated(0, 3), 8), QColor(17, 10, 8, 100))
    fill = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    top, bottom = ("#ac4430", "#671e19") if red else ("#224841", "#0d2929")
    fill.setColorAt(0, QColor(top).lighter(130 if hot else 100))
    fill.setColorAt(1, QColor(bottom).lighter(130 if hot else 100))
    p.setPen(QPen(QColor("#ffefb6" if hot else "#c99e60"), 2 if hot else 1.5))
    p.setBrush(fill)
    p.drawPath(cut(rect, 8))
    p.setPen(QPen(QColor("#efce8d" if hot else "#ad8c57"), 0.8))
    p.setBrush(Qt.NoBrush)
    p.drawPath(cut(rect.adjusted(4, 4, -4, -4), 5))
    p.restore()


class Sign(QPushButton):
    def __init__(self, scene, title, symbol, hint, action, kind="place"):
        super().__init__(title, scene)
        self.scene = scene
        self.kind = kind
        self.symbol = symbol
        self.hint = hint
        self.setToolTip(hint)
        self.setAccessibleDescription(hint)
        self.setCursor(Qt.PointingHandCursor)
        self.setMouseTracking(True)
        self.clicked.connect(lambda: scene.w.guard(action))

    def enterEvent(self, event):
        self.scene.hint = self.hint
        self.scene.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.scene.hint = ""
        self.scene.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        s = self.scene.scale
        w, h = self.width(), self.height()
        hot = self.underMouse() or self.hasFocus()
        if self.isDown():
            p.translate(0, 2)
        elif hot:
            p.translate(0, -1)
        if self.kind == "round":
            side = min(h - 5, w - 5)
            rect = QRectF((w - side) / 2, 2, side, side)
            p.setBrush(QColor("#345b4f" if hot else "#102e2c"))
            p.setPen(QPen(QColor("#f9da9b" if hot else "#c89e63"), 2.0))
            p.drawEllipse(rect)
            p.setPen(QPen(QColor("#b8965c"), 0.8))
            p.drawEllipse(rect.adjusted(4, 4, -4, -4))
            icon(p, self.symbol, w / 2, h * 0.36, side * 0.32)
            p.setFont(font(side * 0.213, "Microsoft YaHei UI", False))
            p.setPen(QColor(CREAM))
            p.drawText(QRectF(0, h * 0.54, w, h * 0.24), CENTER, self.text())
        elif self.kind == "metric":
            box = QRectF(2, 3, w - 4, h - 7)
            panel(p, box, False, hot)
            icon(p, self.symbol, 22 * s, h / 2, 18 * s)
            p.setFont(font(14 * s, "Microsoft YaHei UI", False))
            p.setPen(QColor(CREAM))
            p.drawText(box.adjusted(23 * s, 0, 0, 0), CENTER, self.text())
        else:
            place = self.kind in ("place", "edict")
            if hot and place:
                halo = QRadialGradient(w / 2, h * 0.48, w / 2)
                halo.setColorAt(0, QColor(255, 219, 97, 130))
                halo.setColorAt(1, QColor(255, 221, 91, 0))
                p.fillRect(self.rect(), halo)
            size = (23 if self.kind == "edict" else 20 if place else 17) * s
            p.setFont(font(size))
            bw = min(
                w - 6,
                p.fontMetrics().horizontalAdvance(self.text())
                + (61 if place else 35) * s,
            )
            bh = (46 if place else 40) * s
            box = QRectF((w - bw) / 2, h - bh - (13 * s if place else 5), bw, bh)
            panel(p, box, self.kind in ("edict", "action"), hot)
            p.setPen(QColor(CREAM))
            if place:
                icon(p, self.symbol, box.left() + 22 * s, box.center().y(), 21 * s)
                x, y = box.center().x(), box.bottom()
                p.setBrush(QColor(GOLD))
                p.setPen(Qt.NoPen)
                p.drawPolygon(
                    QPolygonF(
                        [
                            QPointF(x - 6 * s, y),
                            QPointF(x, y + 6 * s),
                            QPointF(x + 6 * s, y),
                        ]
                    )
                )
                p.setPen(QColor(CREAM))
            p.drawText(
                box.adjusted(24 * s if place else 0, 0, 0, 0), CENTER, self.text()
            )
        p.end()


class Landscape(QWidget):
    def __init__(self, w):
        super().__init__()
        self.w = w
        self.art = QPixmap(str(ART / "court.png"))
        self.scholar = QPixmap(str(ART / "minister.png"))
        self.hint = ""
        self.message = ""
        self.scale = 1.0
        self.motion = True
        self.frame = QTimer(self)
        self.frame.setInterval(65)
        self.frame.timeout.connect(self.animate)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setObjectName("courtyard")

    def showEvent(self, event):
        super().showEvent(event)
        if self.motion:
            self.frame.start()

    def hideEvent(self, event):
        self.frame.stop()
        super().hideEvent(event)

    def animate(self):
        if self.isVisible() and self.w.isActiveWindow() and not self.w.isMinimized():
            self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        w, h = self.width(), self.height()
        self.scale = max(0.82, min(1.4, w / 1090, h / 744))
        # Keep all five landmarks in view on narrow laptops and wide monitors.
        width = min(max(w, 1.34 * h), 1.88 * h)
        height = max(width / 1.5, h)
        self.map = QRectF(
            (w - width) / 2,
            (h - height) * 0.35 if height > h else (h - height) / 2,
            width,
            height,
        )
        self.arrange(w, h, self.scale)
        self.background = None

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(
            QPainter.Antialiasing
            | QPainter.SmoothPixmapTransform
            | QPainter.TextAntialiasing
        )
        w, h, s = self.width(), self.height(), self.scale
        ratio = self.devicePixelRatioF()
        if self.background is None or self.background.devicePixelRatio() != ratio:
            self.background = QPixmap(round(w * ratio), round(h * ratio))
            self.background.setDevicePixelRatio(ratio)
            self.background.fill(QColor("#102b29"))
            base = QPainter(self.background)
            base.setRenderHint(QPainter.SmoothPixmapTransform)
            base.drawPixmap(self.map, self.art, QRectF(self.art.rect()))
            fade = QLinearGradient(0, 0, 0, h)
            fade.setColorAt(0, QColor(6, 23, 25, 198))
            fade.setColorAt(0.165, QColor(6, 23, 25, 0))
            fade.setColorAt(0.74, QColor(6, 23, 25, 0))
            fade.setColorAt(1, QColor(4, 20, 21, 172))
            base.fillRect(self.rect(), fade)
            self.heading(base, s)
            base.end()
        p.drawPixmap(0, 0, self.background)
        if self.motion:
            self.petals(p, time.monotonic())
        self.advisor(p, w, h, s)
        p.end()

    def heading(self, p, s):
        p.save()
        p.scale(s, s)
        p.setFont(font(43, "STXingkai", False))
        for delta, color in [(2, "#152320"), (0, "#fff1c9")]:
            p.setPen(QColor(color))
            p.drawText(
                QRectF(24, 11 + delta, 200, 54),
                Qt.AlignLeft | Qt.AlignVCenter,
                "科研内阁",
            )
        left = 30 + p.fontMetrics().horizontalAdvance("科研内阁")
        p.setBrush(QColor("#a33724"))
        p.setPen(QPen(QColor("#fbd797"), 1))
        p.drawRoundedRect(QRectF(left, 22, 25, 28), 3, 3)
        p.setFont(font(18))
        p.setPen(QColor(CREAM))
        p.drawText(QRectF(left, 22, 25, 28), CENTER, "御")
        p.setFont(font(14, "Microsoft YaHei UI", False))
        for delta, color in [(1.5, "#182826"), (0, "#fff7df")]:
            p.setPen(QColor(color))
            p.drawText(QRectF(28, 62 + delta, 260, 23), Qt.AlignVCenter, self.date_text)
        p.restore()

    def advisor(self, p, w, h, s):
        box = self.speech
        panel(p, box)
        target = QRectF(3 * s, h - 207 * s, 182 * s, 208 * s)
        p.drawPixmap(target, self.scholar, QRectF(self.scholar.rect()))
        caption = box.adjusted(79 * s, 10 * s, -18 * s, -8 * s)
        p.setPen(QColor(GOLD))
        p.setFont(font(21 * s))
        p.drawText(caption, Qt.AlignTop | Qt.AlignLeft, "首辅")
        p.setFont(font(13 * s, "Microsoft YaHei UI", False))
        p.drawText(
            caption.adjusted(54 * s, 4 * s, 0, 0), Qt.AlignLeft | Qt.AlignTop, self.duty
        )
        p.setPen(QColor(CREAM))
        p.setFont(font(16 * s, "Microsoft YaHei UI", False))
        p.drawText(
            caption.adjusted(0, 27 * s, -117 * s, 0),
            Qt.AlignVCenter | Qt.TextWordWrap,
            self.hint or self.message,
        )

    def petals(self, p, t):
        # Wind and gravity over the foreground. No background morphing.
        w, h, s = self.width(), self.height(), self.scale
        p.setPen(Qt.NoPen)
        for i in range(19):
            u = (t / (13 + i % 8) + i * 0.618) % 1
            x = w * ((0.27 * i + 0.32 * u + 0.02 * math.sin(t * 0.73 + i)) % 1)
            y = (u * 1.12 - 0.06) * h
            p.save()
            p.translate(x, y)
            p.rotate(80 * math.sin(t * 0.9 + i))
            p.setBrush(QColor(255, 206 + i % 4 * 8, 219, 185))
            p.drawEllipse(
                QPointF(0, 0), s * (3 + i % 3), s * (1 + 0.9 * math.cos(t + i))
            )
            p.restore()
