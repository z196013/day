"""Read-only projections and discovery of known V1 workspace layouts."""

import json
import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from scripts.research_dashboard import PHASES
from scripts.research_policy import RESOURCES, ROOT, Program
from scripts.research_runtime import PROBE_ACCOUNT

from .model import readonly


def stamp(value):
    return (
        datetime.fromtimestamp(value).astimezone().strftime("%Y-%m-%d %H:%M")
        if value
        else "—"
    )


def tables(db):
    return {
        r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }


def discover(local=None):
    local = Path(local or os.environ.get("LOCALAPPDATA", Path.home()))
    archive = local / "DayResearchValidation"
    dirs = [local / "DayResearchProgram", ROOT / ".cache/research"]
    if archive.is_dir():
        dirs += [
            p
            for p in sorted(archive.iterdir(), reverse=True)
            if p.is_dir() and not p.name.endswith("baseline")
        ]
    catalog = ROOT / "papers.db"
    cred = archive / "provider.dpapi.json"
    result = []
    for folder in dirs:
        config = folder / "program.toml"
        if not config.is_file():
            continue
        try:
            prog = Program.load(config)
        except (OSError, ValueError):
            continue
        papers = next(
            (p for p in (folder / "papers.db", catalog) if p.exists()), catalog
        )
        for state in sorted(
            {*folder.glob("*.sqlite3"), *folder.glob("*.db")}, key=lambda p: p.name
        ):
            try:
                with closing(readonly(state)) as db:
                    t = tables(db)
                    if "research_projects" not in t:
                        continue
                    row = db.execute(
                        "SELECT goal,prior FROM research_projects WHERE id=?",
                        (prog.project,),
                    ).fetchone()
                    if not row or tuple(row) != (prog.goal, prog.prior):
                        continue
                    ticks = (
                        list(
                            db.execute(
                                "SELECT state,plan,used,slot FROM research_ticks"
                            )
                        )
                        if "research_ticks" in t
                        else []
                    )
                    calls = sum(
                        (
                            json.loads(r["used"])
                            if r["state"] == "done"
                            else json.loads(r["plan"])["allowance"]
                        ).get("model_calls", 0)
                        for r in ticks
                    )
                    latest = max((r["slot"] for r in ticks), default=0)
                    if "research_resource_events" in t:
                        latest = max(
                            latest,
                            db.execute(
                                "SELECT max(created_at) FROM research_resource_events"
                            ).fetchone()[0]
                            or 0,
                        )
                    result.append(
                        {
                            "config": str(config),
                            "state": str(state),
                            "papers": str(papers),
                            "reports": str(folder / "reports"),
                            "credential": str(cred) if cred.exists() else "",
                            "project": prog.project,
                            "last": stamp(latest),
                            "calls": calls,
                        }
                    )
            except (sqlite3.Error, ValueError, KeyError, OSError):
                continue
    return sorted(result, key=lambda r: (r["last"], r["calls"]), reverse=True)


def papers(path, query="", rating="", source="", offset=0, limit=150):
    if not path or not Path(path).is_file():
        return []
    with closing(readonly(path)) as db:
        return [
            dict(r)
            for r in db.execute(
                """SELECT id,title,venue,published_date,score,recommendation,source,
            abstract,paper_url,pdf_url,authors,matched_keywords FROM papers
            WHERE (?='' OR title LIKE ? OR abstract LIKE ?) AND (?='' OR recommendation=?)
            AND (?='' OR source=?) ORDER BY score DESC,id DESC LIMIT ? OFFSET ?""",
                (
                    query,
                    "%" + query + "%",
                    "%" + query + "%",
                    rating,
                    rating,
                    source,
                    source,
                    limit,
                    offset,
                ),
            )
        ]


def daily(path, run=None):
    with closing(readonly(path)) as db:
        if run is None:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT id,run_date,sources,total_seen,new_papers,errors FROM runs ORDER BY id DESC"
                )
            ]
        return [
            dict(r)
            for r in db.execute(
                """SELECT p.title,p.recommendation,p.score,p.abstract FROM papers p
                         JOIN run_papers rp ON rp.paper_id=p.id WHERE run_id=? ORDER BY score DESC""",
                (run,),
            )
        ]


def reports(data, run=None):
    with closing(readonly(data["state"])) as db:
        project = data["config"]["project"]
        if run is None:
            return [
                tuple(r)
                for r in db.execute(
                    "SELECT id,mode FROM research_runs WHERE project=? ORDER BY id DESC",
                    (project,),
                )
            ]
        row = db.execute(
            "SELECT result FROM research_runs WHERE project=? AND id=?", (project, run)
        ).fetchone()
        if not row:
            raise ValueError("该档案不属于当前项目")
        return json.loads(row[0])


