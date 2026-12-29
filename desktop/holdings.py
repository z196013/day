"""Read-only library view. A catalog entry is not a subscription event."""

import json
import sqlite3
from contextlib import closing

from scripts.collect_cv_papers import Paper, canonical_arxiv_id, normalize_doi
from scripts.research_query import paper_keys

from .intel_store import library, shelf
from .model import readonly
from .reading import identity


def _text(raw):
    try:
        value = json.loads(raw or "[]")
    except (ValueError, TypeError):
        return str(raw)
    return ", ".join(map(str, value)) if isinstance(value, list) else str(value or "")


def _catalog(path):
    with closing(readonly(path)) as db:
        for record in db.execute("""
            SELECT id,title,authors,source,venue,published_date,abstract,paper_url,pdf_url,
                   doi,external_id,score,recommendation,matched_keywords,substr(first_seen,1,10) AS day
            FROM papers ORDER BY first_seen DESC,id DESC"""):
            row = dict(record)
            row["authors"] = _text(row["authors"])
            row["day"] = row["day"] or ""
            row["direction"] = "每日采集"
            row["reason"] = (
                f"每日采集 · 首次收录 {row['day'] or '日期未知'} · 原评级 {row['recommendation']}"
            )
            terms = _text(row.pop("matched_keywords"))
            if terms:
                row["reason"] += " · 匹配词 " + terms
            yield row


def _match(row, aliases, private):
    paper = Paper(
        row["title"],
        authors=row["authors"].split(", "),
        source=row["source"],
        paper_url=row["paper_url"] or "",
        doi=row["doi"] or "",
        external_id=row["external_id"] or "",
    )
    keys = paper_keys(paper)
    matches = {aliases[k] for k in keys if k in aliases}
    if len(matches) != 1:
        return None
    article = matches.pop()
    other = private.get(article)
    if not other:
        return None
    for field, normalize in (("doi", normalize_doi), ("paper_url", canonical_arxiv_id)):
        a, b = normalize(row[field]), normalize(other[field])
        if a and b and a != b:
            return None
    # A loose title alias drops stop words and non-ASCII letters. Require
    # agreement on the original text when there is no stronger identifier.
    strong = any(k in aliases and not k.startswith("title:") for k in keys)
    if (
        not strong
        and row["title"].casefold().split() != other["title"].casefold().split()
    ):
        return None
    return article


class Holdings:
    """Snapshot the current project's daily catalog once per visit."""

    def __init__(self, home, path):
        self.home = home
        self.notice = ""
        self.catalog = []
        if not path:
            self.notice = "尚未接续论文目录。请在内阁总览接续科研档案。"
        else:
            try:
                self.catalog = list(_catalog(path))
            except (OSError, sqlite3.Error):
                self.notice = (
                    "每日采集库暂时无法读取，仍可查阅按旨意收录的论文。请运行诊断。"
                )
        self.private = shelf(home)
        self.links = {}
        with library(home) as db:
            self.days = {r[0] for r in db.execute("SELECT DISTINCT day FROM shelf")}
            aliases = dict(db.execute("SELECT identity,article FROM aliases"))
        self.days.update(r["day"] for r in self.catalog if r["day"])
        for row in self.catalog:
            row["reading_id"] = identity(row)
        self.private_ids = {r["id"]: identity(r) for r in self.private}
        if self.private:
            private = {r["id"]: r for r in self.private}
            for row in self.catalog:
                article = _match(row, aliases, private)
                if article is not None:
                    # Each private article may annotate at most one catalog row.
                    self.links[row["id"]] = article
                    self.private_ids[article] = row["reading_id"]
                    del private[article]

    def rows(self, scope=None, day=None, keyword=""):
        if scope == "catalog":
            result = [r for r in self.catalog if not day or r["day"] == day]
        elif scope is not None:
            result = shelf(self.home, None if scope == "private" else scope, day)
        else:
            selected = shelf(self.home, day=day) if day else self.private
            remaining = {r["id"]: r for r in selected}
            result = []
            for row in self.catalog:
                if day and row["day"] != day:
                    continue
                other = remaining.pop(self.links.get(row["id"]), None)
                if other:
                    merged = dict(row)
                    for key in ("paper_url", "pdf_url", "authors", "published_date"):
                        merged[key] = other[key] or row[key]
                    merged["day"] = max(row["day"], other["day"])
                    merged["direction"] += "、" + other["direction"]
                    merged["reason"] += "\n" + other["reason"]
                    merged["recommendation"] = other["recommendation"]
                    if len(other["abstract"] or "") > len(row["abstract"] or ""):
                        merged["abstract"] = other["abstract"]
                    merged["alternates"] = [
                        r[k]
                        for r in (row, other)
                        for k in ("title", "authors", "abstract")
                        if r[k] and r[k] != merged[k]
                    ]
                    row = merged
                result.append(row)
            result.extend(remaining.values())
            result.sort(key=lambda r: r["day"], reverse=True)
        for row in result:
            if "reading_id" not in row:
                row["reading_id"] = self.private_ids.get(row["id"]) or identity(row)
        term = keyword.strip().casefold()
        if not term:
            return result
        return [
            r
            for r in result
            if any(
                term in (r[k] or "").casefold()
                for k in ("title", "authors", "abstract")
            )
            or any(term in text.casefold() for text in r.get("alternates", ()))
        ]
