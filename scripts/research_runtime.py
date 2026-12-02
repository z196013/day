"""Transactional scheduling, resource reservations and recovery for research cycles."""

from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone

from .research_memory import ResearchStore, dump
from .research_policy import RESOURCES, Program, next_plan
from .research_sources import BudgetExhausted


SCHEMA = """
CREATE TABLE IF NOT EXISTS research_ticks (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL REFERENCES research_projects(id),
    slot INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('reserved', 'running', 'done', 'abandoned')),
    month TEXT NOT NULL,
    lease_until INTEGER NOT NULL,
    config_digest TEXT NOT NULL,
    plan TEXT NOT NULL,
    used TEXT NOT NULL,
    summary TEXT NOT NULL,
    run_id TEXT REFERENCES research_runs(id),
    UNIQUE (project, slot, attempt)
);
CREATE INDEX IF NOT EXISTS research_tick_project ON research_ticks(project, slot DESC);
CREATE TABLE IF NOT EXISTS research_resource_events (
    id INTEGER PRIMARY KEY,
    tick TEXT NOT NULL REFERENCES research_ticks(id),
    created_at INTEGER NOT NULL,
    charges TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS research_resource_tick ON research_resource_events(tick, id);
"""
LEASE_SECONDS = 900


class Runtime:
    def __init__(self, store: ResearchStore) -> None:
        self.store = store
        self.conn = store.conn
        self.conn.executescript(SCHEMA)

    def usage(self, month: str) -> dict[str, dict[str, int]]:
        lifetime = dict.fromkeys(RESOURCES, 0)
        monthly = lifetime.copy()
        for row in self.conn.execute("SELECT state, month, plan, used FROM research_ticks"):
            # A dead runner may have spent its entire remotely saved reservation.
            charged = json.loads(row["used"]) if row["state"] == "done" else json.loads(row["plan"])["allowance"]
            for field in RESOURCES:
                lifetime[field] += charged[field]
                if row["month"] == month:
                    monthly[field] += charged[field]
        return {"month": monthly, "lifetime": lifetime}

    def history(self, project: str, limit: int = 12) -> list[dict]:
        rows = self.conn.execute("""SELECT id, slot, attempt, state, month, plan, used, summary, run_id
                                  FROM research_ticks WHERE project=? ORDER BY slot DESC, attempt DESC LIMIT ?""",
                                 (project, limit))
        return [{**dict(row), **json.loads(row["summary"]), "plan": json.loads(row["plan"]),
                 "used": json.loads(row["used"])} for row in rows]

    def reserve(self, program: Program, now: int | None = None) -> dict:
        now = int(time.time()) if now is None else now
        window = program.interval_hours * 3_600
        slot = now // window * window
        month = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m")
        self.store.project(program.project, program.goal, program.prior, create=True)
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            self.conn.execute("""UPDATE research_ticks SET state='abandoned', summary=?
                                 WHERE state IN ('reserved', 'running') AND lease_until<=?""",
                              (dump({"outcome": "interrupted", "reason": "expired_lease"}), now))
            history = self.history(program.project)
            if self.conn.execute("SELECT 1 FROM research_ticks WHERE project=? AND state IN ('reserved', 'running')",
                                 (program.project,)).fetchone():
                return {"status": "busy", "project": program.project}
            previous = history[0] if history and history[0]["slot"] == slot else None
            if previous and previous["state"] == "done":
                return {"status": "already_completed", "project": program.project, "slot": slot}
            if previous and previous["attempt"] >= program.retry_limit:
                return {"status": "retry_limit", "project": program.project, "slot": slot}
            attempt = previous["attempt"] + 1 if previous else 1
            usage = self.usage(month)
            remaining = {key: max(0, min(program.monthly[key] - usage["month"][key],
                                         program.lifetime[key] - usage["lifetime"][key])) for key in RESOURCES}
            memory = self.store.snapshot(program.project, "method", long_term=True)
            plan = next_plan(program, memory, [row for row in history if row["state"] == "done"], remaining)
            limits = plan["limits"]
            enough = limits["api_calls"] >= 2 and limits["api_tokens"] >= 4_900 and limits["queries"] > 0
            ticket = uuid.uuid4().hex
            status = "reserved" if enough else "done"
            summary = {} if enough else {"outcome": "budget_exhausted", "reason": "cannot_reserve_cycle"}
            self.conn.execute("""INSERT INTO research_ticks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)""",
                              (ticket, program.project, slot, attempt, status, month, now + LEASE_SECONDS,
                               program.fingerprint, dump(plan), dump(dict.fromkeys(RESOURCES, 0)), dump(summary)))
            return {"status": status if enough else "budget_exhausted", "ticket": ticket, "project": program.project,
                    "slot": slot, "phase": plan["phase"], "allowance": plan["allowance"]}

    def start(self, ticket: str, program: Program, now: int | None = None) -> dict:
        now = int(time.time()) if now is None else now
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            row = self.conn.execute("""SELECT plan FROM research_ticks WHERE id=? AND project=? AND config_digest=?
                                      AND state='reserved' AND lease_until>?""",
                                    (ticket, program.project, program.fingerprint, now)).fetchone()
            if row is None:
                raise ValueError("Research cycle reservation is missing, expired, already used or for different settings")
            self.conn.execute("UPDATE research_ticks SET state='running', lease_until=? WHERE id=?",
                              (now + LEASE_SECONDS, ticket))
            return json.loads(row["plan"])

    def debit(self, ticket: str, charges: dict[str, int], detail: dict | None = None, now: int | None = None) -> None:
        now = int(time.time()) if now is None else now
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            row = self.conn.execute("SELECT used, plan FROM research_ticks WHERE id=? AND state='running' AND lease_until>?",
                                    (ticket, now)).fetchone()
            if row is None:
                raise BudgetExhausted("The research cycle lease has expired")
            used = json.loads(row["used"])
            allowance = json.loads(row["plan"])["allowance"]
            for key, value in charges.items():
                if key not in RESOURCES or type(value) is not int or value < 1:
                    raise ValueError("Invalid resource debit")
                used[key] += value
                if used[key] > allowance[key]:
                    raise BudgetExhausted(f"Reserved {key} allowance exhausted")
            self.conn.execute("UPDATE research_ticks SET used=?, lease_until=? WHERE id=?",
                              (dump(used), now + LEASE_SECONDS, ticket))
            self.conn.execute("INSERT INTO research_resource_events(tick, created_at, charges, detail) VALUES (?, ?, ?, ?)",
                              (ticket, now, dump(charges), dump(detail or {})))

    def finalize(self, ticket: str, summary: dict, run_id: str | None = None) -> None:
        """Called within the same transaction as the research result, if there is one."""
        updated = self.conn.execute("""UPDATE research_ticks SET state='done', summary=?, run_id=?
                                      WHERE id=? AND state='running'""", (dump(summary), run_id, ticket))
        if updated.rowcount != 1:
            raise ValueError("The research cycle lease was lost before completion")
