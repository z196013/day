"""SQLite memory for reviewable proposals, experiment results, and search runs."""

from __future__ import annotations

import json
import hashlib
import math
import sqlite3
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from .research_domain import Memory
from .research_schema import migrate


DEFAULT_GOAL = "为水下图像增强寻找能跨水体泛化的色偏校正与复原方法，并形成可验证的研究假设。"


def dump(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


class ResearchStore:
    def __init__(self, path: Path | None) -> None:
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(":memory:" if path is None else path, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        try:
            migrate(self.conn)
        except BaseException:
            self.conn.close()
            raise

    def __enter__(self) -> ResearchStore:
        return self

    def __exit__(self, *_: object) -> None:
        self.conn.close()

    def saved_run(self, project: str, run_id: str | None = None) -> dict | None:
        row = self.conn.execute("""SELECT result FROM research_runs WHERE project=? AND mode='method'
                                   AND (? IS NULL OR id=?) ORDER BY id DESC LIMIT 1""", (project, run_id, run_id)).fetchone()
        return json.loads(row["result"]) if row else None

    def registration(self, project: str, hypothesis: str) -> dict | None:
        row = self.conn.execute("SELECT proposal FROM research_hypotheses WHERE project=? AND id=?",
                                (project, hypothesis)).fetchone()
        return json.loads(row["proposal"]) if row else None

    def finish_run(self, result: dict, on_saved: Callable[[], None]) -> None:
        """Attach final proof and close its ticket as a single transaction."""
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            changed = self.conn.execute("UPDATE research_runs SET result=? WHERE id=? AND project=? AND mode=?",
                                        (dump(result), result["id"], result["project"], result["mode"]))
            if changed.rowcount != 1:
                raise ValueError("Finalization requires the matching saved investigation")
            on_saved()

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

    def snapshot(self, project: str, mode: str, *, long_term: bool = False) -> Memory:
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
        if long_term:
            for row in self.conn.execute(
                "SELECT paper_key FROM research_seen WHERE project=? AND mode=? ORDER BY last_run DESC LIMIT 50000",
                (project, mode),
            ):
                memory.seen_keys.add(row["paper_key"])
            rows = self.conn.execute(
                """SELECT f.issue, f.detail, h.status, f.hypothesis FROM research_findings f
                   JOIN research_hypotheses h ON f.hypothesis=h.id
                   WHERE f.project=? AND f.mode=?
                   ORDER BY (f.issue=?) DESC, f.hypothesis DESC LIMIT 12""", (project, mode, memory.last_focus),
            )
            for row in rows:
                item = json.loads(row["detail"])
                memory.findings.append({"issue": row["issue"], "hypothesis": row["hypothesis"],
                                        "hypothesis_status": row["status"], "role": item["relation"],
                                        "quote": item["quote"][:200], "paper": item["title"][:140], "url": item["url"]})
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

    def reviewed_papers(self, project: str, issue: str, maximum: int = 3) -> list[dict]:
        """Recover the cited passages, without inheriting the prior hypothesis judgement."""
        rows = self.conn.execute("""SELECT h.id, h.status, h.proposal, r.result FROM research_hypotheses h
                                  JOIN research_runs r ON r.id=h.id
                                  WHERE h.project=? AND h.mode='method' AND h.issue=?
                                  ORDER BY h.id DESC LIMIT 3""", (project, issue))
        items = []
        seen: set[str] = set()
        for row in rows:
            citations = {item["id"]: item for item in json.loads(row["proposal"])["citations"]}
            for paper in json.loads(row["result"])["evidence"]:
                citation = citations.get(paper["id"])
                if not citation or not seen.isdisjoint(paper["keys"]):
                    continue
                if not paper.get("title") or not paper.get("abstract"):
                    continue
                # Use the original acquisition, even after several reuse cycles.
                origin = paper.get("origin_run", row["id"])
                items.append({**paper, "origin_run": origin, "prior_hypothesis_status": row["status"]})
                seen.update(paper["keys"])
                if len(items) == maximum:
                    return items
        return items

    def event(self, hypothesis: str, kind: str, detail: dict) -> None:
        self.conn.execute(
            "INSERT INTO research_updates(hypothesis, created_at, kind, detail) VALUES (?, ?, ?, ?)",
            (hypothesis, datetime.now(timezone.utc).isoformat(timespec="seconds"), kind, dump(detail)),
        )

    def save(self, result: dict, on_saved: Callable[[], None] | None = None) -> None:
        project, mode, run_id = result["project"], result["mode"], result["id"]
        proposal = result["proposal"]
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            if proposal:
                parent = self.conn.execute("SELECT status FROM research_hypotheses WHERE id=? AND project=? AND mode=? AND issue=?",
                                           (proposal["parent"], project, mode, proposal["issue"])).fetchone()
                if proposal["parent"] is not None and parent is None:
                    raise ValueError("Parent hypothesis is outside the current research line")
                proposal["id"] = run_id
            self.conn.execute("INSERT INTO research_runs VALUES (?, ?, ?, ?)", (run_id, project, mode, dump(result)))
            papers = {item["id"]: item for item in result["evidence"]}
            self.conn.executemany(
                """INSERT INTO research_seen VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(project, mode, paper_key) DO UPDATE SET last_run=MAX(last_run, excluded.last_run)""",
                ((project, mode, key, run_id, run_id) for key in {key for paper in papers.values() for key in paper["keys"]}),
            )
            if proposal:
                self.conn.execute(
                    "INSERT INTO research_hypotheses VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (run_id, project, mode, proposal["issue"], proposal["parent"], "proposed", dump(proposal)),
                )
                self.event(run_id, "proposal", {"parent": proposal["parent"],
                           "before": parent["status"] if parent else None, "after": "proposed",
                           "reason": proposal["update_reason"]})
                for citation in proposal.get("citations", []):
                    paper = papers.get(citation["id"])
                    if paper is None:
                        continue
                    identity = next((key for key in paper["keys"] if key.startswith(("doi:", "arxiv:"))), paper["keys"][0])
                    fingerprint = hashlib.sha256(dump([identity, citation["relation"], citation["quote"]]).encode()).hexdigest()
                    detail = {**citation, "title": paper["title"], "url": paper["url"], "paper_key": identity}
                    self.conn.execute("""INSERT INTO research_findings VALUES (?, ?, ?, ?, ?, ?)
                                       ON CONFLICT(project, mode, issue, fingerprint) DO UPDATE SET
                                       hypothesis=excluded.hypothesis, detail=excluded.detail""",
                                      (project, mode, proposal["issue"], fingerprint, run_id, dump(detail)))
            if on_saved is not None:
                on_saved()

    def feedback(self, hypothesis: str, kind: str, note: str, *,
                 judgment: str = "", value: float | None = None, reference: str = "", provenance: dict | None = None,
                 on_recorded: Callable[[dict], None] | None = None) -> dict:
        if kind not in {"review", "experiment"} or (kind == "review" and judgment not in {"revise", "prioritize", "deprioritize"}):
            raise ValueError("Unsupported practice-feedback decision")
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            row = self.conn.execute(
                "SELECT status, proposal FROM research_hypotheses WHERE id = ?", (hypothesis,),
            ).fetchone()
            if row is None:
                raise ValueError(f"Unknown hypothesis: {hypothesis}. Use status to find a saved hypothesis ID.")
            before = after = row["status"]
            detail = {"note": note, "reference": reference, "before": before}
            if provenance is not None:
                prior = self.conn.execute("SELECT detail FROM research_imports WHERE hypothesis=? AND fingerprint=?",
                                          (hypothesis, provenance["fingerprint"])).fetchone()
                if prior:
                    outcome = {"hypothesis": hypothesis, "kind": kind, "duplicate": True, **json.loads(prior["detail"])}
                    if on_recorded:
                        on_recorded(outcome)
                    return outcome
                if kind != "experiment" or provenance["metric"] != json.loads(row["proposal"])["test"]["metric"]:
                    raise ValueError("The observation does not use the registered hypothesis metric")
                detail["provenance"] = provenance
            if kind == "review":
                detail["outcome"] = judgment
            else:
                test = json.loads(row["proposal"])["test"]
                detail["measurement_source"] = provenance["metric_source"] if provenance else "operator_reported"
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
            if provenance is not None:
                self.conn.execute("INSERT INTO research_imports VALUES (?, ?, ?)",
                                  (hypothesis, provenance["fingerprint"], dump(detail)))
            outcome = {"hypothesis": hypothesis, "kind": kind, **detail}
            if on_recorded:
                on_recorded(outcome)
        return outcome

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
            "runs": [{"id": row["id"], "stop": result["stop"], "outcome": result.get("outcome")}
                     for row in runs for result in [json.loads(row["result"])]],
            "hypotheses": [dict(row, proposal=json.loads(row["proposal"])) for row in hypotheses],
            "updates": [event for _, event in zip(range(15), self.updates(project, mode))],
        }
