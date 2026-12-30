"""Browse combined holdings and render weekly snapshots without rewriting history."""

from datetime import date, timedelta
from html import escape

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QTextBrowser,
)

from . import briefings
from .folios import Banner, counsel, totals
from .holdings import Holdings
from .reading import ReadingLog
from .widgets import button, card, fill_table, label, table


def reading_pick(w, layout):
    """An optional route into existing reading material before the first directive."""
    home = w.cabinet.home
    log = ReadingLog(home)
    rows = Holdings(home, w.data.get("papers")).rows()
    row = next((r for r in log.queue(rows) if "read" not in log.flags(r)), None)
    if not row:
        return
    frame, body = card("案头待阅", f"馆藏评级  {row['recommendation']}")
    body.addWidget(label(row["title"]))
    foot = QHBoxLayout()
    foot.addWidget(label(f"{row['source']}    ·    {row['day']} 收录", "sub"), 1)

    def open_pick():
        before = w.generation
        w.paper(row)
        if before == w.generation and "read" in ReadingLog(home).flags(row):
            w.navigate("home")

    foot.addWidget(button("翻阅此卷", open_pick))
    body.addLayout(foot)
    layout.addWidget(frame)


def show_library(w, layout, direction):
    layout.setSpacing(7)
    home = w.cabinet.home
    holdings = Holdings(home, w.data.get("papers"))
    statuses = ReadingLog(home)
    rows = []
    count = len(holdings.rows())
    layout.addWidget(
        Banner(
            "library",
            "藏书阁",
            f"全部馆藏 {count:,} 篇    ·    每日采集与按旨意收录已合并去重",
        )
    )
    if holdings.notice:
        layout.addWidget(label(holdings.notice, "accent"))
    direction.setCurrentIndex(max(0, direction.findData(w.intel_focus)))
    dates = QComboBox()
    dates.setAccessibleName("收录日期")
    dates.addItem("全部日期", None)
    for day in sorted(holdings.days, reverse=True):
        dates.addItem(day, day)
    marks = QComboBox()
    marks.setAccessibleName("阅卷状态")
    for name, key in (
        ("全部状态", None),
        ("我的收藏", "star"),
        ("未读", "unread"),
        ("已读", "read"),
    ):
        marks.addItem(name, key)
    marks.setObjectName("readingFilter")
    marks.setCurrentIndex(max(0, marks.findData(w.library_mark)))
    keyword = QLineEdit()
    keyword.setPlaceholderText("题名、作者或摘要    Ctrl+F")
    keyword.setClearButtonEnabled(True)
    keyword.setAccessibleName("搜索馆藏")
    filters = QHBoxLayout()
    for field in (direction, dates, marks, keyword):
        filters.addWidget(field, 2 if field == keyword else 0)
    layout.addLayout(filters)
    total = label("", "accent", wrap=False)
    tip = label("单击预览    ·    双击或按回车阅卷", "sub", wrap=False)
    hint = QHBoxLayout()
    hint.addWidget(total)
    hint.addStretch()
    hint.addWidget(tip)
    layout.addLayout(hint)
    listing = table(
        ["题名", "来源 / 方向", "收录日期", "推荐", "阅卷"], [], lambda i: open_row(i)
    )
    listing.setAccessibleName("馆藏论文")
    listing.setWordWrap(False)
    listing.setMinimumHeight(116)
    listing.setMaximumHeight(16777215)
    listing.verticalHeader().setDefaultSectionSize(
        max(listing.fontMetrics().height() + 14, 34)
    )
    header = listing.horizontalHeader()
    header.setMinimumSectionSize(44)
    header.setMaximumSectionSize(4096)
    header.setDefaultAlignment(Qt.AlignVCenter | Qt.AlignLeft)
    for i, sample in enumerate(("每日采集方向", "0000-00-00", "重点", "★ 已读"), 1):
        header.setSectionResizeMode(i, QHeaderView.Fixed)
        listing.setColumnWidth(i, listing.fontMetrics().horizontalAdvance(sample) + 26)
    layout.addWidget(listing, 1)
    empty = counsel(
        "未找到匹配的论文",
        "请试试其他关键词或清除筛选。未设置研究方向时，也可查阅每日采集库。",
    )
    layout.addWidget(empty)
    frame, body = card()
    body.setContentsMargins(15, 10, 15, 10)
    body.setSpacing(7)
    title = label("", "previewTitle")
    title.setStyleSheet("font-weight:600;color:#163f35;")
    title.setMaximumHeight(title.fontMetrics().lineSpacing() * 3 + 6)
    title.setMinimumWidth(0)
    body.addWidget(title)
    info = label("", "sub", wrap=False)
    info.setMinimumWidth(0)
    foot = QHBoxLayout()
    foot.addWidget(info, 1)
    star = button("收藏", lambda: w.guard(toggle))
    star.setObjectName("libraryStar")
    read = button("展开阅卷", lambda: open_row(listing.currentRow()), True)
    foot.addWidget(star)
    foot.addWidget(read)
    body.addLayout(foot)
    layout.addWidget(frame)

    def preview(i):
        if not 0 <= i < len(rows):
            return
        row = rows[i]
        title.setText(row["title"])
        title.setToolTip(row["title"])
        flags = statuses.flags(row)
        star.setText("★ 已收藏" if "star" in flags else "☆ 收藏")
        meta = "    ·    ".join(
            x
            for x in (
                "已读" if "read" in flags else "未读",
                row.get("source"),
                row.get("published_date"),
                row.get("authors"),
            )
            if x
        )
        info.setToolTip(meta)
        info.setText(
            info.fontMetrics().elidedText(
                meta, Qt.ElideRight, max(240, min(560, w.width() - 440))
            )
        )

    def reload(*_, keep=False):
        nonlocal rows
        index = listing.currentRow() if keep else 0
        offset = listing.verticalScrollBar().value() if keep else 0
        w.intel_focus = direction.currentData()
        w.library_mark = marks.currentData()
        rows = holdings.rows(w.intel_focus, dates.currentData(), keyword.text())
        if w.library_mark == "unread":
            rows = [r for r in rows if "read" not in statuses.flags(r)]
        elif w.library_mark:
            rows = [r for r in rows if w.library_mark in statuses.flags(r)]
        total.setText(f"当前 {len(rows):,} 篇")
        tip.setVisible(bool(rows))
        frame.setVisible(bool(rows))
        listing.setVisible(bool(rows))
        empty.setVisible(not rows)
        listing.setUpdatesEnabled(False)
        listing.blockSignals(True)
        try:
            fill_table(
                listing,
                [
                    (
                        r["title"],
                        r["direction"],
                        r["day"],
                        r["recommendation"],
                        ("★ " if "star" in statuses.flags(r) else "")
                        + ("已读" if "read" in statuses.flags(r) else ""),
                    )
                    for r in rows
                ],
            )
            for i, r in enumerate(rows):
                mark = listing.item(i, 3)
                mark.setTextAlignment(Qt.AlignCenter)
                mark.setForeground(
                    QColor(
                        "#a1311e"
                        if r["recommendation"] in ("S", "A", "重点")
                        else "#236451"
                    )
                )
                if "star" in statuses.flags(r):
                    listing.item(i, 4).setForeground(QColor("#9c4a1d"))
            if rows:
                index = max(0, min(len(rows) - 1, index))
                listing.setCurrentCell(index, 0)
                listing.verticalScrollBar().setValue(offset)
                preview(index)
        finally:
            listing.blockSignals(False)
            listing.setUpdatesEnabled(True)

    def clear():
        for field in (direction, dates, marks, keyword):
            field.blockSignals(True)
            if field is keyword:
                field.clear()
            else:
                field.setCurrentIndex(0)
            field.blockSignals(False)
        reload()

    def toggle():
        i = listing.currentRow()
        if 0 <= i < len(rows):
            row = rows[i]
            statuses.mark(row, "star", "star" not in statuses.flags(row))
            reload(keep=True)

    def open_row(i):
        nonlocal statuses
        if not 0 <= i < len(rows):
            return
        generation = w.generation
        w.paper(rows[i])
        if w.generation == generation:
            statuses = ReadingLog(home)
            reload(keep=True)

    filters.addWidget(button("清除筛选", clear))
    listing.currentCellChanged.connect(lambda i, *_: preview(i))
    QShortcut(
        QKeySequence.Find,
        keyword,
        activated=lambda: (keyword.setFocus(), keyword.selectAll()),
    )
    for key in ("Return", "Enter"):
        shortcut = QShortcut(
            QKeySequence(key), listing, activated=lambda: open_row(listing.currentRow())
        )
        shortcut.setContext(Qt.WidgetWithChildrenShortcut)
    for choice in direction, dates, marks:
        choice.currentIndexChanged.connect(reload)
    keyword.textChanged.connect(reload)
    reload()


