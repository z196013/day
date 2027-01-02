"""Daily private paper processing. No dependency on the experimental research runner."""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import date
from pathlib import Path
from urllib.parse import urlencode
from xml.etree.ElementTree import ParseError

from scripts import collect_cv_papers as papers
from scripts.research_query import paper_keys
from scripts.research_retrieval import crossref_papers
from scripts.research_transport import request_with_deadline

from .briefings import publish_due
from .intel_store import add_article, library, topics
from .intel_strategy import check_plan, rank, strategy
from .model import readonly

MAX_ATTEMPTS = 2
MAX_REQUESTS = 32


def search(source, terms, year):
    if source == "arxiv":
        query = " AND ".join(f'all:"{term}"' for term in terms)
        if year:
            query += f" AND submittedDate:[{year}01010000 TO {year}12312359]"
        url = (
            papers.ARXIV_API_URL
            + "?"
            + urlencode(
                {
                    "search_query": query,
                    "start": 0,
                    "max_results": 24,
                    "sortBy": "submittedDate",
                    "sortOrder": "descending",
                }
            )
        )
    elif source == "crossref":
        params = {
            "query.title": " ".join(terms),
            "rows": 24,
            "select": "DOI,title,abstract,container-title,type,published,author",
        }
        if year:
            params["filter"] = f"from-pub-date:{year}-01-01,until-pub-date:{year}-12-31"
        url = "https://api.crossref.org/works?" + urlencode(params)
    else:
        raise ValueError("未知来源")
    papers.RATE_LIMITER.wait(url, 3.2 if source == "arxiv" else 1)
    _, body = request_with_deadline("GET", url, "", None, 22)
    if len(body) > 1_000_000:
        raise ValueError("来源响应过大")
    if source == "arxiv":
        records = papers.parse_arxiv_feed(body.decode("utf-8-sig"))
        for paper in records:
            paper.source = "arXiv"
            paper.venue = paper.raw.get("primary_category", "arXiv")
        return records
    payload = body.decode("utf-8-sig")
    records = crossref_papers(payload)
    meta = {
        papers.normalize_doi(item["DOI"]): item
        for item in json.loads(payload)["message"]["items"]
        if isinstance(item, dict) and isinstance(item.get("DOI"), str)
    }
    for paper in records:
        item = meta[paper.doi]
        parts = item.get("published", {}).get("date-parts", [[]])
        if parts and parts[0]:
            paper.published_date = "-".join(str(n).zfill(2) for n in parts[0])
        paper.authors = [
            " ".join(str(a.get(k, "")) for k in ("given", "family")).strip()
            for a in item.get("author", [])[:24]
            if isinstance(a, dict)
        ]
    return records


def claim(home, topic, day, stamp):
    key = (topic["id"], topic["revision"], day)
    now = int(time.time())
    with library(home, write=True) as db:
        row = db.execute(
            "SELECT * FROM collections WHERE topic=? AND revision=? AND day=?", key
        ).fetchone()
        if row and row["until_epoch"] > now:
            return None
        valid = db.execute(
            "SELECT 1 FROM topics WHERE id=? AND revision=? AND state='active'", key[:2]
        ).fetchone()
        if not valid:
            return None
        if row and row["state"] == "done" and row["stamp"] == stamp:
            return None
        if row and row["attempts"] >= MAX_ATTEMPTS and row["stamp"] == stamp:
            return None
        owner = uuid.uuid4().hex
        db.execute(
            """INSERT INTO collections(topic,revision,day,attempts,stamp,state,until_epoch,owner,trace)
                   VALUES(?,?,?,1,?,'running',?,?,'[]')
                   ON CONFLICT(topic,revision,day) DO UPDATE SET owner=excluded.owner,until_epoch=excluded.until_epoch,
                   attempts=collections.attempts+1,stamp=excluded.stamp,state='running'""",
            (*key, stamp, now + 240, owner),
        )
        return owner, bool(
            topic["online"]
            and (not row or (row["attempts"] < MAX_ATTEMPTS and row["state"] != "done"))
        )


def history(db, topic, day):
    rows = db.execute(
        """SELECT trace FROM collections WHERE topic=? AND revision=? AND day<=?
                       ORDER BY day DESC LIMIT 14""",
        (topic["id"], topic["revision"], day),
    )
    return [
        a
        for r in rows
        for a in reversed(json.loads(r[0]))
        if a["source"] in ("arxiv", "crossref")
    ]


