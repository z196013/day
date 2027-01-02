"""Shared native Qt controls for the cabinet workspace."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)


def label(text, style="", wrap=True):
    w = QLabel(str(text))
    w.setTextFormat(Qt.PlainText)
    w.setWordWrap(wrap)
    if style:
        w.setObjectName(style)
    w.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return w


def button(text, callback, primary=False):
    b = QPushButton(text)
    b.setCursor(Qt.PointingHandCursor)
    if primary:
        b.setProperty("kind", "primary")
    b.clicked.connect(lambda checked=False: callback())
    return b


def bar(*items):
    w = QWidget()
    layout = QHBoxLayout(w)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    for item in items:
        layout.addWidget(item)
    layout.addStretch()
    return w


def card(title="", aside=""):
    w = QFrame()
    w.setObjectName("card")
    layout = QVBoxLayout(w)
    layout.setContentsMargins(19, 15, 19, 17)
    layout.setSpacing(9)
    if title:
        row = QHBoxLayout()
        row.addWidget(label(title, "cardTitle"))
        row.addStretch()
        if aside:
            row.addWidget(label(aside, "sub"))
        layout.addLayout(row)
    return w, layout


def fill_table(w, rows):
    w.setRowCount(len(rows))
    for i, row in enumerate(rows):
        for j, v in enumerate(row):
            full = str(v if v is not None else "—")
            item = QTableWidgetItem(" ".join(full.splitlines())[:120])
            item.setToolTip(full[:900])
            w.setItem(i, j, item)


def table(headers, rows, on_open=None):
    w = QTableWidget(0, len(headers))
    w.setHorizontalHeaderLabels(headers)
    w.verticalHeader().hide()
    w.setAlternatingRowColors(True)
    w.setShowGrid(False)
    w.setSelectionBehavior(QAbstractItemView.SelectRows)
    w.setEditTriggers(QAbstractItemView.NoEditTriggers)
    w.setSelectionMode(QAbstractItemView.SingleSelection)
    fill_table(w, rows)
    head = w.horizontalHeader()
    head.setMaximumSectionSize(310)
    for j in range(len(headers)):
        head.setSectionResizeMode(j, QHeaderView.ResizeToContents)
    if headers:
        head.setSectionResizeMode(0, QHeaderView.Stretch)
    head.setStretchLastSection(False)
    w.verticalHeader().setDefaultSectionSize(33)
    w.setMinimumHeight(min(270, max(70, 38 + len(rows) * 33)))
    w.setMaximumHeight(370)
    if on_open:
        w.cellDoubleClicked.connect(lambda r, c: on_open(r))
    return w


class Form(QDialog):
    def __init__(self, parent, title, description="", *, heading=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(570, 550)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.addWidget(heading if heading is not None else label(title, "heading"))
        if description:
            outer.addWidget(label(description, "sub"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        self.form = QFormLayout(body)
        self.form.setLabelAlignment(Qt.AlignLeft)
        self.form.setVerticalSpacing(12)
        self.form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        scroll.setWidget(body)
        outer.addWidget(scroll)
        action = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        action.button(QDialogButtonBox.Ok).setText("确定")
        action.button(QDialogButtonBox.Cancel).setText("取消")
        action.accepted.connect(self.accept)
        action.rejected.connect(self.reject)
        outer.addWidget(action)
        self.inputs = {}

    def field(self, key, title, value="", kind="text", options=None):
        if kind == "bool":
            w = QCheckBox()
            w.setChecked(bool(value))
            read = w.isChecked
        elif kind in ("int", "float"):
            w = QSpinBox() if kind == "int" else QDoubleSpinBox()
            if kind == "float":
                w.setDecimals(6)
            w.setRange(*options)
            w.setValue(value)
            read = w.value
        elif kind == "choice":
            w = QComboBox()
            w.addItems(options)
            w.setCurrentText(str(value))
            read = w.currentText
        elif kind == "long":
            w = QPlainTextEdit(str(value))
            w.setMaximumHeight(85)
            read = w.toPlainText
        else:
            w = QLineEdit(str(value))
            read = w.text
            if kind == "secret":
                w.setEchoMode(QLineEdit.Password)
            if kind in ("file", "dir", "save"):
                wrap = QWidget()
                row = QHBoxLayout(wrap)
                row.setContentsMargins(0, 0, 0, 0)
                row.addWidget(w)

                def choose():
                    if kind == "dir":
                        picked = QFileDialog.getExistingDirectory(self, title, w.text())
                    elif kind == "save":
                        picked = QFileDialog.getSaveFileName(self, title, w.text())[0]
                    else:
                        picked = QFileDialog.getOpenFileName(self, title, w.text())[0]
                    if picked:
                        w.setText(picked)

                row.addWidget(button("选择…", choose))
                w.setObjectName("field_" + key)
                self.form.addRow(title, wrap)
                self.inputs[key] = read
                return w
        w.setObjectName("field_" + key)
        self.form.addRow(title, w)
        self.inputs[key] = read
        return w

    def values(self):
        if self.exec() != QDialog.Accepted:
            return None
        return {k: f() for k, f in self.inputs.items()}


class ArtPanel(QFrame):
    def __init__(self, asset):
        super().__init__()
        self.art = QPixmap(str(asset))
        self.setMinimumHeight(165)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor("#efe8d6"))
        if not self.art.isNull():
            width = min(self.width(), int(self.height() * 2.7))
            img = self.art.scaled(
                width,
                self.height(),
                Qt.KeepAspectRatioByExpanding,
                Qt.SmoothTransformation,
            )
            p.drawPixmap(
                self.width() - width, -max(0, (img.height() - self.height()) // 2), img
            )
            g = QLinearGradient(
                self.width() - width, 0, self.width() - width + width * 0.53, 0
            )
            g.setColorAt(0, QColor("#efe8d6"))
            g.setColorAt(1, QColor(239, 232, 214, 0))
            p.fillRect(self.rect(), g)
        p.setPen(QColor("#c8b792"))
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        p.end()


def stylesheet(size=10, theme="宣纸"):
    bg = "#f4f1e9" if theme == "宣纸" else "#edf0ed"
    return """
