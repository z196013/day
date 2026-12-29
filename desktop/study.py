"""Paper desk and shared in-game dialog style."""

from html import escape
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .reading import GOAL, ReadingLog, preference, remember
from .widgets import button, label

ART = Path(__file__).parent / "assets"


class Room(QWidget):
    """Shared interior around the existing library, weekly report and directives."""

    def __init__(self, w):
        super().__init__()
        self.art = QPixmap(str(ART / "study.png"))
        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(32, 22, 32, 23)
        panel = QFrame()
        panel.setObjectName("roomPaper")
        self.outer.addWidget(panel)
        self.body = QVBoxLayout(panel)
        self.body.setContentsMargins(21, 17, 21, 19)
        self.body.setSpacing(10)
        self.setStyleSheet("""
        #roomPaper {background:rgba(255,249,232,247);border:3px double #aa895b;}
        #roomPaper #heading {font:bold 22pt 'KaiTi';color:#283e35;}
        #roomPaper #card {background:#fffdf4;border:1px solid #d7c6a2;}
        """)

    def resizeEvent(self, event):
        margin = max(15, min(155, int((self.width() - 920) / 3) + 40))
        self.outer.setContentsMargins(margin, 18, margin, 20)
        super().resizeEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.drawPixmap(self.rect(), self.art)
        p.end()


