"""Playable home. Every landmark opens a real cabinet action."""

from datetime import date

from PySide6.QtCore import QRectF, Qt
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
)

from scripts.research_policy import ROOT

from . import intel_ui
from .court_art import Landscape, Sign
from .folios import Relic
from .holdings import Holdings
from .intel_schedule import scheduled
from .intel_store import topics
from .reading import GOAL, ReadingLog, milestones, preference, remember
from .settings import connect_archive
from .study import Desk, Study
from .widgets import card, label


def quick_start(w):
    if w.data or w.refreshing or not w.ready:
        return
    if w.candidates:
        return connect_archive(w)

    def create():
        if w.cabinet.current()[1]:
            raise ValueError("项目已变更，请重新打开档案。")
        w.cabinet.create(
            "day-library", "收集、整理并阅读公开科研论文。", papers=ROOT / "papers.db"
        )

    w.job(create, lambda _: w.refresh(), "建立本地藏书阁")


class Court(Landscape):
    def __init__(self, w):
        super().__init__(w)
        self.home = w.cabinet.home
        self.motion = preference(self.home, "motion", "1") == "1"
        self.directives = topics(self.home)
        self.active = [t for t in self.directives if t["state"] == "active"]
        self.holdings = Holdings(self.home, w.data.get("papers"))
        self.rows = self.holdings.rows()
        self.day = date.today()
        self.date_text = f"{self.day.year} 年 {self.day.month} 月 {self.day.day} 日    周{'一二三四五六日'[self.day.weekday()]}"
        self.duty = "每日采集已启用" if scheduled(self.home) else "手动采集"
        self.signs = {}
        self.locations = {}
        self.log = ReadingLog(self.home)
        self.progress = self.log.progress()
        self.add_places()
        self.add_controls()
        self.update_message()

    def sign(self, name, text, symbol, hint, action, kind="place"):
        b = Sign(self, text, symbol, hint, action, kind)
        b.setObjectName("court_" + name)
        self.signs[name] = b
        return b

    def add_places(self):
        w = self.w
        for key, title, symbol, hint, fn, x, y, width, height in [
            (
                "edict",
                "下达旨意" if w.data else "初入内阁",
                "orders",
                "说出想关注的研究方向，预览后再下旨。",
                self.edict,
                0.5,
                0.356,
                0.32,
                0.235,
            ),
            (
                "library",
                "藏书阁",
                "knowledge",
                "查阅历年采集的论文、方向收录和我的收藏。",
                w.open_library,
                0.172,
                0.504,
                0.202,
                0.282,
            ),
            (
                "home",
                "首辅值房",
                "home",
                "管理旨意、查看采集结果或安排每日采集。",
                lambda: w.navigate("home"),
                0.82,
                0.466,
                0.245,
                0.19,
            ),
            (
                "reading",
                "阅卷亭",
                "library",
                "翻阅论文摘要。只有手动标为已读才算一卷。",
                self.read,
                0.273,
                0.724,
                0.19,
                0.177,
            ),
            (
                "week",
                "首辅周报",
                "briefings",
                "预览本周收录。每周一可查上周分类奏报。",
                lambda: w.navigate("briefings"),
                0.768,
                0.711,
                0.24,
                0.178,
            ),
        ]:
            self.locations[key] = (x, y, width, height)
            self.sign(
                key, title, symbol, hint, fn, "edict" if key == "edict" else "place"
            )

    def add_controls(self):
        for name, title, symbol, hint, fn in [
            (
                "books",
                f"馆藏  {len(self.rows):,}",
                "knowledge",
                "按日期、研究方向或关键词查找论文。",
                self.w.open_library,
            ),
            (
                "topics",
                f"方向  {len(self.active)}",
                "strategy",
                "查看正在关注的方向，管理历次旨意。",
                lambda: self.w.navigate("home"),
            ),
            (
                "today",
                self.score_text(),
                "library",
                "今日阅卷进度。点击查看已取得的印鉴。",
                self.seals,
            ),
            (
                "help",
                "指引",
                "guide",
                "初入内阁，从这里了解如何收集和阅读论文。",
                self.guide,
            ),
        ]:
            self.sign(name, title, symbol, hint, fn, "metric")
        for name, title, symbol, hint, fn in [
            (
                "quiz",
                "辨文",
                "quiz",
                "试试从摘要认出题名。每日三题，取自真实馆藏。",
                self.quiz,
            ),
            ("seals", "印鉴", "seal", "查看阅读进度与已取得的印鉴。", self.seals),
            (
                "office",
                "政务",
                "home",
                "打开完整政务台，查阅三院、六部、两署。",
                self.w.open_office,
            ),
            ("settings", "设置", "gear", "设置动效、服务商和自动采集。", self.settings),
        ]:
            self.sign(name, title, symbol, hint, fn, "round")
        self.sign("advice", "", "", "", lambda: self.suggestion(), "action")

    def score_text(self):
        n = self.progress["today"]
        return f"今阅  {n}/{GOAL}" if n < GOAL else f"已阅  {n} 篇"

    def update_message(self):
        n = self.progress["today"]
        if not self.w.data:
            self.duty = "首次接续"
            message = "若有旧档，请先接续。新建本地档案不调用模型。"
            action, fn = "入阁", self.edict
        elif self.holdings.notice:
            message = "每日采集库暂时无法读取，已有方向收录仍保留。"
            action, fn = "运行诊断", lambda: self.w.navigate("diagnose")
        elif "首辅采集" in self.w.busy:
            message = "首辅正在按旨意采集。可先阅卷，稍后到值房看结果。"
            action, fn = "去值房", lambda: self.w.navigate("home")
        elif n >= GOAL:
            message = f"今日已阅 {n} 篇，三卷已成。可打开印鉴册，或试试辨文。"
            action, fn = "去辨文", self.quiz
        elif not self.directives:
            message = "陛下，可在正殿下旨，也可先到阅卷亭翻阅馆藏。"
            action, fn = ("去阅卷", self.read) if self.rows else ("去下旨", self.edict)
        elif not self.active:
            message = "当前没有生效的旨意，可在值房恢复或新增方向。"
            action, fn = "去值房", lambda: self.w.navigate("home")
        elif not self.holdings.private:
            message = "所关注的方向尚无收录。可查采集记录或调整旨意。"
            action, fn = "看记录", lambda: self.w.navigate("home")
        else:
            new = sum(
                row["day"] == self.day.isoformat() for row in self.holdings.private
            )
            message = f"按旨意今日新收 {new} 篇。阅卷亭已将方向论文排在前面。"
            action, fn = "去阅卷", self.read
        self.message, self.suggestion = message, fn
        self.signs["advice"].setText(action)
        self.signs["today"].setText(self.score_text())
        self.update()

    def arrange(self, w, h, s):
        for key, (x, y, width, height) in self.locations.items():
            bw = max(170 * s, width * self.map.width())
            bh = max(75 * s, height * self.map.height())
            center = self.map.left() + self.map.width() * x
            bottom = min(h - 130 * s, self.map.top() + self.map.height() * y)
            bh = min(bh, bottom - 68 * s)
            self.signs[key].setGeometry(
                round(center - bw / 2), round(bottom - bh), round(bw), round(bh)
            )
        right = w - 18 * s
        for name, width in [
            ("help", 88),
            ("today", 127),
            ("topics", 107),
            ("books", 135),
        ]:
            right -= (width + 5) * s
            self.signs[name].setGeometry(
                round(right), round(17 * s), round(width * s), round(45 * s)
            )
        right = w - 18 * s
        for name in ("settings", "office", "seals", "quiz"):
            right -= 74 * s
            self.signs[name].setGeometry(
                round(right), round(h - 96 * s), round(69 * s), round(69 * s)
            )
        self.speech = QRectF(
            106 * s, h - 122 * s, min(643 * s, right - 116 * s), 105 * s
        )
        self.signs["advice"].setGeometry(
            round(self.speech.right() - 128 * s),
            round(h - 84 * s),
            round(118 * s),
            round(52 * s),
        )

    def refresh_marks(self):
        self.log = ReadingLog(self.home)
        self.progress = self.log.progress()
        self.update_message()

    def read(self):
        if not self.rows:
            return self.edict() if not self.w.data else self.w.open_library()
        Desk(self.w, self.rows, resume=True).exec()
        self.refresh_marks()

    def quiz(self):
        from .quiz import Challenge

        if not self.rows:
            return self.read()
        Challenge(self.w, self.rows).exec()
        self.refresh_marks()

    def edict(self):
        if self.w.data:
            return intel_ui.edit(self.w)
        d = Study(self.w, "初入内阁", (810, 500))
        d.heading("home")
        d.body.addWidget(
            label("此前用过科研内阁，请接续原档案，以保留论文、研究记忆和累计预算。")
        )
        d.body.addWidget(
            d.action("接续已有档案", lambda: d.done(2), bool(self.w.candidates))
        )
        if not self.w.candidates:
            d.body.addWidget(
                label(
                    "首次使用可直接建立本地藏书阁，使用随包公开目录。默认预算为零，随时可以下达旨意。"
                )
            )
            d.body.addWidget(d.action("建阁并使用公开论文库", d.accept, True))
        d.body.addWidget(d.action("稍后再说", d.reject))
        result = d.exec()
        if result == 2:
            connect_archive(self.w)
        elif result == 1:
            quick_start(self.w)

    def guide(self):
        d = Study(self.w, "入阁指引", (920, 615))
        d.heading("briefings")
        for index, (name, hint, fn) in enumerate(
            [
                (
                    "下达旨意" if self.w.data else "初入内阁",
                    "用一句话指定方向，确认首辅拟定的检索范围。首次使用先建阁或接续旧档。",
                    self.edict,
                ),
                (
                    "首辅值房",
                    "查看采集进度，修改或暂停旨意。自动采集需要单独开启。",
                    lambda: self.w.navigate("home"),
                ),
                (
                    "藏书阁",
                    "历史馆藏也能查。双击任一篇可看摘要、收藏或标记已读。",
                    self.w.open_library,
                ),
                (
                    "阅卷亭",
                    "每天可选读三卷。方向键翻篇，辨文可练习根据摘要判断题名。",
                    self.read,
                ),
                (
                    "首辅周报",
                    "随时预览本周进展，每周一查上周按方向汇总的收录。",
                    lambda: self.w.navigate("briefings"),
                ),
            ]
        ):
            d.menu_row(
                ("orders", "home", "library", "knowledge", "briefings")[index],
                hint,
                d.action(name, lambda fn=fn: (d.accept(), fn())),
            )
        d.body.addWidget(
            label(
                "点击建筑或匾额进入。按 Esc 合卷或返回庭院。政务台保留原有部门入口。",
                "sub",
            )
        )
        d.body.addWidget(d.action("回到庭院", d.reject, True))
        d.exec()

    def settings(self):
        d = Study(self.w, "内阁设置", (820, 540))
        d.heading("home")

        def toggle():
            remember(self.home, "motion", "0" if self.motion else "1")
            self.motion = not self.motion
            if self.motion:
                self.frame.start()
            else:
                self.frame.stop()
            self.update()
            d.accept()

        d.menu_row(
            "court",
            "庭院落花与湖面波光。关闭后保留静态景色。",
            d.action("关闭落花动效" if self.motion else "开启落花动效", toggle),
        )
        if self.w.data:
            d.menu_row(
                "execute",
                "按旨意整理馆藏，周一提醒查看周报。",
                d.action(
                    "暂停自动采集" if scheduled(self.home) else "启用自动采集",
                    lambda: (d.accept(), intel_ui.schedule(self.w)),
                ),
            )
            d.menu_row(
                "engineering",
                "管理云端模型、密钥与连接测试。",
                d.action(
                    "服务商与 API 设置",
                    lambda: (d.accept(), self.w.navigate("engineering")),
                ),
            )
        d.menu_row(
            "home",
            "进入部门列表，查看预算、档案与运行诊断。",
            d.action("政务台与部门列表", lambda: (d.accept(), self.w.open_office())),
        )
        d.body.addWidget(
            label("日常采集不自动调用付费模型。阅卷、辨文与印鉴只在本机运行。", "sub")
        )
        d.body.addWidget(d.action("返回", d.reject, True))
        d.exec()

    def seals(self):
        d = Study(self.w, "印鉴册", (900, 650))
        p = self.progress
        d.heading("briefings")
        d.body.addWidget(
            label(
                f"累计阅卷 {p['total']} 篇　·　收藏 {p['star']} 篇　·　今日已阅 {p['today']} 篇",
                "accent",
            )
        )
        grid = QGridLayout()
        for i, (title, detail, n, target) in enumerate(
            milestones(p, len(self.directives), len(self.holdings.private))
        ):
            case, box = card()
            box.setContentsMargins(5, 7, 5, 6)
            box.setSpacing(3)
            box.addWidget(Relic(i, n >= target), 1)
            seal = label(title, "heading", wrap=False)
            seal.setAlignment(Qt.AlignCenter)
            seal.setStyleSheet(
                "font:bold 15pt KaiTi;border:3px double #fff2c9;background:#a43521;color:#fff1cd;padding:2px 10px;border-radius:4px;"
                if n >= target
                else "font:bold 15pt KaiTi;color:#6c5835;padding:5px;"
            )
            box.addWidget(seal, 0, Qt.AlignCenter)
            desc = label(
                detail + "   " + ("已获得" if n >= target else f"{n}/{target}"), "sub"
            )
            desc.setAlignment(Qt.AlignCenter)
            box.addWidget(desc)
            grid.addWidget(case, i // 3, i % 3)
        d.body.addLayout(grid, 1)
        d.body.addWidget(
            label(
                "印鉴随真实记录点亮。每天首次标记的论文计入当日进度，撤销标记将重算。",
                "sub",
            )
        )
        bottom = QHBoxLayout()
        bottom.addWidget(d.action("我的收藏", lambda: d.done(2)))
        bottom.addWidget(d.action("前往阅卷亭", d.accept, True))
        bottom.addWidget(d.action("回到庭院", d.reject))
        d.body.addLayout(bottom)
        result = d.exec()
        if result == 2:
            self.w.open_library(mark="star")
        elif result == 1:
            self.read()
