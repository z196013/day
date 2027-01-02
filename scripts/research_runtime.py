"""Transactional scheduling, resource reservations and recovery for research cycles."""

from __future__ import annotations

import json
import hashlib
import sqlite3
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Protocol

from .research_domain import PROGRAM_PLAN_TOKENS, PROGRAM_SYNTHESIS_TOKENS
from .research_experiments import ExperimentPolicy, design_id, kernel_id, registration
from .research_governance import AuthorityError, Decision, GovernanceLog, RecoveryError, check_allocation, check_dispatch
from .research_memory import dump
from .research_policy import RESOURCES, Program, cycle_limits, methodology, next_plan
from .research_ports import BudgetExhausted, ResearchKnowledge
from .research_review import review_sources
from .research_trials import TrialArchive


LEASE_SECONDS = 900
PROBE_ACCOUNT = "@api-checks"  # Outside the namespace accepted for research projects.
PROBE_TOKENS = 2048


class TransactionalKnowledge(ResearchKnowledge, Protocol):
    conn: sqlite3.Connection


class Runtime:
    def __init__(self, store: TransactionalKnowledge, strategy: Callable = next_plan) -> None:
        self.store = store
        self.conn = store.conn
        self.strategy = strategy
        self.governance = GovernanceLog(self.conn)
        self.trials = TrialArchive(self.conn)
        self.owners: dict[str, str] = {}
        self.before_dispatch: Callable[[], None] | None = None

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

    def charge_probe(self, program: Program, operation: str, *, purpose: str = "diagnostic") -> dict | None:
        """Commit the entire confirmed one-shot charge before any network dispatch."""
        if purpose not in {"diagnostic", "directive"}:
            raise ValueError("Unknown one-shot purpose")
        ticket = "probe-" + uuid.UUID(operation).hex
        now = int(time.time())
        month = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m")
        charges = {"model_calls": 1, "output_tokens": PROBE_TOKENS}
        origin = self.conn.execute("SELECT goal,prior FROM research_projects WHERE id=?", (program.project,)).fetchone()
        if not origin or tuple(origin) != (program.goal, program.prior):
            raise AuthorityError("Probe requires the existing project ledger")
        self.store.project(PROBE_ACCOUNT, "API connection diagnostics", "", create=True)
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            existing = self.conn.execute("SELECT project,plan,config_digest,summary FROM research_ticks WHERE id=?", (ticket,)).fetchone()
            if existing:
                if (existing["project"] != PROBE_ACCOUNT or json.loads(existing["plan"])["origin"] != program.project
                        or json.loads(existing["plan"])["phase"] != purpose
                        or existing["config_digest"] != program.fingerprint):
                    raise AuthorityError("Probe confirmation belongs to another configuration")
                return json.loads(existing["summary"])
            usage = self.usage(month)
            for resource, cost in charges.items():
                if (usage["month"][resource] + cost > program.monthly[resource]
                        or usage["lifetime"][resource] + cost > program.lifetime[resource]):
                    raise BudgetExhausted("Insufficient remaining budget for diagnostic")
            if program.limits.api_calls < 1 or program.limits.api_tokens < PROBE_TOKENS:
                raise BudgetExhausted("Insufficient cycle allowance for diagnostic")
            attempt = self.conn.execute("SELECT coalesce(max(attempt),0)+1 FROM research_ticks WHERE project=? AND slot=?",
                                        (PROBE_ACCOUNT, now)).fetchone()[0]
            plan = {"phase": purpose, "origin": program.project, "allowance": charges}
            self.conn.execute("INSERT INTO research_ticks VALUES(?,?,?,?,?,?,?,?,?,?,?,NULL)",
                              (ticket, PROBE_ACCOUNT, now, attempt, "done", month, 0, program.fingerprint, dump(plan),
                               dump(charges), dump({"status": "indeterminate", "charged": True})))
            self.conn.execute("INSERT INTO research_resource_events(tick,created_at,charges,detail) VALUES(?,?,?,?)",
                              (ticket, now, dump(charges), dump({"phase": "confirmed_inference_probe" if purpose == "diagnostic" else "confirmed_directive", "origin": program.project})))
        return None

    def finish_probe(self, operation: str, receipt: dict) -> None:
        ticket = "probe-" + uuid.UUID(operation).hex
        with self.conn:
            self.conn.execute("UPDATE research_ticks SET summary=? WHERE id=? AND project=?",
                              (dump(receipt), ticket, PROBE_ACCOUNT))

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
                        AND t.month=? AND t.lease_until<=? AND t.slot>=? AND t.attempt+s.resumes<?
                        ORDER BY t.slot DESC LIMIT 1""",
                        (program.project, program.fingerprint, month, now, slot - window, program.retry_limit)).fetchone()
            if resumable:
                ticket = resumable["id"]
                self.conn.execute("UPDATE research_sessions SET resumes=resumes+1 WHERE tick=?", (ticket,))
                self.conn.execute("UPDATE research_ticks SET state='reserved', lease_until=? WHERE id=?",
                                  (now + LEASE_SECONDS, ticket))
                plan = json.loads(resumable["plan"])
                return {"status": "reserved", "resumed": True, "ticket": ticket, "project": program.project,
                        "slot": resumable["slot"], "phase": plan["phase"], "allowance": plan["allowance"]}
            self.conn.execute("""UPDATE research_ticks SET state='abandoned', summary=?
                                 WHERE project=? AND state IN ('reserved', 'running') AND lease_until<=?""",
                              (dump({"outcome": "interrupted", "reason": "expired_lease"}), program.project, now))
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
            plan = self.strategy(program, memory, [row for row in history if row["state"] == "done"], remaining.copy())
            rules = methodology()
            phase = rules["phases"].get(plan["phase"])
            if not phase or plan["rules"] != phase["rules"] or plan["methodology_version"] != rules["version"]:
                raise AuthorityError("Strategy references an unapproved phase or methodology")
            maximums, pdf_maximum = cycle_limits(program, plan["phase"], phase)
            check_allocation(plan, remaining, maximums, pdf_maximum, program.experiments.wall_seconds, program.experiments.enabled)
            plan["permissions"] = {"sources": list(program.providers), "recipes": list(program.experiments.schema()),
                                   "wall_seconds": program.experiments.wall_seconds}
            limits = plan["limits"]
            enough = (limits["api_calls"] >= 2 and limits["api_tokens"] >= program.planning_tokens + program.synthesis_tokens
                      and limits["queries"] > 0)
            ticket = uuid.uuid4().hex
            status = "reserved" if enough else "done"
            outcome = "monitoring" if plan["phase"] == "monitor" else "budget_exhausted"
            summary = {} if enough else {"outcome": outcome, "reason": plan["reason"] if outcome == "monitoring" else "cannot_reserve_cycle"}
            self.conn.execute("""INSERT INTO research_ticks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)""",
                              (ticket, program.project, slot, attempt, status, month, now + LEASE_SECONDS,
                               program.fingerprint, dump(plan), dump(dict.fromkeys(RESOURCES, 0)), dump(summary)))
            self.governance.record(ticket, Decision.STRATEGY, {"phase": plan["phase"], "reason": plan["reason"],
                                   "methodology_version": plan["methodology_version"], "config_sha256": program.fingerprint,
                                   "allowance": plan["allowance"], "feedback_event": plan["feedback_event"]})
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

    def relinquish(self, ticket: str) -> None:
        """Cooperative desktop stop between effects. Preserve the reservation and receipts."""
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            self.require_lease(ticket, int(time.time()))
            self.conn.execute("UPDATE research_ticks SET lease_until=? WHERE id=?", (int(time.time()), ticket))

    def bind(self, ticket: str, identity: str, snapshot: Callable[[], dict]) -> tuple[dict, int]:
        """Freeze the initial inputs so replay is unaffected by newly imported observations."""
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            self.require_lease(ticket, int(time.time()))
            existing = self.conn.execute("SELECT * FROM research_sessions WHERE tick=?", (ticket,)).fetchone()
            if not existing:
                initial = snapshot()
                self.conn.execute("INSERT INTO research_sessions VALUES (?,?,?,0,?)",
                                  (ticket, identity, dump(initial), self.owners[ticket]))
                return initial, 0
            if existing["identity"] == identity:
                return json.loads(existing["snapshot"]), existing["resumes"]
            # Retain the previous receipts and charge the full abandoned allowance.
            self.conn.execute("UPDATE research_ticks SET state='abandoned',summary=? WHERE id=?",
                              (dump({"outcome": "interrupted", "reason": "execution_version_changed"}), ticket))
        raise RecoveryError("The reserved cycle was created by a different execution or model configuration")

    def require_lease(self, ticket: str, now: int) -> sqlite3.Row:
        row = self.conn.execute("""SELECT t.used,t.plan,t.month,t.project,s.owner FROM research_ticks t
             LEFT JOIN research_sessions s ON t.id=s.tick WHERE t.id=? AND t.state='running' AND t.lease_until>?""",
                                (ticket, now)).fetchone()
        if row is None or ticket not in self.owners or (row["owner"] is not None and row["owner"] != self.owners[ticket]):
            raise RecoveryError("The research cycle lease has expired or changed owners")
        return row

    def debit(self, ticket: str, charges: dict[str, int], detail: dict | None = None, now: int | None = None) -> None:
        now = int(time.time()) if now is None else now
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            self.charge(ticket, self.require_lease(ticket, now), charges, detail or {}, now)

    def charge(self, ticket: str, row: sqlite3.Row, charges: dict, detail: dict, now: int) -> None:
        if row["month"] != datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m"):
            raise RecoveryError("A prior month's reservation may not pay for a new dispatch")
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
        lease = self.require_lease(ticket, int(time.time()))
        attached, _ = self.draft(ticket)
        if attached != run_id:
            raise AuthorityError("Completion requires the same investigation attached to this cycle")
        if run_id is not None:
            self.reviewed_registration(ticket, lease["project"], run_id)
        updated = self.conn.execute("""UPDATE research_ticks SET state='done', summary=?, run_id=?
                                      WHERE id=? AND state='running'""", (dump(summary), run_id, ticket))
        if updated.rowcount != 1:
            raise ValueError("The research cycle lease was lost before completion")
        self.governance.record(ticket, Decision.COMPLETION, {"outcome": summary["outcome"], "run": run_id})
        # The saved run has its own trace. Keep receipts only while they can be replayed.
        self.conn.execute("DELETE FROM research_effects WHERE tick=?", (ticket,))
        self.conn.execute("UPDATE research_sessions SET snapshot='{}' WHERE tick=?", (ticket,))

    def attach(self, ticket: str, run_id: str, summary: dict) -> None:
        lease = self.require_lease(ticket, int(time.time()))
        self.reviewed_registration(ticket, lease["project"], run_id)
        changed = self.conn.execute("UPDATE research_ticks SET run_id=?, summary=? WHERE id=? AND run_id IS NULL",
                                   (run_id, dump(summary), ticket))
        if changed.rowcount != 1:
            raise RecoveryError("The cycle already has a research draft")

    def draft(self, ticket: str) -> tuple[str | None, dict]:
        row = self.conn.execute("SELECT run_id,summary FROM research_ticks WHERE id=?", (ticket,)).fetchone()
        return row["run_id"], json.loads(row["summary"])

    def reviewed_registration(self, ticket: str, project: str, run_id: str) -> dict | None:
        science = self.governance.find(ticket, Decision.SCIENCE)
        run = self.store.saved_run(project, run_id)
        proposal = self.store.registration(project, run_id)
        if (not science or not run or run.get("cycle") != ticket or proposal != run.get("proposal")
                or science != asdict(review_sources(run))):
            raise AuthorityError("A scientific receipt must match this cycle, registration and source evidence")
        return proposal

    def check_trial(self, ticket: str, lease: sqlite3.Row, permit: dict) -> None:
        """Verify the independent review, stored design and authority inside the dispatch transaction."""
        hypothesis, wall, recipe = permit["hypothesis"], permit["wall_seconds"], permit["recipe"]
        attached, _ = self.draft(ticket)
        plan = json.loads(lease["plan"])
        allowance = plan["allowance"]
        if attached != hypothesis or allowance.get("experiment_attempts", 0) < 2 or allowance.get("experiment_seconds", 0) < 2 * wall:
            raise AuthorityError("Experiment requires an attached registration and a two-process allowance")
        permissions = plan.get("permissions", {})
        if recipe not in permissions.get("recipes", []) or wall != permissions.get("wall_seconds"):
            raise AuthorityError("Experiment outside the locally configured permissions")
        proposal = self.reviewed_registration(ticket, lease["project"], hypothesis)
        if not proposal:
            raise AuthorityError("An experiment requires a reviewed hypothesis")
        automation = proposal.get("automation", {})
        spec = automation.get("spec")
        valid = registration(proposal, spec, ExperimentPolicy(True, (recipe,), wall))
        kernel = kernel_id()
        if (valid.get("status") != "registered" or valid != automation or permit["kernel_sha256"] != kernel
                or permit["design"] != design_id(spec, kernel)):
            raise AuthorityError("Experiment differs from the approved registration")

    def permit_trial(self, ticket: str, hypothesis: str, design: str, wall: int, recipe: str, kernel: str) -> None:
        detail = {"hypothesis": hypothesis, "design": design, "wall_seconds": wall, "recipe": recipe, "kernel_sha256": kernel}
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            lease = self.require_lease(ticket, int(time.time()))
            self.check_trial(ticket, lease, detail)
            prior = self.governance.find(ticket, Decision.TRIAL)
            if prior is None:
                self.governance.record(ticket, Decision.TRIAL, detail)
            elif prior != detail:
                raise AuthorityError("Cycle already authorized another registered experiment")


class Journal:
    def __init__(self, runtime: Runtime, ticket: str, checkpoint: Callable[[], None] | None = None) -> None:
        self.runtime, self.ticket, self.checkpoint = runtime, ticket, checkpoint
        self.conn = runtime.conn

    def sync(self) -> None:
        if self.checkpoint is not None:
            self.checkpoint()

    def begin(self, kind: str, ordinal: int, request: object, charges: dict, detail: dict) -> dict | None:
        """Commit the debit and its dispatch marker together, before touching a provider."""
        check_dispatch(kind, ordinal, charges)
        if self.runtime.before_dispatch is not None:
            self.runtime.before_dispatch()
        key = hashlib.sha256(json.dumps(request, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()
        now = int(time.time())
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            row = self.runtime.require_lease(self.ticket, now)
            if kind == "search" and detail.get("source") not in json.loads(row["plan"]).get("permissions", {}).get("sources", []):
                raise AuthorityError("Retrieval source is outside the authorized plan")
            if kind == "experiment":
                permit = self.runtime.governance.find(self.ticket, Decision.TRIAL)
                if (not permit or request != [permit["hypothesis"], permit["design"], permit["wall_seconds"]]
                        or detail.get("recipe") != permit["recipe"] or charges["experiment_seconds"] != permit["wall_seconds"]
                        or ordinal not in (1, 2)):
                    raise AuthorityError("Experiment dispatch differs from the approved design")
                self.runtime.check_trial(self.ticket, row, permit)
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
