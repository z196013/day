"""Native Day 2 workspaces. The user approves a strategy before its first dispatch."""

import json
import sqlite3
from datetime import date

from PySide6.QtWidgets import (
    QComboBox,
    QDialogButtonBox,
    QMessageBox,
)

from . import intel_schedule
from .cloud_actions import request_action
from .folios import PAPER, Banner, counsel, totals
from .intel_store import STATES, library, save, topics
from .intel_strategy import local_plan
from .model import selected_provider
from .widgets import Form, bar, button, card, label


def summary(plan):
    parts = ["主领域　" + " / ".join(plan["roots"])]
    if plan["focus"]:
        parts.append(
            ("必须涉及其一　" if plan["strict"] else "优先关注　")
            + " / ".join(plan["focus"])
        )
    if plan["exclude"]:
        parts.append("排除　" + " / ".join(plan["exclude"]))
    if plan["year"]:
        parts.append(f"发表年份　{plan['year']}")
    if plan["transfer"]:
        parts.append("兼查相邻领域，跨领域线索单独标明。")
    return "\n".join(parts)


def change(w, item, state):
    if (
        state == "revoked"
        and QMessageBox.question(
            w,
            "撤销旨意",
            "停止这一方向的后续采集？历史旨意、论文和周报将保留，可随时查阅。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        != QMessageBox.Yes
    ):
        return
    save(
        w.cabinet.home,
        item["title"],
        item["instruction"],
        json.loads(item["plan"]),
        item["online"],
        previous=item,
        state=state,
    )
    w.navigate("home")
    if state == "active":
        gather(w)


def gather(w):
    if not any(t["state"] == "active" for t in topics(w.cabinet.home)):
        raise ValueError("请先发布或恢复一个研究方向。")

    def done(result):
        if w.current in ("court", "home", "library", "briefings"):
            w.navigate(w.current)
        w.status_label.setText(
            f"今日新收 {result['added']} 篇 · {result['partial']} 个方向来源不完整"
        )

    w.job(lambda: intel_schedule.launch(w.cabinet.home), done, "首辅采集")


def edit(w, item=None):
    version, data = w.cabinet.current()

    def sheet(title, intro):
        dialog = Form(w, title, intro, heading=Banner("home", title, compact=True))
        dialog.resize(min(720, w.width() - 40), min(610, w.height() - 46))
        dialog.setStyleSheet(PAPER)
        dialog.layout().setSpacing(12)
        dialog.form.setContentsMargins(3, 4, 5, 8)
        dialog.form.setHorizontalSpacing(18)
        return dialog

    def decorate(dialog, action):
        box = dialog.findChild(QDialogButtonBox)
        ok = box.button(QDialogButtonBox.Ok)
        ok.setText(action)
        ok.setDefault(True)

    form = sheet(
        "修改旨意" if item else "下达旨意",
        "每道旨意管理一个方向。用自然语言描述关注范围、重点方法和年份。",
    )
    decorate(form, "预览采集策略")
    instruction_edit = form.field(
        "instruction", "旨意", item["instruction"] if item else "", "long"
    )
    instruction_edit.setMinimumHeight(120)
    instruction_edit.setMaximumHeight(205)
    instruction_edit.setFocus()
    counter = label("", "sub", wrap=False)

    def count_words():
        n = len(instruction_edit.toPlainText().strip())
        counter.setText(f"{n:,} / 1,500 字" + ("　请精简后再预览" if n > 1500 else ""))
        counter.setStyleSheet("color:#ad321e;" if n > 1500 else "")

    instruction_edit.textChanged.connect(count_words)
    count_words()
    form.form.addRow("", counter)
    instruction_edit.setPlaceholderText("例如，关注图像复原，尤其是数据增强方法。")
    if not item:

        def example(text):
            if not instruction_edit.toPlainText().strip():
                instruction_edit.setPlainText("关注" + text)
            else:
                instruction_edit.appendPlainText(text)
            instruction_edit.setFocus()

        form.form.addRow(
            "点选示例",
            bar(
                *[
                    button(term, lambda t=term: example(t))
                    for term in ("图像复原", "水下图像增强", "长期记忆")
                ]
            ),
        )
    form.field("title", "方向名", item["title"] if item else "").setPlaceholderText(
        "留空由首辅拟定"
    )
    form.field(
        "mode", "解读方式", "本地解读", "choice", ["本地解读", "云端解读（单次计费）"]
    )
    mode = form.findChild(QComboBox, "field_mode")
    mode.currentIndexChanged.connect(
        lambda i: decorate(form, "确认云端解读…" if i else "预览采集策略")
    )
    hint = label("在本机拟定采集范围。预览后可再确认是否检索公开文献源。", "sub")
    mode.currentIndexChanged.connect(
        lambda i: hint.setText(
            "确认后会将旨意发给当前服务商，预扣 1 次请求和 2,048 输出 Token。"
            if i
            else "在本机拟定采集范围。预览后可再确认是否检索公开文献源。"
        )
    )
    form.form.addRow(hint)
    while True:
        fields = form.values()
        if fields is None:
            return
        instruction = fields["instruction"].strip()
        if not 1 <= len(instruction) <= 1500:
            w.error("请填写 1–1500 字旨意")
            continue

        def review(title, plan, fields=fields, instruction=instruction):
            confirm = sheet("首辅拟定的采集策略", summary(plan))
            decorate(confirm, "保存修改" if item else "确认下旨并采集")
            confirm.field("name", "方向名称", fields["title"].strip() or title)
            confirm.field(
                "online", "同时检索公开文献源", bool(item and item["online"]), "bool"
            )
            confirm.form.addRow(
                label(
                    "勾选后，arXiv 和 Crossref 会收到上列学术词组的组合与年份。未勾选时只筛选本机论文库。日常运行不调用付费模型。",
                    "sub",
                )
            )
            confirm.field(
                "strict", "必须涉及重点方法之一", plan["strict"], "bool"
            ).setEnabled(bool(plan["focus"]))
            confirm.field(
                "transfer", "允许跨领域线索", plan["transfer"], "bool"
            ).setEnabled(len(plan["focus"]) >= 2)
            while True:
                values = confirm.values()
                if values is None:
                    return
                plan.update(strict=values["strict"], transfer=values["transfer"])
                try:
                    save(
                        w.cabinet.home,
                        values["name"],
                        instruction,
                        plan,
                        values["online"],
                        previous=item,
                    )
                except sqlite3.IntegrityError:
                    w.error("该名称已存在，请为这个方向指定其他名称。")
                    continue
                break
            w.navigate("home")
            if item is None or item["state"] == "active":
                gather(w)

        if fields["mode"] == "本地解读":
            try:
                title, plan = local_plan(instruction)
            except ValueError as exc:
                w.error(exc)
                continue
            review(title, plan)
        else:
            provider = selected_provider(data)
            if (
                QMessageBox.question(
                    w,
                    "确认单次云端解读",
                    f"将这道旨意发送给当前模型 {provider.model}，请确认内容可对该服务商公开。预扣 1 次请求和 2,048 输出 Token，失败计账，不重试。继续？",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                != QMessageBox.Yes
            ):
                continue
            w.job(
                lambda text=instruction: request_action(
                    w.cabinet, version, "interpret", confirmed=True, instruction=text
                ),
                lambda r: review(r["title"], r["plan"]),
                "首辅解读",
            )
        return


def inspect(w, item):
    with library(w.cabinet.home) as db:
        versions = db.execute(
            "SELECT * FROM revisions WHERE topic=? ORDER BY revision DESC",
            (item["id"],),
        ).fetchall()
        runs = db.execute(
            "SELECT * FROM collections WHERE topic=? ORDER BY day DESC,revision DESC LIMIT 45",
            (item["id"],),
        ).fetchall()
    lines = ["历次旨意"]
    for v in versions:
        lines.extend(
            [
                f"第 {v['revision']} 版 · {STATES[v['state']]} · {v['updated']} · {v['title']}",
                v["instruction"],
                summary(json.loads(v["plan"])),
                "联网检索" if v["online"] else "仅本地",
                "",
            ]
        )
    lines.append("近期采集记录")
    for run in runs:
        status = {
            "done": "完成",
            "partial": "来源不完整",
            "running": "执行中",
            "superseded": "旨意已变更",
        }.get(run["state"], run["state"])
        lines.append(
            f"{run['day']} · 第 {run['revision']} 版 · {status} · 新收 {run['added']} 篇"
        )
        for a in json.loads(run["trace"]):
            outcome = {
                "ok": f"返回 {a['seen']} 篇，收录 {a['new']} 篇",
                "error": "来源失败",
                "limited": "受限",
            }[a["state"]]
            lines.append(
                f"  {a['source']}  {' + '.join(a['terms'])}  /  {outcome}  /  {a['reason']}"
            )
    w.detail("旨意与采集记录", "\n".join(lines))


def schedule(w):
    now = intel_schedule.scheduled(w.cabinet.home)
    if (
        QMessageBox.question(
            w,
            "后台采集",
            "暂停自动整理和周一提醒？"
            if now
            else "设置当前 Windows 账户登录时及每天 09:00、15:30、20:30 检查。按方向采集一次，补收新目录和失败来源。每周一呈报。继续？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        != QMessageBox.Yes
    ):
        return
    w.job(
        lambda: intel_schedule.configure(w.cabinet.home, not now),
        lambda _: w.navigate("home"),
        "更新自动采集",
    )


def overview(w, layout, items):
    home = w.cabinet.home
    today = date.today().isoformat()
    automatic = intel_schedule.scheduled(home)
    with library(home) as db:
        count = db.execute("SELECT count(*) FROM articles").fetchone()[0]
        new = db.execute(
            "SELECT count(DISTINCT article) FROM shelf WHERE day=?", (today,)
        ).fetchone()[0]
        last = {
            row["topic"]: dict(row)
            for row in db.execute("SELECT * FROM collections ORDER BY day,revision")
        }
        week = db.execute(
            "SELECT max(monday) FROM weeks WHERE sections<>'{}'"
        ).fetchone()[0]
    active = sum(t["state"] == "active" for t in items)
    layout.addWidget(
        Banner(
            "home",
            "首辅值房",
            today + "    ·    " + ("每日自动采集" if automatic else "手动采集"),
        )
    )
    layout.addWidget(
        totals(
            [
                ("strategy", "关注方向", active),
                ("orders", "今日按旨意新收", new),
                ("library", "按旨意收录", count),
                ("knowledge", "每日采集库", w.info["papers"]),
            ]
        )
    )
    dispatch = button("立即采集", lambda: w.guard(lambda: gather(w)))
    dispatch.setEnabled(active > 0)
    dispatch.setToolTip("按当前有效旨意采集" if active else "请先下达或恢复一道旨意")
    actions = bar(
        button("下达旨意", lambda: w.guard(lambda: edit(w)), True),
        dispatch,
        button("查阅藏书", w.open_library),
        button("首辅周报", lambda: w.navigate("briefings")),
    )
    layout.addWidget(actions)
    if not items:
        layout.addWidget(
            counsel(
                "首辅候旨",
                "陛下，请写下一句想追踪的研究问题。臣先拟出采集范围，待您审定后再收录。\n未下旨也可查阅每日采集库中的历次馆藏。",
            )
        )
    frame, c = card("每日采集", "已启用" if automatic else "手动")
    c.addWidget(
        label(
            ("每天检查，周一呈报" if automatic else "启用后可在关闭窗口时继续采集")
            + (f"　·　最近周报 {week}" if week else "")
            + "　·　按旨意筛选，不自动调用模型",
            "sub",
        )
    )
    c.addWidget(
        bar(
            button(
                "暂停自动采集" if automatic else "启用自动采集",
                lambda: w.guard(lambda: schedule(w)),
            ),
            button("配置 API", lambda: w.navigate("engineering")),
        )
    )
    layout.addWidget(frame)
    if not items and w.info["papers"]:
        from .shelves import reading_pick

        reading_pick(w, layout)
    if items:
        layout.addWidget(label("历次旨意　·　按方向管理", "caption"))
    for item in items:
        run = last.get(item["id"])
        state = STATES[item["state"]]
        frame, c = card(item["title"], f"{state}   ·   {item['total']} 篇")
        c.addWidget(label(item["instruction"]))
        latest = "等待首次采集"
        if run and run["revision"] == item["revision"]:
            latest = f"{run['day']}  新收 {run['added']} 篇"
            if run["state"] == "partial":
                latest += "  ·  部分来源不可用"
            if run["state"] == "running":
                latest += "  ·  采集中"
        c.addWidget(
            label(
                ("联网与本地" if item["online"] else "本地目录") + "   /   " + latest,
                "sub",
            )
        )

        actions = [
            button("查看论文", lambda t=item: w.open_library(t["id"])),
            button("历次旨意与采集", lambda t=item: w.guard(lambda: inspect(w, t))),
        ]
        if item["state"] != "revoked":
            target = "paused" if item["state"] == "active" else "active"
            actions.extend(
                [
                    button("修改", lambda t=item: w.guard(lambda: edit(w, t))),
                    button(
                        "暂停" if target == "paused" else "恢复",
                        lambda t=item, s=target: w.guard(lambda: change(w, t, s)),
                    ),
                    button(
                        "撤销", lambda t=item: w.guard(lambda: change(w, t, "revoked"))
                    ),
                ]
            )
        c.addWidget(bar(*actions))
        layout.addWidget(frame)
    layout.addStretch()


def render(w, key, layout):
    home = w.cabinet.home
    items = topics(home)
    if key == "home":
        return overview(w, layout, items)
    direction = QComboBox()
    if key == "library":
        direction.addItem("全部馆藏", None)
        direction.addItem("每日采集", "catalog")
        direction.addItem("按旨意收录", "private")
    else:
        direction.addItem("全部方向", None)
    for item in items:
        direction.addItem(item["title"], item["id"])
    direction.setAccessibleName("研究方向")
    direction.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    direction.setMinimumContentsLength(9)
    direction.setMaximumWidth(220)
    if key == "library":
        from .shelves import show_library

        show_library(w, layout, direction)
    else:
        from .shelves import show_weekly

        show_weekly(w, layout, direction, lambda: w.guard(lambda: edit(w)))