def before_request(home, topic, day, owner):
    with library(home, write=True) as db:
        if not db.execute(
            """SELECT 1 FROM collections c JOIN topics t ON t.id=c.topic AND c.revision=t.revision
            WHERE c.owner=? AND t.state='active' AND t.online=1 AND t.id=?""",
            (owner, topic["id"]),
        ).fetchone():
            return False
        key = "requests:" + day
        record = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        used = int(record[0]) if record else 0
        if used >= MAX_REQUESTS:
            return False
        db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, str(used + 1)))
    return True


def shortlist(candidates, plan, limit):
    selected = []
    for paper in candidates:
        result = rank(paper, plan)
        if result:
            selected.append((paper, *result))
    selected.sort(
        key=lambda item: (item[1], item[0].published_date or ""), reverse=True
    )
    return selected[:limit]


def collect_one(home, topic, day, stamp, catalog, load):
    lease = claim(home, topic, day, stamp)
    if not lease:
        return
    owner, online = lease
    plan = check_plan(json.loads(topic["plan"]))
    with library(home) as db:
        previous = history(db, topic, day)
        previous_scans = db.execute(
            """SELECT trace FROM collections WHERE topic=? AND revision=? AND day<=?
                                   ORDER BY day DESC""",
            (topic["id"], topic["revision"], day),
        )
        watermark = next(
            (
                a["last_id"]
                for r in previous_scans
                for a in reversed(json.loads(r[0]))
                if a["source"] == "catalog" and "last_id" in a
            ),
            0,
        )
        known = {
            r[0]
            for r in db.execute(
                """SELECT a.identity FROM aliases a JOIN shelf s ON s.article=a.article
                                         WHERE s.topic=?""",
                (topic["id"],),
            )
        }
    candidates = []
    trace = []

    def record(source, terms, reason, items, limit=20):
        attempt = {
            "source": source,
            "terms": terms,
            "reason": reason,
            "state": "ok" if items is not None else "error",
            "seen": len(items or []),
            "new": 0,
        }
        trace.append(attempt)
        if items is not None:
            fresh = [p for p in items if not any(k in known for k in paper_keys(p))]
            matches = shortlist(fresh, plan, limit)
            attempt["matched"] = len(matches)
            candidates.extend((a, attempt) for a in matches)
            return bool(matches)
        return False

    new_items = (
        [p for ident, p in catalog if ident > watermark]
        if catalog is not None
        else None
    )
    record(
        "catalog",
        plan["roots"],
        "按题名、摘要和年份复核",
        new_items,
        32 if not watermark else 100,
    )
    if catalog is not None:
        trace[-1]["last_id"] = max((ident for ident, _ in catalog), default=watermark)
    if online:
        for source, terms, reason in strategy(plan, previous):
            if not before_request(home, topic, day, owner):
                trace.append(
                    {
                        "source": source,
                        "terms": terms,
                        "reason": "达到每日网络上限或旨意已变更",
                        "state": "limited",
                        "seen": 0,
                        "new": 0,
                    }
                )
                break
            try:
                found = load(source, terms, plan["year"])
            except (
                OSError,
                ValueError,
                RuntimeError,
                TypeError,
                KeyError,
                IndexError,
                AttributeError,
                ParseError,
            ):
                found = None
            if record(source, terms, reason, found):
                break
    with library(home, write=True) as db:
        current = db.execute(
            """SELECT c.* FROM collections c JOIN topics t ON t.id=c.topic AND t.revision=c.revision
                              WHERE owner=? AND t.state='active'""",
            (owner,),
        ).fetchone()
        if not current:
            db.execute(
                "UPDATE collections SET state='superseded',until_epoch=0 WHERE owner=?",
                (owner,),
            )
            return
        added = 0
        for (paper, score, reason, focus), attempt in candidates:
            article = add_article(db, paper)
            if article is None:
                continue
            inserted = db.execute(
                "INSERT OR IGNORE INTO shelf VALUES(?,?,?,?,?,?,?)",
                (topic["id"], article, day, topic["revision"], score, reason, focus),
            ).rowcount
            attempt["new"] += inserted
            added += inserted
        all_trace = json.loads(current["trace"]) + trace
        failed = catalog is None or (
            topic["online"]
            and not any(
                t["source"] in ("arxiv", "crossref") and t["state"] == "ok"
                for t in all_trace
            )
        )
        state = "partial" if failed else "done"
        db.execute(
            """UPDATE collections SET state=?,trace=?,added=added+?,until_epoch=0 WHERE owner=?""",
            (state, json.dumps(all_trace, ensure_ascii=False), added, owner),
        )