def report_html(report):
    """Style plain-text records, including old editions. Never interpret source markup."""
    lines = []
    for raw in report.splitlines():
        text = escape(raw.strip())
        if not text:
            continue
        if raw.startswith("科研内阁周报") or raw == "首辅建议" or " ｜ 新收 " in raw:
            style = "font-size:14pt;font-weight:bold;color:#85351e;margin-top:16px"
        elif raw.startswith("     "):
            style = "margin-left:22px;color:#62533c"
        elif raw.startswith("  "):
            style = "margin-left:8px;font-weight:bold;color:#1c564a"
        else:
            style = "color:#2c4036"
        lines.append(f'<p style="margin:5px 0;line-height:140%;{style}">{text}</p>')
    return "".join(lines)


def show_weekly(w, layout, direction, issue):
    home = w.cabinet.home
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    layout.addWidget(
        Banner(
            "briefings",
            "首辅周报",
            f"本周 {monday:%m 月 %d 日} 至 {today:%m 月 %d 日}    ·    周一归档",
        )
    )
    line = QHBoxLayout()
    periods = QComboBox()
    periods.setAccessibleName("周报日期")
    line.addWidget(direction)
    line.addWidget(periods)
    if direction.count() == 1:
        line.addWidget(
            label(f"下周一    ·    {monday + timedelta(days=7):%m 月 %d 日}", "caption")
        )
    line.addStretch()
    line.addWidget(button("查看论文", lambda: w.open_library(direction.currentData())))
    if w.data:
        line.addWidget(button("下达旨意", issue, True))
    layout.addLayout(line)
    if direction.count() == 1:
        layout.addWidget(
            counsel(
                "尚无研究方向",
                "陛下，下旨后，臣会分方向整理新收论文与推荐理由，周一呈报。每日采集的论文仍可在藏书阁查阅。",
            )
        )
        if not briefings.reports(home):
            direction.hide()
            periods.hide()
            library = Holdings(home, w.data.get("papers"))
            if library.notice:
                layout.addWidget(label(library.notice, "accent"))
            else:
                layout.addWidget(
                    label("每日采集库近况    ·    单独列示，不计入旨意周报", "caption")
                )
                week = [
                    r
                    for r in library.catalog
                    if monday.isoformat() <= r["day"] <= today.isoformat()
                ]
                layout.addWidget(
                    totals(
                        [
                            ("library", "每日采集库", len(library.catalog)),
                            ("briefings", "本周入藏", len(week)),
                            (
                                "knowledge",
                                "其中 S / A 级",
                                sum(r["recommendation"] in ("S", "A") for r in week),
                            ),
                        ]
                    )
                )
                if library.catalog:
                    rows = library.catalog[:5]
                    recent, body = card("最近入藏", "双击阅卷")
                    listing = table(
                        ["论文", "收录日期", "评级"],
                        [(r["title"], r["day"], r["recommendation"]) for r in rows],
                        lambda i: w.paper(rows[i]),
                    )
                    listing.setWordWrap(False)
                    body.addWidget(listing)
                    layout.addWidget(recent)
            layout.addStretch()
            return
    status = label("", "caption")
    layout.addWidget(status)
    view = QTextBrowser()
    view.setObjectName("weeklyText")
    view.setAccessibleName("周报正文")
    view.setOpenLinks(False)
    view.setMinimumHeight(175)
    layout.addWidget(view, 1)

    def select_period():
        report = periods.currentData()
        status.setText(
            "本周预览    ·    随采集结果更新"
            if periods.currentIndex() == 0
            else "已归档    ·    " + periods.currentText()
        )
        view.setHtml(
            report_html(
                report or "这一方向本周暂无采集记录，可切换至全部方向或往期周报。"
            )
        )
        view.verticalScrollBar().setValue(0)

    def reload(*_):
        previous = periods.currentText()
        selected = direction.currentData()
        periods.blockSignals(True)
        periods.clear()
        periods.addItem("本周预览", briefings.preview(home, topic=selected))
        for day, report in briefings.reports(home, selected).items():
            periods.addItem(day + " 呈报", report)
        index = periods.findText(previous)
        periods.setCurrentIndex(
            index if index >= 0 else int(not previous and periods.count() > 1)
        )
        periods.blockSignals(False)
        select_period()

    direction.currentIndexChanged.connect(reload)
    periods.currentIndexChanged.connect(select_period)
    reload()
