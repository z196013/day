"""Private reading progress. Only explicit user actions write marks, never study evidence."""

import hashlib
import json
from collections import Counter
from datetime import date

from scripts.collect_cv_papers import canonical_arxiv_id, normalize_doi

from .intel_store import library

GOAL = 3
PREFIX = "reading:v1:"


def identity(row):
    doi = normalize_doi(row.get("doi"))
    arxiv = canonical_arxiv_id(row.get("paper_url"))
    title = " ".join(row["title"].casefold().split())
    stable = "doi:" + doi if doi else "arxiv:" + arxiv if arxiv else "title:" + title
    return hashlib.sha256(stable.encode()).hexdigest()


def preference(home, key, default=""):
    with library(home) as db:
        row = db.execute(
            "SELECT value FROM settings WHERE key=?", ("court:" + key,)
        ).fetchone()
        return row[0] if row else default


def remember(home, key, value):
    with library(home, write=True) as db:
        db.execute(
            "INSERT OR REPLACE INTO settings VALUES(?,?)", ("court:" + key, value)
        )


class ReadingLog:
    def __init__(self, home):
        self.home = home
        with library(home) as db:
            self.entries = {
                key.removeprefix(PREFIX): json.loads(value)
                for key, value in db.execute(
                    "SELECT key,value FROM settings WHERE key GLOB ?", (PREFIX + "*",)
                )
            }

    def mark(self, paper, field, enabled=True, today=None):
        if field not in ("read", "star"):
            raise ValueError("未知的阅卷操作")
        key = paper["reading_id"]
        with library(self.home, write=True) as db:
            row = db.execute(
                "SELECT value FROM settings WHERE key=?", (PREFIX + key,)
            ).fetchone()
            entry = json.loads(row[0]) if row else {}
            if enabled:
                entry.setdefault(field, (today or date.today()).isoformat())
            else:
                entry.pop(field, None)
            if entry:
                db.execute(
                    "INSERT OR REPLACE INTO settings VALUES(?,?)",
                    (PREFIX + key, json.dumps(entry)),
                )
            else:
                db.execute("DELETE FROM settings WHERE key=?", (PREFIX + key,))
        self.entries[key] = entry

    def flags(self, paper):
        return self.entries.get(paper["reading_id"], {})

    def progress(self, today=None):
        days = Counter(e["read"] for e in self.entries.values() if "read" in e)
        return {
            "today": days[(today or date.today()).isoformat()],
            "total": sum(days.values()),
            "days": len(days),
            "best": max(days.values(), default=0),
            "star": sum("star" in e for e in self.entries.values()),
        }

    def queue(self, papers):
        # Keep the collection ratings intact. Existing unread recommendations come first.
        def priority(row):
            rating = row["recommendation"]
            return (
                "read" not in self.flags(row),
                rating in ("重点", "收录"),
                rating in ("重点", "S", "A"),
                row["day"],
                row["score"] or 0,
            )

        return sorted(papers, key=priority, reverse=True)


def milestones(progress, topic_count, assigned):
    return [
        ("初掌印", "下达第一道旨意", topic_count, 1),
        ("开书馆", "按旨意收录论文", assigned, 1),
        ("留珍本", "收藏一篇论文", progress["star"], 1),
        ("一日三卷", "同日标记三篇已读", progress["best"], GOAL),
        ("三日勤读", "累计三天阅卷", progress["days"], 3),
        ("博览群书", "累计标记三十篇已读", progress["total"], 30),
    ]
