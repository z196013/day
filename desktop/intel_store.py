"""Private subscriptions and reports. Never stored in the public paper catalog."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from scripts.research_query import paper_keys

from .intel_strategy import check_plan

SCHEMA = """
CREATE TABLE IF NOT EXISTS topics(
 id INTEGER PRIMARY KEY, revision INTEGER NOT NULL, state TEXT NOT NULL,
 title TEXT NOT NULL, instruction TEXT NOT NULL, plan TEXT NOT NULL, online INTEGER NOT NULL,
 updated TEXT NOT NULL, UNIQUE(title));
CREATE TABLE IF NOT EXISTS revisions(
 topic INTEGER REFERENCES topics, revision INTEGER, state TEXT, title TEXT,
 instruction TEXT, plan TEXT, online INTEGER, updated TEXT, PRIMARY KEY(topic,revision));
CREATE TABLE IF NOT EXISTS articles(
 id INTEGER PRIMARY KEY, title TEXT, authors TEXT, source TEXT, venue TEXT, abstract TEXT,
 paper_url TEXT, pdf_url TEXT, doi TEXT, published_date TEXT);
CREATE TABLE IF NOT EXISTS aliases(identity TEXT PRIMARY KEY, article INTEGER REFERENCES articles);
CREATE TABLE IF NOT EXISTS shelf(
 topic INTEGER REFERENCES topics, article INTEGER REFERENCES articles, day TEXT NOT NULL,
 revision INTEGER, score INTEGER, reason TEXT, focus TEXT, PRIMARY KEY(topic,article));
CREATE INDEX IF NOT EXISTS shelf_day ON shelf(day,topic);
CREATE TABLE IF NOT EXISTS collections(
 topic INTEGER REFERENCES topics, revision INTEGER, day TEXT, attempts INTEGER NOT NULL,
 stamp TEXT, state TEXT, until_epoch INTEGER, owner TEXT, trace TEXT, added INTEGER DEFAULT 0,
 PRIMARY KEY(topic,revision,day));
CREATE TABLE IF NOT EXISTS weeks(
 monday TEXT PRIMARY KEY, report TEXT NOT NULL, sections TEXT NOT NULL, notified INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
"""
STATES = {"active": "关注中", "paused": "已暂停", "revoked": "已撤销"}


@contextmanager
def library(home, *, write=False):
    db = sqlite3.connect(Path(home) / "intelligence.sqlite3", timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        if db.execute("PRAGMA user_version").fetchone()[0] == 0:
            db.executescript(
                "BEGIN IMMEDIATE;" + SCHEMA + "PRAGMA user_version=1; COMMIT;"
            )
        if db.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise ValueError("请使用与藏书阁数据版本匹配的客户端")
        with db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
    finally:
        db.close()


def topics(home):
    with library(home) as db:
        return [
            dict(row)
            for row in db.execute("""
            SELECT t.*, (SELECT count(*) FROM shelf WHERE topic=t.id) AS total
            FROM topics t ORDER BY t.state, t.id""")
        ]


def save(home, title, instruction, plan, online=False, *, previous=None, state=None):
    title, instruction = title.strip(), instruction.strip()
    if not 1 <= len(title) <= 64 or not 1 <= len(instruction) <= 1500:
        raise ValueError("方向名称限 1–64 字，旨意限 1–1500 字")
    plan = json.dumps(check_plan(plan), ensure_ascii=False)
    with library(home, write=True) as db:
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        if previous is None:
            if state is not None:
                raise ValueError("新方向应从关注中开始")
            topic = db.execute(
                """INSERT INTO topics(revision,state,title,instruction,plan,online,updated)
                                VALUES(1,'active',?,?,?,?,?)""",
                (title, instruction, plan, int(online), now),
            ).lastrowid
        else:
            topic = previous["id"]
            old = db.execute(
                "SELECT * FROM topics WHERE id=? AND revision=?",
                (topic, previous["revision"]),
            ).fetchone()
            if not old or old["state"] == "revoked":
                raise ValueError("旨意已修改或撤销，请刷新后重试")
            if state is None:
                state = old["state"]
            else:
                if state not in (
                    {"paused", "revoked"}
                    if old["state"] == "active"
                    else {"active", "revoked"}
                ):
                    raise ValueError("无效的方向状态变更")
                title, instruction, plan, online = (
                    old[k] for k in ("title", "instruction", "plan", "online")
                )
            db.execute(
                """UPDATE topics SET revision=revision+1,state=?,title=?,instruction=?,plan=?,online=?,
                          updated=? WHERE id=?""",
                (state, title, instruction, plan, int(online), now, topic),
            )
        db.execute("INSERT INTO revisions SELECT * FROM topics WHERE id=?", (topic,))
        return topic


def add_article(db, paper):
    keys = list(dict.fromkeys(k for k in paper_keys(paper) if not k.endswith(":")))
    existing = {
        r[0]
        for key in keys
        for r in db.execute("SELECT article FROM aliases WHERE identity=?", (key,))
    }
    if len(existing) > 1:
        # Conflicting identifiers must not collapse two distinct records.
        return None
    if existing:
        article = existing.pop()
        db.execute(
            """UPDATE articles SET
            abstract=CASE WHEN length(abstract) < length(?) THEN ? ELSE abstract END,
            pdf_url=coalesce(nullif(pdf_url,''),?), doi=coalesce(nullif(doi,''),?),
            published_date=coalesce(nullif(published_date,''),?) WHERE id=?""",
            (
                paper.abstract,
                paper.abstract,
                paper.pdf_url,
                paper.doi,
                paper.published_date,
                article,
            ),
        )
    else:
        article = db.execute(
            """INSERT INTO articles(title,authors,source,venue,abstract,paper_url,pdf_url,doi,published_date)
        VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                paper.title,
                ", ".join(paper.authors),
                paper.source,
                paper.venue,
                paper.abstract,
                paper.paper_url,
                paper.pdf_url,
                paper.doi,
                paper.published_date,
            ),
        ).lastrowid
    db.executemany(
        "INSERT OR IGNORE INTO aliases VALUES(?,?)", ((key, article) for key in keys)
    )
    return article


def shelf(home, topic=None, day=None, keyword=""):
    with library(home) as db:
        rows = db.execute(
            """SELECT a.*,s.day,s.score,s.reason,s.focus,t.title AS direction,s.revision,
                    CASE WHEN s.score>=80 THEN '重点' ELSE '收录' END AS recommendation
                    FROM shelf s JOIN articles a ON a.id=s.article JOIN topics t ON t.id=s.topic
                    WHERE (? IS NULL OR s.topic=?) AND (? IS NULL OR s.day=?)
                      AND (instr(lower(a.title),lower(?)) OR instr(lower(a.abstract),lower(?)))
                    ORDER BY s.day DESC,s.score DESC,a.id DESC""",
            (topic, topic, day, day, keyword, keyword),
        )
        grouped = {}
        for record in rows:
            row = dict(record)
            if row["id"] in grouped:
                item = grouped[row["id"]]
                item["direction"] += "、" + row["direction"]
                item["reason"] += "\n" + row["direction"] + " · " + row["reason"]
            else:
                row["reason"] = row["direction"] + " · " + row["reason"]
                grouped[row["id"]] = row
        return list(grouped.values())
