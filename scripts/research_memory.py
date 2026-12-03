"""SQLite memory for reviewable proposals, experiment results, and search runs."""

from __future__ import annotations

import json
import math
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path


SCHEMA = """
CREATE TABLE IF NOT EXISTS research_projects (
    id TEXT PRIMARY KEY,
    goal TEXT NOT NULL,
    prior TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS research_runs (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL REFERENCES research_projects(id),
    mode TEXT NOT NULL,
    result TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS research_run_scope ON research_runs(project, mode, id);
CREATE TABLE IF NOT EXISTS research_hypotheses (
    id TEXT PRIMARY KEY REFERENCES research_runs(id),
    project TEXT NOT NULL REFERENCES research_projects(id),
    mode TEXT NOT NULL,
    issue TEXT NOT NULL,
    parent TEXT REFERENCES research_hypotheses(id),
    status TEXT NOT NULL,
    proposal TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS research_hypothesis_scope ON research_hypotheses(project, mode, issue, id);
CREATE TABLE IF NOT EXISTS research_updates (
    id INTEGER PRIMARY KEY,
    hypothesis TEXT NOT NULL REFERENCES research_hypotheses(id),
    created_at TEXT NOT NULL,
    kind TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS research_update_hypothesis ON research_updates(hypothesis, id);
"""


DEFAULT_GOAL = "为水下图像增强寻找能跨水体泛化的色偏校正与复原方法，并形成可验证的研究假设。"