QWidget {color:#292c29;font-family:'Microsoft YaHei UI','Microsoft YaHei',sans-serif;font-size:FONT_SIZEpt;}
QMainWindow,QDialog,QScrollArea,QWidget#canvas {background:PAPER_COLOR;}
QScrollArea,QStackedWidget {border:0;} QScrollArea > QWidget > QWidget{background:transparent;}
QFrame#sidebar,QWidget#navBody {background:#222d2a;}
QLabel#brand {color:#f4e8d4;font: bold 19pt 'SimSun';}
QLabel#sideGroup {color:#b5ad94;font-size:9pt; padding:4px 8px 1px 8px;}
QPushButton[nav="true"] {background:transparent;border:0;color:#e0e2d9;text-align:left;padding:5px 12px;border-radius:3px;}
QPushButton[nav="true"]:hover {background:#33423b;}
QPushButton[nav="true"]:checked {background:#455247;color:#f6e3b8;border-left:3px solid #c5a571;}
QLabel#sideFoot {color:#b7c2b9;font-size:9pt;}
QFrame#top {background:#faf8f2;border-bottom:1px solid #dad6c9;}
QFrame#card {background:#fdfcf7;border:1px solid #d8d5c8;border-radius:5px;}
QLabel {background:transparent;} QLabel#heading {font:bold 22pt 'SimSun';color:#26372e;}
QLabel#heroTitle {font:bold 30pt 'SimSun';color:#27392e;}
QLabel#cardTitle {font:bold 13pt 'Microsoft YaHei UI';color:#34473b;}
QLabel#sub {color:#626b62;font-size:9.5pt;} QLabel#accent {color:#934638;font-weight:bold;}
QLabel#num {font:600 22pt 'Georgia';color:#324b3b;}
QPushButton {border:1px solid #bbbba9;border-radius:4px;padding:6px 12px;background:#faf9f2;}
QPushButton:hover {background:#efe9d9;} QPushButton:disabled {color:#898d83;}
QPushButton[kind="primary"] {background:#8f4034;color:white;border-color:#8f4034;} QPushButton[kind="primary"]:hover {background:#a05140;}
QLineEdit,QComboBox,QSpinBox,QDoubleSpinBox,QPlainTextEdit,QTextBrowser {background:#fffefa;border:1px solid #bfbfb1;padding:5px;border-radius:3px;selection-background-color:#657b66;}
QTableWidget {background:#fffef8;alternate-background-color:#f6f5ed;border:1px solid #dedbcf;selection-background-color:#d5e0d0;selection-color:#223226;}
QHeaderView::section {background:#eeece2;color:#4d594d;padding:5px;border:0;border-bottom:1px solid #d7d5c9;}
QScrollBar:vertical {width:9px;background:transparent;} QScrollBar::handle:vertical {background:#babeb1;min-height:24px;border-radius:4px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
QToolTip {background:#fdfbee;color:#222;border:1px solid #aa9;}
""".replace("FONT_SIZE", str(size)).replace("PAPER_COLOR", bg)
