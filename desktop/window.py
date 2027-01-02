"""Native Windows research cabinet. Network, archive and research operations run off the UI thread."""

import base64
import json
import os
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from scripts.research_policy import ROOT

from .archive import daily, discover, snapshot
from .folios import NAV, PAPER
from .icons import nav_icon
from .model import selected_provider
from .pages import GROUPS, NAMES, page, readable
from .probes import TITLES, describe, display_endpoint
from .services import Services
from .settings import choose, login_setting, require
from .widgets import button, label, stylesheet, table


class Replies(QObject):
    returned = Signal(object, object, object, object)


class Window(QMainWindow):
    def __init__(self, cabinet, isolated=False):
        super().__init__()
        self.cabinet = cabinet
        self.services = Services(cabinet)
        self.isolated = isolated
        self.setWindowTitle("科研内阁")
        self.resize(1260, 830)
        self.setMinimumSize(800, 560)
        self.setWindowIcon(QIcon(str(Path(__file__).parent / "assets/cabinet.ico")))
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(4)
        self.signals = Replies(self)
        self.signals.returned.connect(self.finish, Qt.QueuedConnection)
        self.current = "court"
        self.office = False
        self.data = {}
        self.info = snapshot({})
        self.orders = []
        self.journal = []
        self.candidates = []
        self.problems = []
        self.model_label = "尚未配置云端服务商"
        self.remote_status = "本机尚未检查远程检查点和托管权限。"
        self.refreshing = False
        self.busy = set()
        self.generation = 0
        self.ready = False
        self.intel_focus = None
        self.library_mark = None
        self.intel_checked = 0
        self.intel_stamp = None
        self.last_refresh = 0
        shell = QWidget()
        root = QHBoxLayout(shell)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.setCentralWidget(shell)
        side = QFrame()
        self.sidebar = side
        side.setObjectName("sidebar")
        side.setFixedWidth(186)
        root.addWidget(side)
        rail = QVBoxLayout(side)
        rail.setContentsMargins(12, 22, 12, 14)
        rail.setSpacing(8)
        brand = QHBoxLayout()
        from PySide6.QtWidgets import QLabel

        mark = QLabel()
        mark.setPixmap(self.windowIcon().pixmap(27, 27))
        brand.addWidget(mark)
        brand.addWidget(label("科研内阁", "brand", wrap=False))
        brand.addStretch()
        rail.addLayout(brand)
        rail.addWidget(label("私人科研情报", "sideFoot"))
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        rail.addWidget(sc, 1)
        menu = QWidget()
        menu.setObjectName("navBody")
        nav = QVBoxLayout(menu)
        nav.setContentsMargins(0, 9, 0, 0)
        nav.setSpacing(2)
        sc.setWidget(menu)
        self.navigation = {}
        for group, items in GROUPS.items():
            nav.addWidget(label(group, "sideGroup"))
            for key, name in items:
                action = (
                    self.open_library
                    if key == "library"
                    else lambda k=key: self.navigate(k)
                )
                b = button(name, action)
                b.setProperty("nav", "true")

                b.setIcon(nav_icon(key))
                b.setCheckable(True)
                self.navigation[key] = b
                nav.addWidget(b)
        nav.addStretch()
        rail.addWidget(label("Day 2.2  /  书房版", "sideFoot"))
        body = QWidget()
        body.setObjectName("canvas")
        right = QVBoxLayout(body)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        root.addWidget(body, 1)
        top = QFrame()
        self.header = top
        top.setObjectName("top")
        top.setStyleSheet(NAV)
        hdr = QHBoxLayout(top)
        hdr.setContentsMargins(15, 9, 15, 9)
        back = button("返回庭院", lambda: self.navigate("court"), True)
        back.setIcon(nav_icon("court", "#ffe3ae"))
        hdr.addWidget(back)
        self.rooms = {}
        for key, name in (
            ("home", "首辅值房"),
            ("library", "藏书阁"),
            ("briefings", "首辅周报"),
        ):
            entry = button(
                name,
                self.open_library
                if key == "library"
                else lambda k=key: self.navigate(k),
            )
            entry.setObjectName("room_" + key)
            entry.setIcon(nav_icon(key, "#f0d397"))
            entry.setCheckable(True)
            hdr.addWidget(entry)
            self.rooms[key] = entry
        self.office_button = button("政务台", self.open_office)
        hdr.addWidget(self.office_button)
        self.crumb = label("", wrap=False)
        hdr.addWidget(self.crumb)
        hdr.addStretch()
        self.status_label = label("载入档案", "sub", wrap=False)
        self.status_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.status_label.setMinimumWidth(0)
        hdr.addWidget(self.status_label, 1)
        hdr.addWidget(button("运行诊断", lambda: self.navigate("diagnose")))
        right.addWidget(top)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        right.addWidget(self.scroll, 1)
        self.setStyleSheet(stylesheet())
        QShortcut(
            QKeySequence("Esc"),
            self,
            activated=lambda: (
                self.navigate("court") if self.current != "court" else None
            ),
        )
        self.navigate("court")
        self.refresh(first=True)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.pulse)
        self.timer.start(1600)

    def detail(self, title, value):
        d = QDialog(self)
        d.setWindowTitle(title)
        d.resize(800, 550)
        col = QVBoxLayout(d)
        col.addWidget(label(title, "heading"))
        view = QPlainTextEdit()
        view.setReadOnly(True)
        view.setPlainText(readable(value))
        col.addWidget(view)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(d.reject)
        col.addWidget(close)
        d.exec()

    def guard(self, fn):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001 -- Qt event callbacks must return to the event loop
            self.error(e)

    def error(self, e):
        QMessageBox.warning(self, "办理提示", str(e)[:1200] or type(e).__name__)

    def job(self, work, done, title, token=None):
        if title in self.busy:
            return
        self.busy.add(title)
        self.status_label.setText(title + "…")

        def run():
            try:
                value, err = work(), None
            except Exception as exc:  # noqa: BLE001 -- deliver background failures to the owning window
                value, err = None, exc
            self.signals.returned.emit(done, value, err, (title, token))

        self.pool.start(run)

    def finish(self, done, value, err, marker):
        # Keep a modal reader or directive editor attached to its original page.
        if QApplication.activeModalWidget():
            QTimer.singleShot(150, self, lambda: self.finish(done, value, err, marker))
            return
        title, token = marker
        self.busy.discard(title)
        if token and self.current != token:
            return
        self.status_label.setText(
            self.data.get("config", {}).get("project", "尚未接续")
            + "  ·  "
            + self.services.status
        )
        if err:
            if title == "读取工作台":
                self.refreshing = False
            if title == "自动整理藏书":
                self.status_label.setText("自动采集中断，等待下次调度")
                return
            return self.error(err)
        self.guard(lambda: done(value))

    def refresh(self, first=False):
        if self.refreshing:
            return
        self.refreshing = True

        def gather():
            _, d = self.cabinet.current()
            candidates = (
                discover() if first and not d and not self.isolated else self.candidates
            )
            if first and not d and len(candidates) == 1:
                r = candidates[0]
                self.cabinet.bind(
                    *(
                        r[k]
                        for k in ("config", "state", "papers", "reports", "credential")
                    )
                )
                _, d = self.cabinet.current()
            try:
                info = snapshot(d)
                problems = self.services.diagnostics(d, info)
            except (sqlite3.Error, OSError, ValueError, KeyError, TypeError) as e:
                info = snapshot({})
                problems = [("数据库或配置校验失败", str(e), "engineering", True)]
            name = "尚未配置云端凭据"
            if d.get("credential"):
                try:
                    config = selected_provider(d)
                    name = f"{config.model}  ·  {display_endpoint(config.endpoint, config.api_key)}"
                except (KeyError, OSError, ValueError):
                    name = "云端配置不可用，需重新选择受保护配置"
            return (
                d,
                info,
                problems,
                candidates,
                name,
                self.cabinet.rows("orders"),
                self.cabinet.rows("journal"),
            )

        def apply(res):
            (
                self.data,
                self.info,
                self.problems,
                self.candidates,
                self.model_label,
                self.orders,
                self.journal,
            ) = res
            self.refreshing = False
            self.ready = True
            self.last_refresh = time.monotonic()
            pref = self.data.get("prefs", {})
            self.setStyleSheet(
                stylesheet(pref.get("font_size", 10), pref.get("theme", "宣纸"))
            )
            self.navigate(self.current)
            if first and not self.data and len(self.candidates) > 1:
                from .settings import connect_archive

                self.defer(lambda: connect_archive(self), "court")

        self.job(gather, apply, "读取工作台")

    def open_library(self, topic=None, *, mark=None):
        self.intel_focus = topic
        self.library_mark = mark
        self.navigate("library")

    def open_office(self):
        self.office = True
        self.navigate("home")

    def navigate(self, key):
        self.current = key
        self.generation += 1
        courtyard = key == "court"
        if courtyard:
            self.office = False
        elif key not in ("home", "briefings", "library"):
            self.office = True
        self.sidebar.setVisible(self.office)
        self.office_button.setVisible(not self.office)
        self.crumb.setVisible(self.office)
        for k, entry in self.rooms.items():
            entry.setVisible(not self.office)
            entry.setChecked(k == key)
        self.header.setVisible(not courtyard)
        for k, b in self.navigation.items():
            b.setChecked(k == key)
        group = next(g for g, items in GROUPS.items() if (key, NAMES[key]) in items)
        self.crumb.setText("科研内阁   /   " + group + "   /   " + NAMES[key])
        self.status_label.setText(
            self.data.get("config", {}).get("project", "尚未接续")
            + "  ·  "
            + self.services.status
        )
        if courtyard:
            if not self.ready:
                self.scroll.setWidget(label("正在打开科研档案…"))
            else:
                from .court import Court

                try:
                    self.scroll.setWidget(Court(self))
                except (OSError, sqlite3.Error, ValueError) as exc:
                    self.navigate("diagnose")
                    self.error(exc)
            return
        if not self.office:
            from .study import Room

            canvas = Room(self)
            col = canvas.body
        else:
            canvas = QWidget()
            canvas.setObjectName("canvas")
            canvas.setStyleSheet(PAPER)
            col = QVBoxLayout(canvas)
            col.setContentsMargins(23, 20, 23, 22)
            col.setSpacing(13)
        self.scroll.setWidget(canvas)
        page(self, key, col)
        self.scroll.verticalScrollBar().setValue(0)

    def defer(self, fn, key):
        g = self.generation
        QTimer.singleShot(
            0,
            lambda: (
                self.guard(fn) if self.current == key and self.generation == g else None
            ),
        )

    def pulse(self):
        if QApplication.activeModalWidget():
            return
        if self.current == "court" and self.ready and not self.busy:
            from datetime import date

            if getattr(self.scroll.widget(), "day", None) != date.today():
                self.navigate("court")
        previous = self.services.status
        self.services.poll()
        if (
            self.services.status != previous
            or self.services.child
            and time.monotonic() - self.last_refresh > 12
        ):
            self.refresh()
        if self.isolated or not self.ready or self.refreshing or self.busy:
            return
        if self.data and time.monotonic() - self.intel_checked > 60:
            self.intel_checked = time.monotonic()
            from .intel_schedule import tick

            tick(self)

    def save(self, rev, new, title):
        order = self.cabinet.propose(rev, new, title)
        if order is not None:
            self.current = "orders"
            self.refresh()
        else:
            if not self.isolated:
                login_setting(self.cabinet)
            self.refresh()

    def decide(self, n, a):
        if (
            a == "准奏"
            and QMessageBox.question(
                self,
                "确认授权",
                "按该奏报所列变更授予预算、权限或运行设置？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        self.cabinet.decide(n, a)
        if a == "准奏" and not self.isolated:
            login_setting(self.cabinet)
        self.refresh()

    def start_cycle(self):
        if any(p[3] for p in self.problems) or not self.data:
            return self.navigate("diagnose")
        (self.cabinet.home / "pause.request").unlink(missing_ok=True)
        self.job(self.services.start, lambda _: self.refresh(), "启动科研")

    def pause(self):
        self.services.stop()
        self.refresh()

    def connection(self, kind="catalog"):
        require(self)
        version, data = self.cabinet.current()
        operation = None
        if kind == "inference":
            config = selected_provider(data)
            endpoint = display_endpoint(config.endpoint, config.api_key)
            answer = QMessageBox.question(
                self,
                "确认一次真实推理",
                f"{config.model} · {endpoint}\n只发送公开 JSON 回显指令。正式账本预扣 1 次请求及 2,048 输出 Token。"
                "失败也计账，本次不重试。现在发送？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            operation = uuid.uuid4().hex

        def results(receipt):
            self.refresh()
            self.detail(TITLES[kind], describe(receipt))

        self.job(
            lambda: self.services.probe(
                version,
                data,
                kind,
                confirmed=operation is not None,
                operation=operation,
            ),
            results,
            TITLES[kind],
        )

    def hosted(self):
        repo = self.data.get("prefs", {}).get("remote_repo", "z196013/day")
        options = {
            "查看托管运行": "actions/workflows/research-program.yml",
            "配置仓库变量": "settings/variables/actions",
            "配置托管密钥": "settings/secrets/actions",
            "查看部署及恢复手册": "blob/main/docs/research-program.md",
        }
        choice = choose(self, "GitHub 托管 · 需登录仓库并有相应权限", list(options))
        if choice:
            QDesktopServices.openUrl(
                QUrl(f"https://github.com/{repo}/{options[choice]}")
            )

    def remote(self):
        repo = self.data.get("prefs", {}).get("remote_repo", "z196013/day")

        def check():
            base = f"https://api.github.com/repos/{repo}"

            def get(url):
                req = urllib.request.Request(
                    url, headers={"User-Agent": "day-desktop-cabinet"}
                )
                with urllib.request.urlopen(req, timeout=8) as r:
                    return json.loads(r.read(1000000))

            accessible = False
            try:
                get(base)
                accessible = True
                entries = get(base + "/contents?ref=research-state")
                found = any(
                    r.get("name") in ("state.manifest", "state.enc") for r in entries
                )
                return (
                    "发现远程加密检查点入口，解密完整性需恢复时验证。"
                    if found
                    else "该远程分支缺少检查点文件。"
                ) + " 调度授权需在仓库变量中核对。"
            except urllib.error.HTTPError as e:
                if accessible and e.code == 404:
                    return "仓库可读，未找到 research-state 分支或检查点入口。请先恢复完整加密状态，再配置托管运行。"
                return f"GitHub 返回 HTTP {e.code}。未能确认检查点，请核查仓库权限、research-state 分支和检查点文件。"

        def done(s):
            self.remote_status = s
            self.navigate("diagnose")

        self.job(check, done, "核查远程检查点")

    def manual(self):
        self.detail(
            "使用手册", (ROOT / "docs/desktop/guide.md").read_text(encoding="utf-8")
        )

    def roadmap(self):
        self.detail("发展路线", (ROOT / "ROADMAP.md").read_text(encoding="utf-8"))

    def decisions(self):
        self.detail("历次制度决议", (ROOT / "DECISIONS.md").read_text(encoding="utf-8"))

    def report(self, record):
        from scripts.research_reports import report_text

        try:
            body = report_text(record)
        except (KeyError, TypeError, ValueError):
            body = (
                "本份历史档案采用早期记录格式。以下为当时已保存的调查内容。\n\n"
                + readable(
                    {
                        k: record[k]
                        for k in (
                            "project",
                            "goal",
                            "mode",
                            "issue",
                            "issues",
                            "stop",
                            "warnings",
                            "evidence",
                            "proposal",
                            "metrics",
                        )
                        if k in record
                    }
                )
            )
        self.detail("科研报告", body)

    def archived_reports(self):
        require(self)
        from .archive import reports

        d = self.data

        def pick(rows):
            options = {f"{i}  ·  {mode}": i for i, mode in rows}
            value = choose(self, "历次研究报告", list(options))
            if value:
                self.job(
                    lambda: reports(d, options[value]), self.report, "读取科研报告"
                )

        self.job(lambda: reports(d), pick, "查找科研报告")

    def make_key(self):
        self.detail("请单独安全保存新密钥", base64.b64encode(os.urandom(32)).decode())

    def evaluate(self):
        require(self)
        from scripts.research_evaluation import evaluate

        self.job(
            lambda: evaluate(Path(self.data["state"]), Path(self.data["config_file"])),
            lambda x: self.detail("独立评价", x),
            "评价科研档案",
        )

    def paper_results(self, holder, rs):
        from shiboken6 import isValid

        if not isValid(holder):
            return
        while holder.count():
            item = holder.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        if not rs:
            return holder.addWidget(label("未找到匹配文献。", "sub"))
        holder.addWidget(
            table(
                ["论文题名", "评级", "分数", "来源"],
                [
                    [r["title"], r["recommendation"], r["score"], r["source"]]
                    for r in rs
                ],
                lambda i: self.paper(rs[i]),
            )
        )

    def paper(self, r):
        if "reading_id" in r:
            from .study import Desk

            Desk(self, [r]).exec()
            return
        d = QDialog(self)
        d.setWindowTitle("文献案卷")
        d.resize(820, 540)
        c = QVBoxLayout(d)
        c.addWidget(label(r["title"], "cardTitle"))
        c.addWidget(
            label(
                f"{r['source']}  /  {r['published_date']}  /  {r['recommendation']}  /  {r['authors']}",
                "sub",
            )
        )
        v = QPlainTextEdit()
        v.setReadOnly(True)
        v.setPlainText(
            (("收录理由\n" + r["reason"] + "\n\n") if r.get("reason") else "")
            + (r["abstract"] or "暂无摘要")
        )
        c.addWidget(v)
        for key, title in (("paper_url", "原文入口"), ("pdf_url", "查看公开全文")):
            url = QUrl(r[key] or "")
            if url.scheme() in ("https", "http") and url.host() and not url.userInfo():
                c.addWidget(button(title, lambda u=url: QDesktopServices.openUrl(u)))
        d.exec()

    def dailies(self):
        require(self)
        path = self.data["papers"]

        def pick(rows):
            options = {
                f"{r['run_date']} · 新收 {r['new_papers']} · 第 {r['id']} 期": r["id"]
                for r in rows
            }
            choice = choose(self, "采集日报", list(options))
            if choice:
                self.job(
                    lambda: daily(path, options[choice]),
                    lambda v: self.detail(
                        "每日采集文献",
                        "\n\n".join(
                            f"{r['recommendation']}  /  {r['score']}  {r['title']}\n{r['abstract'] or ''}"
                            for r in v
                        )
                        or "本期无收录。",
                    ),
                    "读取日报",
                )

        self.job(lambda: daily(path), pick, "查询日报")

    def closeEvent(self, event):
        if self.services.child or "启动科研" in self.busy or "自动启动" in self.busy:
            self.pause()
            self.status_label.setText("已申请暂停，待在途操作返回后可关闭")
            event.ignore()
            return
        if self.busy:
            event.ignore()
            self.status_label.setText("后台操作正在结束，请稍后关闭")
            return
        event.accept()
