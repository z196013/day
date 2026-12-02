"""Transactional scheduling, resource reservations and recovery for research cycles."""

from __future__ import annotations

import json
import hashlib
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timezone

from .research_memory import ResearchStore, dump
from .research_policy import RESOURCES, Program, next_plan
from .research_explore import PROGRAM_PLAN_TOKENS, PROGRAM_SYNTHESIS_TOKENS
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
CREATE TABLE IF NOT EXISTS research_sessions (
    tick TEXT PRIMARY KEY REFERENCES research_ticks(id),
    identity TEXT NOT NULL,
    snapshot TEXT NOT NULL,
    resumes INTEGER NOT NULL DEFAULT 0,
    owner TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS research_effects (
    tick TEXT NOT NULL REFERENCES research_ticks(id),
    kind TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    identity TEXT NOT NULL,
    receipt TEXT,
    PRIMARY KEY (tick, kind, ordinal)
);
CREATE TABLE IF NOT EXISTS research_executed_trials (
    hypothesis TEXT PRIMARY KEY REFERENCES research_hypotheses(id),
    project TEXT NOT NULL REFERENCES research_projects(id),
    design TEXT NOT NULL,
    proof TEXT NOT NULL,
    UNIQUE(project, design)
);
"""
LEASE_SECONDS = 900


class RecoveryError(RuntimeError):
    """Stop work before another side effect when its durable state is uncertain."""


class Runtime:
    def __init__(self, store: ResearchStore) -> None:
        self.store = store
        self.conn = store.conn
        self.conn.executescript(SCHEMA)
        self.owners: dict[str, str] = {}

    def usage(self, month: str) -> dict[str, dict[str, int]]:
        lifetime = dict.fromkeys(RESOURCES, 0)
        monthly = lifetime.copy()
        for row in self.conn.execute("SELECT state, month, plan, used FROM research_ticks"):
            # A dead runner may have spent its entire remotely saved reservation.
            charged = json.loads(row["used"]) if row["state"] == "done" else json.loads(row["plan"])["allowance"]
            for field in RESOURCES:
                lifetime[field] += charged.get(field, 0)
                if row["month"] == month:
                    monthly[field] += charged.get(field, 0)
        return {"month": monthly, "lifetime": lifetime}

    def history(self, project: str, limit: int = 12) -> list[dict]:
        rows = self.conn.execute("""SELECT t.id, t.slot, t.attempt, t.state, t.month, t.plan, t.used, t.summary, t.run_id,
                                  COALESCE(s.resumes,0) AS resumes FROM research_ticks t LEFT JOIN research_sessions s
                                  ON t.id=s.tick WHERE t.project=? ORDER BY t.slot DESC, t.attempt DESC LIMIT ?""",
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
            if self.conn.execute("""SELECT 1 FROM research_ticks WHERE project=? AND state IN ('reserved', 'running')
                                 AND lease_until>?""", (program.project, now)).fetchone():
                return {"status": "busy", "project": program.project}
            resumable = self.conn.execute("""SELECT t.id, t.slot, t.plan, s.resumes FROM research_ticks t
                        JOIN research_sessions s ON s.tick=t.id
                        WHERE t.project=? AND t.config_digest=? AND t.state IN ('reserved','running')
                        AND t.lease_until<=? AND t.slot>=? AND t.attempt+s.resumes<?
                        ORDER BY t.slot DESC LIMIT 1""",
                        (program.project, program.fingerprint, now, slot - window, program.retry_limit)).fetchone()
            if resumable:
                ticket = resumable["id"]
                self.conn.execute("UPDATE research_sessions SET resumes=resumes+1 WHERE tick=?", (ticket,))
                self.conn.execute("UPDATE research_ticks SET state='reserved', lease_until=? WHERE id=?",
                                  (now + LEASE_SECONDS, ticket))
                plan = json.loads(resumable["plan"])
                return {"status": "reserved", "resumed": True, "ticket": ticket, "project": program.project,
                        "slot": resumable["slot"], "phase": plan["phase"], "allowance": plan["allowance"]}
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
            resumes = self.conn.execute("SELECT resumes FROM research_sessions WHERE tick=?", (previous["id"],)).fetchone() if previous else None
            if previous and previous["attempt"] + (resumes[0] if resumes else 0) >= program.retry_limit:
                return {"status": "retry_limit", "project": program.project, "slot": slot}
            attempt = previous["attempt"] + 1 if previous else 1
            usage = self.usage(month)
            remaining = {key: max(0, min(program.monthly.get(key, 0) - usage["month"][key],
                                         program.lifetime.get(key, 0) - usage["lifetime"][key])) for key in RESOURCES}
            memory = self.store.snapshot(program.project, "method", long_term=True)
            plan = next_plan(program, memory, [row for row in history if row["state"] == "done"], remaining)
            limits = plan["limits"]
            enough = (limits["api_calls"] >= 2 and limits["api_tokens"] >= PROGRAM_PLAN_TOKENS + PROGRAM_SYNTHESIS_TOKENS
                      and limits["queries"] > 0)
            ticket = uuid.uuid4().hex
            status = "reserved" if enough else "done"
            outcome = "monitoring" if plan["phase"] == "monitor" else "budget_exhausted"
            summary = {} if enough else {"outcome": outcome, "reason": plan["reason"] if outcome == "monitoring" else "cannot_reserve_cycle"}
            self.conn.execute("""INSERT INTO research_ticks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)""",
                              (ticket, program.project, slot, attempt, status, month, now + LEASE_SECONDS,
                               program.fingerprint, dump(plan), dump(dict.fromkeys(RESOURCES, 0)), dump(summary)))
            return {"status": status if enough else outcome, "ticket": ticket, "project": program.project,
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
            owner = uuid.uuid4().hex
            self.conn.execute("UPDATE research_ticks SET state='running', lease_until=? WHERE id=?",
                              (now + LEASE_SECONDS, ticket))
            self.conn.execute("UPDATE research_sessions SET owner=? WHERE tick=?", (owner, ticket))
            self.owners[ticket] = owner
            return json.loads(row["plan"])

    def bind(self, ticket: str, identity: str, snapshot: Callable[[], dict]) -> tuple[dict, int]:
        """Freeze the initial inputs so replay is unaffected by newly imported observations."""
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            self.require_lease(ticket, int(time.time()))
            existing = self.conn.execute("SELECT * FROM research_sessions WHERE tick=?", (ticket,)).fetchone()
            if existing:
                if existing["identity"] != identity:
                    raise RecoveryError("The reserved cycle was created by a different execution or model configuration")
                return json.loads(existing["snapshot"]), existing["resumes"]
            initial = snapshot()
            self.conn.execute("INSERT INTO research_sessions VALUES (?,?,?,0,?)",
                              (ticket, identity, dump(initial), self.owners[ticket]))
            return initial, 0

    def require_lease(self, ticket: str, now: int) -> sqlite3.Row:
        row = self.conn.execute("""SELECT t.used,t.plan,s.owner FROM research_ticks t
             LEFT JOIN research_sessions s ON t.id=s.tick WHERE t.id=? AND t.state='running' AND t.lease_until>?""",
                                (ticket, now)).fetchone()
        if row is None or (row["owner"] is not None and row["owner"] != self.owners.get(ticket)):
            raise RecoveryError("The research cycle lease has expired or changed owners")
        return row

    def debit(self, ticket: str, charges: dict[str, int], detail: dict | None = None, now: int | None = None) -> None:
        now = int(time.time()) if now is None else now
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            self.charge(ticket, self.require_lease(ticket, now), charges, detail or {}, now)

    def charge(self, ticket: str, row: sqlite3.Row, charges: dict, detail: dict, now: int) -> None:
        used = json.loads(row["used"])
        allowance = json.loads(row["plan"])["allowance"]
        for key, value in charges.items():
            if key not in RESOURCES or type(value) is not int or value < 1:
                raise ValueError("Invalid resource debit")
            used[key] = used.get(key, 0) + value
            if used[key] > allowance.get(key, 0):
                raise BudgetExhausted(f"Reserved {key} allowance exhausted")
        self.conn.execute("UPDATE research_ticks SET used=?, lease_until=? WHERE id=?",
                          (dump(used), now + LEASE_SECONDS, ticket))
        self.conn.execute("INSERT INTO research_resource_events(tick, created_at, charges, detail) VALUES (?, ?, ?, ?)",
                          (ticket, now, dump(charges), dump(detail)))

    def finalize(self, ticket: str, summary: dict, run_id: str | None = None) -> None:
        """Called within the same transaction as the research result, if there is one."""
        self.require_lease(ticket, int(time.time()))
        updated = self.conn.execute("""UPDATE research_ticks SET state='done', summary=?, run_id=?
                                      WHERE id=? AND state='running'""", (dump(summary), run_id, ticket))
        if updated.rowcount != 1:
            raise ValueError("The research cycle lease was lost before completion")
        # The saved run has its own trace. Keep receipts only while they can be replayed.
        self.conn.execute("DELETE FROM research_effects WHERE tick=?", (ticket,))
        self.conn.execute("UPDATE research_sessions SET snapshot='{}' WHERE tick=?", (ticket,))

    def attach(self, ticket: str, run_id: str, summary: dict) -> None:
        self.require_lease(ticket, int(time.time()))
        changed = self.conn.execute("UPDATE research_ticks SET run_id=?, summary=? WHERE id=? AND run_id IS NULL",
                                   (run_id, dump(summary), ticket))
        if changed.rowcount != 1:
            raise RecoveryError("The cycle already has a research draft")


class Journal:
    def __init__(self, runtime: Runtime, ticket: str, checkpoint: Callable[[], None] | None = None) -> None:
        self.runtime, self.ticket, self.checkpoint = runtime, ticket, checkpoint
        self.conn = runtime.conn

    def sync(self) -> None:
        if self.checkpoint is not None:
            self.checkpoint()

    def begin(self, kind: str, ordinal: int, request: object, charges: dict, detail: dict) -> dict | None:
        """Commit the debit and its dispatch marker together, before touching a provider."""
        key = hashlib.sha256(json.dumps(request, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()
        now = int(time.time())
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            row = self.runtime.require_lease(self.ticket, now)
            saved = self.conn.execute("SELECT identity,receipt FROM research_effects WHERE tick=? AND kind=? AND ordinal=?",
                                      (self.ticket, kind, ordinal)).fetchone()
            if saved is not None:
                if saved["identity"] != key:
                    raise RecoveryError("Replay did not match the reserved request")
                return json.loads(saved["receipt"]) if saved["receipt"] is not None else {"interrupted": True}
            self.runtime.charge(self.ticket, row, charges, {"effect": kind, "ordinal": ordinal, **detail}, now)
            self.conn.execute("INSERT INTO research_effects VALUES (?,?,?,?,NULL)", (self.ticket, kind, ordinal, key))
        self.sync()
        return None

    def complete(self, kind: str, ordinal: int, receipt: dict) -> None:
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            self.runtime.require_lease(self.ticket, int(time.time()))
            updated = self.conn.execute("""UPDATE research_effects SET receipt=?
                        WHERE tick=? AND kind=? AND ordinal=? AND receipt IS NULL""",
                        (dump(receipt), self.ticket, kind, ordinal))
            if updated.rowcount != 1:
                raise RecoveryError("The receipt was already committed or its dispatch is missing")
        if kind in {"model", "experiment"}:
            self.sync()
