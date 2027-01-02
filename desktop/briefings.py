"""Reproducible local weekly summaries. Weekly totals count unique articles."""

import json
import re
from collections import Counter
from datetime import date, timedelta
from itertools import pairwise

from .intel_store import library


def trends(rows):
    counts = Counter()
    for item in rows:
        title = item["title"].lower()
        tokens = re.findall("[a-z][a-z0-9-]+", title)
        skip = {
            "for",
            "the",
            "and",
            "via",
            "using",
            "with",
            "from",
            "through",
            "based",
            "image",
            "learning",
            "towards",
            "that",
            "under",
            "into",
        }
        counts.update(
            {
                a + " " + b
                for a, b in pairwise(tokens)
                if a not in skip and b not in skip
            }
        )
    return [f"{term}（{n} 篇）" for term, n in counts.most_common(4) if n >= 2]


def evidence(row):
    """An attributable excerpt, never a generated claim about the paper's results."""
    abstract = " ".join(row["abstract"].split())
    candidates = re.split(r"(?<=[.!?。])\s+", abstract)
    term = row["focus"].lower()
    for sentence in candidates:
        if term in sentence.lower().replace("-", " "):
            pos = sentence.lower().replace("-", " ").index(term)
            left = max(0, pos - 70)
            return (
                ("…" if left else "")
                + sentence[left : left + 210]
                + ("…" if len(sentence) > left + 210 else "")
            )
    return ""


def compose(db, start, end):
    active = set()
    all_ids = set()
    highlights = set()
    sections = {}
    suggestions = []
    for topic in db.execute(
        """SELECT r.* FROM revisions r WHERE r.revision=(
          SELECT max(revision) FROM revisions WHERE topic=r.topic AND substr(updated,1,10)<?)
          ORDER BY r.topic""",
        (end.isoformat(),),
    ):
        key = topic["topic"]
        rows = [
            dict(r)
            for r in db.execute(
                """SELECT a.*,s.score,s.focus,s.reason,s.day FROM shelf s
            JOIN articles a ON a.id=s.article WHERE topic=? AND day>=? AND day<? ORDER BY score DESC,day DESC,a.id""",
                (key, start.isoformat(), end.isoformat()),
            )
        ]
        if topic["state"] != "active" and not rows:
            continue
        active.add(key)
        all_ids.update(r["id"] for r in rows)
        top = [r for r in rows if r["score"] >= 80][:3]
        highlights.update(r["id"] for r in top)
        title = topic["title"]
        coverage = db.execute(
            """SELECT count(DISTINCT day),count(DISTINCT CASE WHEN state='done' THEN day END)
                      FROM collections WHERE topic=? AND day>=? AND day<? AND state IN ('done','partial')""",
            (key, start.isoformat(), end.isoformat()),
        ).fetchone()
        lines = [
            f"{title} ｜ 新收 {len(rows)} 篇，重点阅读 {len(top)} 篇",
            f"有采集记录 {coverage[0]} 天，完整执行 {coverage[1]} 天",
        ]
        focus = Counter(r["focus"] for r in rows)
        prior_count = db.execute(
            "SELECT count(*) FROM shelf WHERE topic=? AND day>=? AND day<?",
            (key, (start - timedelta(days=7)).isoformat(), start.isoformat()),
        ).fetchone()[0]
        if prior_count:
            lines.append(
                f"前一周收录 {prior_count} 篇，本周变化 {len(rows) - prior_count:+d} 篇。"
            )
        if focus:
            lines.append(
                "相关方法与主题　"
                + "、".join(f"{k}（{v} 篇）" for k, v in focus.most_common(4))
            )
        repeated = trends(rows)
        if repeated:
            lines.append("多篇题名共同提到　" + "、".join(repeated))
        if not rows:
            lines.append(
                "本周未收录新文献。"
                if coverage[1]
                else "有效采集覆盖不足，暂不能判断研究进展。"
            )
        if rows and not top:
            lines.append("本周没有达到重点阅读标准的文献。以下为相关线索。")
        for index, paper in enumerate(top or rows[:2], 1):
            lines.extend(
                [
                    f"  {index}. {paper['title']}",
                    "     " + paper["reason"],
                    "     " + (paper["paper_url"] or paper["pdf_url"] or paper["doi"]),
                ]
            )
            quote = evidence(paper)
            if quote:
                lines.append("     摘要摘录　" + quote)
        if topic["state"] == "active":
            if coverage[1] < coverage[0] or not coverage[0]:
                suggestions.append(f"{title} · 有采集缺口，先核对数据源和联网状态。")
            elif not rows:
                previous = start - timedelta(days=14)
                prior = db.execute(
                    """SELECT count(DISTINCT day) FROM collections WHERE topic=? AND day>=? AND day<?
                                 AND state='done'""",
                    (key, previous.isoformat(), start.isoformat()),
                ).fetchone()[0]
                earlier = db.execute(
                    "SELECT 1 FROM shelf WHERE topic=? AND day>=? AND day<?",
                    (key, previous.isoformat(), start.isoformat()),
                ).fetchone()
                if prior >= 12 and coverage[1] >= 6 and not earlier:
                    suggestions.append(
                        f"{title} · 连续三周未见新增，建议扩展同义概念或放宽年份限制。"
                    )
            elif repeated or top:
                suggestions.append(
                    f"{title} · 优先跟踪 {(repeated or list(focus))[0]}，核读原文确认适用场景。"
                )
        sections[str(key)] = "\n".join(lines)
    head = f"科研内阁周报　{start} 至 {end - timedelta(days=1)}\n关注 {len(active)} 个方向，新收 {len(all_ids)} 篇，重点阅读 {len(highlights)} 篇（跨方向去重）。"
    advice = "首辅建议\n" + "\n".join(suggestions or ["维持当前采集范围，继续观察。"])
    return "\n\n".join([head, *sections.values(), advice]), sections


def publish_due(home, today):
    monday = today - timedelta(days=today.weekday())
    with library(home, write=True) as db:
        first = db.execute(
            "SELECT min(substr(updated,1,10)) FROM revisions"
        ).fetchone()[0]
        if not first:
            return
        last = db.execute("SELECT max(monday) FROM weeks").fetchone()[0]
        anchor = date.fromisoformat(last or first)
        next_day = anchor + timedelta(days=7 - anchor.weekday())
        while next_day <= monday:
            report, sections = compose(db, next_day - timedelta(days=7), next_day)
            db.execute(
                "INSERT OR IGNORE INTO weeks VALUES(?,?,?,?)",
                (
                    next_day.isoformat(),
                    report,
                    json.dumps(sections, ensure_ascii=False),
                    int(not sections or next_day < monday),
                ),
            )
            next_day += timedelta(days=7)


def reports(home, topic=None):
    with library(home) as db:
        records = db.execute("SELECT * FROM weeks ORDER BY monday DESC")
        return {
            r["monday"]: r["report"]
            if topic is None
            else json.loads(r["sections"])[str(topic)]
            for r in records
            if json.loads(r["sections"])
            and (topic is None or str(topic) in json.loads(r["sections"]))
        }


def preview(home, today=None, *, topic=None):
    today = today or date.today()
    with library(home) as db:
        report, sections = compose(
            db, today - timedelta(days=today.weekday()), today + timedelta(days=1)
        )
        return report if topic is None else sections.get(str(topic), "")