def dump(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


@dataclass
class Memory:
    last_focus: str = ""
    issues: dict[str, dict] = field(default_factory=dict)
    feedback: dict[str, dict] = field(default_factory=dict)
    hypotheses: list[dict] = field(default_factory=list)
    recent_updates: list[dict] = field(default_factory=list)
    seen_keys: set[str] = field(default_factory=set)
    recent_queries: dict[str, int] = field(default_factory=dict)


class ResearchStore:
    def __init__(self, path: Path | None) -> None:
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(":memory:" if path is None else path, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)

    def __enter__(self) -> ResearchStore:
        return self

    def __exit__(self, *_: object) -> None:
        self.conn.close()

    def project(self, project: str, goal: str | None = None, prior: str | None = None,
                create: bool = False) -> tuple[str, str]:
        row = self.conn.execute("SELECT goal, prior FROM research_projects WHERE id = ?", (project,)).fetchone()
        if row:
            if (goal is not None and goal != row["goal"]) or (prior is not None and prior != row["prior"]):
                raise ValueError("This project already has a goal and prior. Use a new --project for a different study.")
            return row["goal"], row["prior"]
        goal, prior = goal or DEFAULT_GOAL, prior or ""
        if create:
            with self.conn:
                self.conn.execute("INSERT OR IGNORE INTO research_projects VALUES (?, ?, ?)", (project, goal, prior))
            return self.project(project, goal, prior)
        return goal, prior

    def snapshot(self, project: str, mode: str) -> Memory:
        memory = Memory()
        runs = self.conn.execute(
            "SELECT result FROM research_runs WHERE project = ? AND mode = ? ORDER BY id DESC LIMIT 12",
            (project, mode),
        )
        for row in runs:
            result = json.loads(row["result"])
            if not memory.last_focus:
                memory.last_focus = result["issue"]
            for issue in result["issues"]:
                memory.issues.setdefault(issue["id"], issue)
            for item in result["evidence"]:
                memory.seen_keys.update(item["keys"])
            for search in result["searches"]:
                if search["status"] == "ok":
                    key = search["key"]
                    memory.recent_queries[key] = memory.recent_queries.get(key, 0) + 1
        for row in self.conn.execute(
            """SELECT h.id, h.status, h.issue, h.proposal FROM research_hypotheses h
               WHERE h.project = ? AND h.mode = ? ORDER BY h.id DESC LIMIT 8""", (project, mode),
        ):
            proposal = json.loads(row["proposal"])
            memory.hypotheses.append({"id": row["id"], "issue": row["issue"], "status": row["status"],
                                      "claim": proposal["claim"], "scope": proposal["scope"],
                                      "alternative": proposal["alternative"], "test": proposal["test"]})
        for row in self.updates(project, mode, include_proposals=False):
            detail = row["detail"]
            feedback = memory.feedback.setdefault(row["issue"], {})
            feedback.setdefault(row["kind"], detail)
            if len(memory.recent_updates) < 6:
                memory.recent_updates.append(row)
        return memory

    def updates(self, project: str, mode: str, include_proposals: bool = True):
        rows = self.conn.execute(
            """SELECT u.id, u.hypothesis, u.created_at, u.kind, u.detail, h.issue
               FROM research_updates u JOIN research_hypotheses h ON h.id = u.hypothesis
               WHERE h.project = ? AND h.mode = ? AND (? OR u.kind <> 'proposal')
               ORDER BY u.id DESC""", (project, mode, include_proposals),
        )
        for row in rows:
            event = dict(row)
            event["detail"] = json.loads(event["detail"])
            yield event

    def event(self, hypothesis: str, kind: str, detail: dict) -> None:
        self.conn.execute(
            "INSERT INTO research_updates(hypothesis, created_at, kind, detail) VALUES (?, ?, ?, ?)",
            (hypothesis, datetime.now(timezone.utc).isoformat(timespec="seconds"), kind, dump(detail)),
        )

    def save(self, result: dict) -> None:
        project, mode, run_id = result["project"], result["mode"], result["id"]
        proposal = result["proposal"]
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            if proposal:
                parent = self.conn.execute("SELECT status FROM research_hypotheses WHERE id = ?",
                                           (proposal["parent"],)).fetchone()
                proposal["id"] = run_id
            self.conn.execute("INSERT INTO research_runs VALUES (?, ?, ?, ?)", (run_id, project, mode, dump(result)))
            if proposal:
                self.conn.execute(
                    "INSERT INTO research_hypotheses VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (run_id, project, mode, proposal["issue"], proposal["parent"], "proposed", dump(proposal)),
                )
                self.event(run_id, "proposal", {"parent": proposal["parent"],
                           "before": parent["status"] if parent else None, "after": "proposed",
                           "reason": proposal["update_reason"]})

    def feedback(self, hypothesis: str, kind: str, note: str, *,
                 judgment: str = "", value: float | None = None, reference: str = "") -> dict:
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            row = self.conn.execute(
                "SELECT status, proposal FROM research_hypotheses WHERE id = ?", (hypothesis,),
            ).fetchone()
            if row is None:
                raise ValueError(f"Unknown hypothesis: {hypothesis}. Use status to find a saved hypothesis ID.")
            before = after = row["status"]
            detail = {"note": note, "reference": reference, "before": before}
            if kind == "review":
                detail["outcome"] = judgment
            else:
                test = json.loads(row["proposal"])["test"]
                outcome = "inconclusive"
                if value is not None:
                    if not math.isfinite(value):
                        raise ValueError("The experimental metric value must be finite")
                    if test["direction"] == "at_least":
                        meets_threshold = value >= test["threshold"]
                    else:
                        meets_threshold = value <= test["threshold"]
                    outcome = "supported" if meets_threshold else "refuted"
                    if before in {"proposed", "inconclusive", outcome}:
                        after = outcome
                    else:
                        after = "mixed"
                elif before == "proposed":
                    after = "inconclusive"
                detail.update(outcome=outcome, metric=test["metric"], value=value,
                              direction=test["direction"], threshold=test["threshold"])
            detail["after"] = after
            self.conn.execute("UPDATE research_hypotheses SET status = ? WHERE id = ?", (after, hypothesis))
            self.event(hypothesis, kind, detail)
        return {"hypothesis": hypothesis, "kind": kind, **detail}

    def status(self, project: str, mode: str) -> dict:
        hypotheses = self.conn.execute(
            """SELECT id, issue, parent, status, proposal FROM research_hypotheses
               WHERE project = ? AND mode = ? ORDER BY id DESC LIMIT 10""", (project, mode),
        )
        runs = self.conn.execute(
            "SELECT id, result FROM research_runs WHERE project = ? AND mode = ? ORDER BY id DESC LIMIT 5",
            (project, mode),
        )
        return {
            "project": project,
            "mode": mode,
            "runs": [{"id": row["id"], "stop": json.loads(row["result"])["stop"]} for row in runs],
            "hypotheses": [dict(row, proposal=json.loads(row["proposal"])) for row in hypotheses],
            "updates": [event for _, event in zip(range(15), self.updates(project, mode))],
        }
