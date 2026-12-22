"""Offline monoline departmental symbols, painted at native device resolution."""

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF

# Each stroke is a small polyline in a shared 16-unit square.
STROKES = {
    "home": [
        [(1, 7), (8, 2), (15, 7)],
        [(3, 8), (13, 8)],
        [(4, 9), (4, 13)],
        [(8, 9), (8, 13)],
        [(12, 9), (12, 13)],
        [(2, 14), (14, 14)],
    ],
    "orders": [
        [(3, 2), (12, 2), (12, 13), (10, 15), (3, 15), (3, 2)],
        [(5, 5), (10, 5)],
        [(5, 8), (10, 8)],
        [(5, 11), (8, 11)],
    ],
    "diagnose": [[(1, 8), (5, 8), (7, 3), (9, 13), (11, 8), (15, 8)]],
    "strategy": [[(4, 15), (4, 2), (13, 2), (11, 5), (13, 8), (4, 8)]],
    "science": [
        [(8, 2), (8, 13)],
        [(3, 4), (13, 4)],
        [(3, 5), (1, 9), (5, 9), (3, 5)],
        [(13, 5), (11, 9), (15, 9), (13, 5)],
        [(5, 14), (11, 14)],
    ],
    "execute": [
        [(3, 2), (13, 2), (13, 14), (3, 14), (3, 2)],
        [(6, 5), (10, 8), (6, 11), (6, 5)],
    ],
    "investigate": [
        [(3, 3), (8, 2), (11, 5), (11, 8), (8, 11), (4, 11), (2, 8), (2, 5), (3, 3)],
        [(10, 10), (15, 15)],
    ],
    "research": [
        [(2, 11), (6, 7), (9, 10), (14, 4)],
        [(10, 4), (14, 4), (14, 8)],
        [(1, 14), (15, 14)],
    ],
    "practice": [
        [(5, 2), (11, 2)],
        [(6, 3), (6, 7), (2, 13), (3, 14), (13, 14), (14, 13), (10, 7), (10, 3)],
        [(5, 10), (11, 10)],
    ],
    "resource": [
        [(2, 3), (14, 3), (14, 13), (2, 13), (2, 3)],
        [(2, 6), (14, 6)],
        [(6, 7), (6, 13)],
        [(9, 9), (12, 9)],
    ],
    "knowledge": [
        [
            (1, 3),
            (5, 3),
            (8, 5),
            (11, 3),
            (15, 3),
            (15, 12),
            (11, 12),
            (8, 14),
            (5, 12),
            (1, 12),
            (1, 3),
        ],
        [(8, 5), (8, 14)],
    ],
    "engineering": [
        [(2, 3), (14, 3), (14, 11), (2, 11), (2, 3)],
        [(8, 11), (8, 14)],
        [(5, 14), (11, 14)],
    ],
    "audit": [
        [(2, 4), (8, 1), (14, 4), (13, 10), (8, 15), (3, 10), (2, 4)],
        [(5, 8), (7, 10), (11, 6)],
    ],
    "reform": [
        [(2, 13), (2, 9), (5, 9), (5, 13)],
        [(7, 13), (7, 6), (10, 6), (10, 13)],
        [(12, 13), (12, 3), (15, 3), (15, 13)],
    ],
}


def nav_icon(key):
    pix = QPixmap(48, 48)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(3, 3)
    pen = QPen(QColor("#c7c5ad"), 1.05)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    for stroke in STROKES[key]:
        p.drawPolyline(QPolygonF([QPointF(x, y) for x, y in stroke]))
    p.end()
    return QIcon(pix)