class Study(QDialog):
    def __init__(self, w, title, size=(990, 690)):
        super().__init__(w)
        self.finished.connect(self.deleteLater)
        self.setWindowTitle(title)
        self.w = w
        self.art = QPixmap(str(ART / "study.png"))
        width = min(w.width() - 24, size[0])
        self.resize(width, min(w.height() - 32, size[1]))
        outer = QVBoxLayout(self)
        mx = max(24, (width - 800) // 2)
        outer.setContentsMargins(mx, 32, mx, 32)
        frame = QFrame()
        frame.setObjectName("scrollPaper")
        outer.addWidget(frame)
        self.body = QVBoxLayout(frame)
        self.body.setContentsMargins(26, 19, 26, 19)
        self.body.setSpacing(12)
        self.setStyleSheet("""
        #scrollPaper {background:rgba(255,249,230,248);border:3px double #a77940;}
        QLabel#heading {font: bold 21pt 'KaiTi';color:#263d39;}
        QLabel#accent {color:#92412a; font-weight:600;}
        QPushButton {background:#fff9e8; padding:7px 13px; border:1px solid #b49b71; color:#38392d;}
        QPushButton:hover,QPushButton:focus {background:#f6e7c5;border:1px solid #946038;}
        QPushButton[kind="primary"] {background:#933928;color:#fff6d9;border-color:#bc7752;}
        QPushButton[kind="primary"]:hover {background:#b24e2f;}
        QPushButton:disabled {color:#a1927e; background:#ede6d6;}
        QTextBrowser {background:transparent;border:0;border-top:1px solid #d4bb8e;
          border-bottom:1px solid #d4bb8e;padding:8px 2px;selection-background-color:#476656;}
        """)

    def paintEvent(self, event):
        if not self.art.isNull():
            p = QPainter(self)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawPixmap(self.rect(), self.art)
            p.end()

    def action(self, title, callback, primary=False):
        b = button(title, lambda: self.w.guard(callback), primary)
        b.setAutoDefault(False)
        return b


class Desk(Study):
    def __init__(self, w, papers, *, resume=False):
        super().__init__(w, "阅卷亭")
        self.log = ReadingLog(w.cabinet.home)
        self.papers = self.log.queue(papers) if resume else papers
        self.resume = resume
        self.index = 0
        if resume:
            last = preference(self.log.home, "bookmark")
            self.index = next(
                (
                    i
                    for i, p in enumerate(self.papers)
                    if p["reading_id"] == last and "read" not in self.log.flags(p)
                ),
                0,
            )
        top = QHBoxLayout()
        top.addWidget(label("阅卷亭", "heading"))
        self.position = label("", "sub")
        top.addWidget(self.position)
        top.addStretch()
        self.progress = label("", "accent", wrap=False)
        top.addWidget(self.progress)
        self.body.addLayout(top)
        self.paper = QTextBrowser()
        self.paper.setOpenLinks(False)
        self.paper.setObjectName("readingText")
        self.body.addWidget(self.paper, 1)
        line = QHBoxLayout()
        self.source = self.action("原文", lambda: self.visit("paper_url"))
        self.pdf = self.action("公开全文", lambda: self.visit("pdf_url"))
        self.star = self.action("收藏", lambda: self.mark("star"))
        self.read = self.action("标为已读", lambda: self.mark("read"), True)
        line.addWidget(self.source)
        line.addWidget(self.pdf)
        line.addStretch()
        self.feedback = label("", "accent", wrap=False)
        line.addWidget(self.feedback)
        line.addWidget(self.star)
        line.addWidget(self.read)
        self.body.addLayout(line)
        foot = QHBoxLayout()
        self.prev = self.action("上一卷", lambda: self.move(-1))
        self.next = self.action("下一卷", lambda: self.move(1))
        for b in self.prev, self.next:
            foot.addWidget(b)
            b.setVisible(len(self.papers) > 1)
        foot.addWidget(
            label(
                "方向键翻篇，手动标记才计入进度。"
                if len(self.papers) > 1
                else "收藏与阅读进度仅保存在本机。",
                "sub",
                wrap=False,
            )
        )
        foot.addStretch()
        foot.addWidget(self.action("合卷", self.accept))
        self.body.addLayout(foot)
        for key, b in (("Left", self.prev), ("Right", self.next)):
            QShortcut(QKeySequence(key), self, activated=b.click)
        self.display()

    def move(self, delta):
        new = self.index + delta
        if 0 <= new < len(self.papers):
            self.index = new
            self.display()
            if self.resume:
                remember(self.log.home, "bookmark", self.row["reading_id"])

    def display(self):
        self.row = self.papers[self.index]
        self.position.setText(f"第 {self.index + 1:,} / {len(self.papers):,} 卷")
        self.prev.setEnabled(self.index > 0)
        self.next.setEnabled(self.index + 1 < len(self.papers))
        self.source.setVisible(self.url("paper_url") is not None)
        self.pdf.setVisible(self.url("pdf_url") is not None)

        def text(key):
            return escape(str(self.row.get(key) or "")).replace("\n", "<br>")

        self.paper.setHtml(
            f'<p style="color:#8a4b28"><b>{text("direction")}</b>　 {text("day")} 收录　·　{text("recommendation")}</p>'
            f'<p style="font-size:16pt;color:#1c3b37"><b>{text("title")}</b></p>'
            f'<p style="color:#71624e">{text("source")}　{text("published_date")}<br>{text("authors")}</p>'
            f'<p style="color:#8b3827"><b>收录依据</b></p><p>{text("reason")}</p>'
            f'<p style="color:#8b3827"><b>论文摘要</b></p><p style="line-height:140%">{text("abstract") or "暂无摘要"}</p>'
        )
        self.paper.verticalScrollBar().setValue(0)
        self.refresh()

    def url(self, key):
        url = QUrl(self.row.get(key) or "")
        return (
            url
            if url.scheme() in ("http", "https") and url.host() and not url.userInfo()
            else None
        )

    def visit(self, key):
        url = self.url(key)
        if url and not QDesktopServices.openUrl(url):
            raise ValueError("未能打开浏览器，请检查系统默认应用。")

    def refresh(self, message=""):
        flags = self.log.flags(self.row)
        self.star.setText("★ 已收藏" if "star" in flags else "☆ 收藏")
        self.read.setText("已读 · 撤销" if "read" in flags else "标为已读")
        n = self.log.progress()["today"]
        self.progress.setText(
            f"今日已阅 {n} 篇  ·  "
            + ("三卷已成" if n >= GOAL else f"还差 {GOAL - n} 篇")
        )
        self.feedback.setText(message)

    def mark(self, field):
        on = field not in self.log.flags(self.row)
        self.log.mark(self.row, field, on)
        note = (
            ("已记入收藏" if on else "已取消收藏")
            if field == "star"
            else ("已盖阅印" if on else "已撤销")
        )
        if field == "read" and on and self.log.progress()["today"] == GOAL:
            note = "今日三卷达成！"
        self.refresh(note)