def classify_shared(home, day):
    """Every direction evaluates locally held articles without publishing another query."""
    with library(home, write=True) as db:
        rows = db.execute(
            """SELECT c.*, t.plan FROM collections c JOIN topics t
                ON t.id=c.topic AND t.revision=c.revision
                WHERE c.day=? AND c.state IN ('done','partial') AND t.state='active'""",
            (day,),
        ).fetchall()
        for row in rows:
            key = f"shared:{row['topic']}:{row['revision']}"
            mark = db.execute(
                "SELECT value FROM settings WHERE key=?", (key,)
            ).fetchone()
            after = int(mark[0]) if mark else 0
            latest = db.execute("SELECT coalesce(max(id),0) FROM articles").fetchone()[
                0
            ]
            if latest <= after:
                continue
            plan = json.loads(row["plan"])
            added = 0
            seen = 0
            for item in db.execute(
                """SELECT a.id,a.title,a.abstract,a.doi,a.paper_url,a.pdf_url,a.published_date
                    FROM articles a WHERE a.id>? AND NOT EXISTS
                    (SELECT 1 FROM shelf WHERE topic=? AND article=a.id)""",
                (after, row["topic"]),
            ):
                seen += 1
                fields = dict(item)
                article = fields.pop("id")
                result = rank(papers.Paper(**fields), plan)
                if result:
                    db.execute(
                        "INSERT INTO shelf VALUES(?,?,?,?,?,?,?)",
                        (row["topic"], article, day, row["revision"], *result),
                    )
                    added += 1
            if added:
                trace = json.loads(row["trace"])
                trace.append(
                    {
                        "source": "archive",
                        "terms": plan["roots"],
                        "reason": "从其他方向的本地藏书重新核对",
                        "state": "ok",
                        "seen": seen,
                        "new": added,
                    }
                )
                db.execute(
                    "UPDATE collections SET added=added+?,trace=? WHERE owner=?",
                    (added, json.dumps(trace, ensure_ascii=False), row["owner"]),
                )
            db.execute(
                "INSERT OR REPLACE INTO settings VALUES(?,?)", (key, str(latest))
            )


def read_catalog(path):
    with closing(readonly(path)) as db:
        rows = db.execute("""SELECT id,title,authors,source,venue,abstract,paper_url,pdf_url,doi,published_date,external_id
                           FROM papers ORDER BY id DESC""")
        result = []
        for row in rows:
            fields = {k: v or "" for k, v in dict(row).items() if k != "id"}
            fields["authors"] = json.loads(fields["authors"] or "[]")
            result.append((row["id"], papers.Paper(**fields)))
        return result


def collect(home, catalog_path, *, today=None, load=search):
    today = today or date.today()
    day = today.isoformat()
    publish_due(home, today)
    active = [t for t in topics(home) if t["state"] == "active"]
    if not active:
        return {"topics": 0, "added": 0, "partial": 0}
    try:
        path = Path(catalog_path)
        stamp = str(path.stat().st_mtime_ns)
        catalog = read_catalog(path)
    except (OSError, sqlite3.Error, ValueError, TypeError):
        catalog = None
        stamp = "missing"
    # Rotate precedence if the number of directions reaches the shared daily network ceiling.
    offset = today.toordinal() % len(active)
    for topic in active[offset:] + active[:offset]:
        collect_one(home, topic, day, stamp, catalog, load)
    classify_shared(home, day)
    with library(home) as db:
        added = db.execute(
            "SELECT count(DISTINCT article) FROM shelf WHERE day=?", (day,)
        ).fetchone()[0]
        partial = db.execute(
            """SELECT count(*) FROM collections c JOIN topics t ON t.id=c.topic AND t.revision=c.revision
                           WHERE c.day=? AND c.state='partial' AND t.state='active'""",
            (day,),
        ).fetchone()[0]
    return {"topics": len(active), "added": added, "partial": partial}