def snapshot(data):
    info = {
        "counts": {},
        "runs": [],
        "hypotheses": [],
        "findings": [],
        "updates": [],
        "ticks": [],
        "audit": [],
        "trials": [],
        "events": [],
        "spent": dict.fromkeys(RESOURCES, 0),
        "monthly": dict.fromkeys(RESOURCES, 0),
        "reserved": dict.fromkeys(RESOURCES, 0),
        "tokens": [0, 0],
        "phase": "待调查",
        "issue": "",
        "papers": 0,
    }
    if not data:
        return info
    project = data["config"]["project"]
    with closing(readonly(data["state"])) as db:
        db.execute("BEGIN")
        t = tables(db)
        if "research_projects" not in t:
            raise ValueError("路径不是科研状态数据库")
        for key, table in (
            ("runs", "runs"),
            ("hypotheses", "hypotheses"),
            ("findings", "findings"),
        ):
            name = "research_" + table
            info["counts"][key] = (
                db.execute(
                    "SELECT count(*) FROM " + name + " WHERE project=?", (project,)
                ).fetchone()[0]
                if name in t
                else 0
            )

        def fetch(table, columns="", order="rowid", limit=60):
            if table not in t:
                return []
            return [
                dict(r)
                for r in db.execute(
                    "SELECT "
                    + (columns or "*")
                    + " FROM "
                    + table
                    + " WHERE project=? ORDER BY "
                    + order
                    + " DESC LIMIT ?",
                    (project, limit),
                )
            ]

        for row in fetch("research_runs", "id,mode,result", "id", 24):
            r = json.loads(row["result"])
            info["runs"].append(r)
        for r in fetch("research_hypotheses", order="id"):
            r["proposal"] = json.loads(r["proposal"])
            info["hypotheses"].append(r)
        reviewed = set()
        if "research_governance_events" in t:
            reviewed = {
                row[0]
                for row in db.execute(
                    """SELECT t.run_id FROM research_ticks t
                JOIN research_governance_events e ON e.tick=t.id
                WHERE t.project=? AND e.kind='science.reviewed' AND t.run_id IS NOT NULL""",
                    (project,),
                )
            }
        for r in fetch("research_findings"):
            item = json.loads(r["detail"])
            info["findings"].append(
                {
                    **r,
                    **item,
                    "paper": item.get("title"),
                    "role": item.get("relation"),
                    "admission": "正式周期审议"
                    if r["hypothesis"] in reviewed
                    else "历史档案分类",
                }
            )
        if "research_updates" in t:
            info["updates"] = [
                dict(r)
                for r in db.execute(
                    """SELECT u.* FROM research_updates u JOIN research_hypotheses h ON h.id=u.hypothesis
                WHERE h.project=? ORDER BY u.id DESC LIMIT 80""",
                    (project,),
                )
            ]
        if "research_ticks" in t:
            month = datetime.now(UTC).strftime("%Y-%m")
            for r in db.execute("SELECT state,month,plan,used FROM research_ticks"):
                charged = (
                    json.loads(r["used"])
                    if r["state"] == "done"
                    else json.loads(r["plan"])["allowance"]
                )
                for k in RESOURCES:
                    n = charged.get(k, 0)
                    info["spent"][k] += n
                    if r["month"] == month:
                        info["monthly"][k] += n
                    if r["state"] in ("running", "reserved"):
                        info["reserved"][k] += n
            info["ticks"] = fetch("research_ticks", order="slot DESC,attempt", limit=55)
            for r in info["ticks"]:
                for k in ("plan", "summary", "used"):
                    r[k] = json.loads(r[k])
                row = (
                    db.execute(
                        "SELECT resumes FROM research_sessions WHERE tick=?", (r["id"],)
                    ).fetchone()
                    if "research_sessions" in t
                    else None
                )
                r["resumes"] = row[0] if row else None
            if info["ticks"]:
                info["phase"] = PHASES.get(
                    info["ticks"][0]["plan"].get("phase"), "待调查"
                )
            if "research_resource_events" in t:
                info["events"] = [
                    dict(r)
                    for r in db.execute(
                        """SELECT e.created_at,e.charges,e.detail FROM research_resource_events e
                      JOIN research_ticks t ON e.tick=t.id WHERE t.project=? OR (t.project=? AND json_extract(t.plan,\'$.origin\')=?) ORDER BY e.id DESC LIMIT 80""",
                        (project, PROBE_ACCOUNT, project),
                    )
                ]
        if "research_governance_events" in t:
            info["audit"] = [
                dict(r)
                for r in db.execute(
                    """SELECT e.* FROM research_governance_events e JOIN research_ticks t ON e.tick=t.id
                              WHERE t.project=? ORDER BY e.id DESC LIMIT 80""",
                    (project,),
                )
            ]
        info["trials"] = fetch("research_executed_trials")
        # Use formal cycles only: legacy comparisons are outside the program's resource ledger.
        if "research_ticks" in t:
            for r in db.execute(
                """SELECT r.result FROM research_runs r JOIN research_ticks t ON r.id=t.run_id
                                    WHERE r.project=? AND t.state='done'""",
                (project,),
            ):
                api = json.loads(r[0]).get("api", {})
                for i, k in enumerate(
                    ("reported_prompt_tokens", "reported_completion_tokens")
                ):
                    info["tokens"][i] += api.get(k, 0)
            for row in db.execute("SELECT summary FROM research_ticks WHERE project=? AND json_extract(plan,\'$.origin\')=?", (PROBE_ACCOUNT, project)):
                usage = json.loads(row[0]).get("reported_usage", {})
                for i, key in enumerate(("prompt_tokens", "completion_tokens")):
                    info["tokens"][i] += usage.get(key, 0)
        if info["runs"]:
            run = info["runs"][0]
            issue = run.get("issue", "")
            info["issue"] = next(
                (
                    item.get("question")
                    for item in run.get("issues", [])
                    if item.get("id") == issue
                ),
                issue,
            )
    with closing(readonly(data["papers"])) as db:
        info["papers"] = db.execute("SELECT count(*) FROM papers").fetchone()[0]
    return info
