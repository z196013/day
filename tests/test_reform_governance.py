"""Compatibility, isolation and authority contracts for the formal deployment."""

import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from threading import Barrier

from scripts.research_governance import AuthorityError, Decision, RecoveryError, implementation_digest
from scripts.research_memory import ResearchStore
from scripts.research_policy import Program, ROOT, next_plan
from scripts.research_ports import ResearchKnowledge
from scripts.research_review import review_sources
from scripts.research_runtime import Journal, LEASE_SECONDS, Runtime


class GovernmentTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "state.sqlite3"
        self.program = Program.load(ROOT / "examples/research-program.toml")

    def test_draft_and_attachment_roll_back_together(self):
        with ResearchStore(self.path) as store:
            store.project("study", "public question", "", create=True)
            draft = {"id": "r1", "project": "study", "mode": "method", "proposal": None,
                     "issue": "q", "issues": [], "searches": [], "evidence": []}

            def lose_lease():
                raise RuntimeError("fixture: competing owner")

            with self.assertRaisesRegex(RuntimeError, "competing owner"):
                store.save(draft, lose_lease)
            self.assertEqual(store.conn.execute("SELECT COUNT(*) FROM research_runs").fetchone()[0], 0)

    def test_legacy_memory_is_opened_in_place_and_keeps_json_bytes(self):
        original = '{"historical":  "original spacing"}'
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE research_projects(id TEXT PRIMARY KEY,goal TEXT NOT NULL,prior TEXT NOT NULL);
                CREATE TABLE research_runs(id TEXT PRIMARY KEY,project TEXT NOT NULL REFERENCES research_projects(id),
                                           mode TEXT NOT NULL,result TEXT NOT NULL);
                INSERT INTO research_projects VALUES ('study','legacy goal','legacy prior');
            """)
            db.execute("INSERT INTO research_runs VALUES ('old','study','method',?)", (original,))
        for _ in range(2):
            with ResearchStore(self.path) as store:
                Runtime(store)
                self.assertEqual(store.project("study"), ("legacy goal", "legacy prior"))
                self.assertEqual(store.conn.execute("SELECT result FROM research_runs").fetchone()[0], original)
                self.assertEqual(store.conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_finished_search_replays_without_a_second_debit(self):
        with ResearchStore(self.path) as store:
            runtime = Runtime(store)
            ticket = runtime.reserve(self.program)["ticket"]
            runtime.start(ticket, self.program)
            runtime.bind(ticket, "pinned", lambda: {"initial": True})
            journal = Journal(runtime, ticket)
            args = ("search", 1, ["public concept"], {"search_attempts": 1}, {"source": "catalog"})
            self.assertIsNone(journal.begin(*args))
            journal.complete("search", 1, {"papers": [], "ok": True})
            self.assertEqual(journal.begin(*args), {"papers": [], "ok": True})
            self.assertEqual(runtime.history(self.program.project)[0]["used"]["search_attempts"], 1)

    def test_audit_rejects_unauthorized_or_undercharged_operations_before_spend(self):
        with ResearchStore(self.path) as store:
            self.assertIsInstance(store, ResearchKnowledge)
            runtime = Runtime(store)
            ticket = runtime.reserve(self.program)["ticket"]
            runtime.start(ticket, self.program)
            journal = Journal(runtime, ticket)
            cases = [
                ("model", {"model_calls": 1}, {}),
                ("search", {"search_attempts": 1}, {"source": "unconfigured"}),
                ("pdf", {"pdf_requests": True}, {}),
                ("experiment", {"experiment_attempts": 1, "experiment_seconds": 1}, {}),
                ("execute_command", {"model_calls": 1}, {}),
            ]
            for kind, charge, detail in cases:
                with self.subTest(kind=kind), self.assertRaises(AuthorityError):
                    journal.begin(kind, 1, {}, charge, detail)
            self.assertFalse(any(runtime.history(self.program.project)[0]["used"].values()))
            self.assertEqual(store.conn.execute("SELECT COUNT(*) FROM research_effects").fetchone()[0], 0)

    def test_strategy_cannot_expand_budget_or_authorize_an_experiment(self):
        def overreach(program, memory, history, resources):
            plan = next_plan(program, memory, history, resources)
            plan["allowance"]["experiment_attempts"] = 2
            plan["allowance"]["experiment_seconds"] = 8
            return plan

        with ResearchStore(self.path) as store:
            runtime = Runtime(store, strategy=overreach)
            with self.assertRaises(AuthorityError):
                runtime.reserve(self.program)
            self.assertEqual(runtime.history(self.program.project), [])

    def test_append_only_decisions_do_not_claim_a_retroactive_approval(self):
        with ResearchStore(self.path) as store:
            runtime = Runtime(store)
            ticket = runtime.reserve(self.program)["ticket"]
            recorded = runtime.governance.history(self.program.project)
            self.assertEqual([row["kind"] for row in recorded], [Decision.STRATEGY.value])
            self.assertEqual(recorded[0]["detail"]["config_sha256"], self.program.fingerprint)
            self.assertIsNone(runtime.governance.find(ticket, Decision.SCIENCE))
            for statement in ("UPDATE research_governance_events SET actor='execution'",
                              "DELETE FROM research_governance_events",
                              "INSERT OR REPLACE INTO research_governance_events SELECT * FROM research_governance_events"):
                with self.subTest(statement=statement), self.assertRaises(sqlite3.IntegrityError), store.conn:
                    store.conn.execute(statement)

    def test_strategy_cannot_spend_unused_lifetime_quota_outside_the_cycle_ceiling(self):
        cases = [("model_calls", "api_calls"), ("output_tokens", "api_tokens"),
                 ("search_attempts", "queries"), ("pdf_requests", None), (None, "rounds"), (None, "hits")]
        program = replace(self.program, pdf_requests=0)
        with ResearchStore(self.path) as store:
            for resource, limit in cases:
                def overreach(p, memory, history, remaining):
                    plan = next_plan(p, memory, history, remaining)
                    if resource:
                        plan["allowance"][resource] += 1
                    if limit:
                        plan["limits"][limit] += 1
                    return plan

                runtime = Runtime(store, strategy=overreach)
                with self.subTest(resource=resource, limit=limit), self.assertRaises(AuthorityError):
                    runtime.reserve(program)
                self.assertEqual(runtime.history(program.project), [])

    def test_execution_fingerprint_binds_adapter_migrations_and_methodology_across_platforms(self):
        root = self.path.parent
        inputs = ["scripts/http_policy.py", "resources/migrations/001.sql", "resources/research-methodology.toml"]
        for name in inputs:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"original\n")
        baseline = implementation_digest(root)
        for name in inputs:
            path = root / name
            with self.subTest(file=name):
                path.write_bytes(b"changed\n")
                self.assertNotEqual(implementation_digest(root), baseline)
                path.write_bytes(b"original\r\n")
                self.assertEqual(implementation_digest(root), baseline)

    def test_schema_refuses_incompatible_or_future_states_without_writes(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE research_projects(id TEXT PRIMARY KEY,goal TEXT)")
            db.execute("INSERT INTO research_projects VALUES ('unchanged','preserved')")
        with self.assertRaisesRegex(ValueError, "Incompatible"):
            ResearchStore(self.path)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT name FROM sqlite_schema WHERE type='table'").fetchall(), [("research_projects",)])
            self.assertEqual(db.execute("SELECT * FROM research_projects").fetchall(), [("unchanged", "preserved")])
        other = self.path.with_name("future.sqlite3")
        with ResearchStore(other) as store, store.conn:
            store.conn.execute("INSERT INTO research_migrations VALUES (99,'future','unrecognized')")
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            ResearchStore(other)

    def test_concurrent_first_open_and_booking_have_only_one_winner(self):
        barrier = Barrier(2)

        def open_and_reserve(_):
            barrier.wait(timeout=5)
            with ResearchStore(self.path) as store:
                return Runtime(store).reserve(self.program)["status"]

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(open_and_reserve, range(2)), ["busy", "reserved"])
        with ResearchStore(self.path) as store:
            self.assertEqual(store.conn.execute("SELECT count(*) FROM research_migrations").fetchone()[0], 2)
            self.assertEqual(len(Runtime(store).history(self.program.project)), 1)

    def test_expiry_in_one_project_cannot_abandon_another(self):
        now = int(time.time())
        with ResearchStore(self.path) as store:
            runtime = Runtime(store)
            ticket = runtime.reserve(self.program, now)["ticket"]
            runtime.start(ticket, self.program, now)
            runtime.bind(ticket, "baseline", lambda: {})
            after = now + LEASE_SECONDS + 1
            runtime.reserve(replace(self.program, project="unrelated"), after)
            self.assertEqual(runtime.history(self.program.project)[0]["state"], "running")
            # An old ticket on either side of midnight must still be fenced by its budget month.
            if datetime.fromtimestamp(now, timezone.utc).month == datetime.fromtimestamp(after, timezone.utc).month:
                self.assertTrue(runtime.reserve(self.program, after)["resumed"])

    def test_old_month_cannot_pay_and_an_unbound_worker_cannot_debit(self):
        month_end = int(datetime(2026, 11, 30, 23, 59, 59, tzinfo=timezone.utc).timestamp())
        with ResearchStore(self.path) as store:
            runtime = Runtime(store)
            ticket = runtime.reserve(self.program, month_end)["ticket"]
            runtime.start(ticket, self.program, month_end)
            with self.assertRaises(RecoveryError):
                Runtime(store).debit(ticket, {"model_calls": 1}, now=month_end)
            with self.assertRaisesRegex(RecoveryError, "prior month"):
                runtime.debit(ticket, {"model_calls": 1}, now=month_end + 1)
            self.assertEqual(runtime.history(self.program.project)[0]["used"]["model_calls"], 0)

    def test_changed_execution_retains_paid_receipts_and_ends_incompatible_resume(self):
        with ResearchStore(self.path) as store:
            runtime = Runtime(store)
            ticket = runtime.reserve(self.program)["ticket"]
            runtime.start(ticket, self.program)
            runtime.bind(ticket, "old-implementation", lambda: {})
            journal = Journal(runtime, ticket)
            journal.begin("search", 1, ["query"], {"search_attempts": 1}, {"source": "catalog"})
            journal.complete("search", 1, {"papers": []})
            with self.assertRaisesRegex(RecoveryError, "different execution"):
                runtime.bind(ticket, "updated-implementation", lambda: {})
            self.assertEqual(runtime.history(self.program.project)[0]["state"], "abandoned")
            self.assertEqual(store.conn.execute("SELECT count(*) FROM research_effects WHERE receipt IS NOT NULL").fetchone()[0], 1)

    def test_scientific_gate_compares_reported_roles_to_acquired_material(self):
        quote = "The measured mean changed under controlled observation."
        paper = {"id": "E1", "title": "A public paper title", "abstract": quote, "outside_category": ""}
        citation = {"id": "E1", "anchor": "E1-A1", "quote": quote, "relation": "background", "source_part": "abstract"}
        packet = {"id": "E1", "anchors": [{"id": "E1-A1", "text": quote, "passage": ""}]}
        result = {"evidence": [paper], "synthesis_trace": {"evidence": [packet]}, "proposal": {"citations": [citation]}}
        review = review_sources(result)
        self.assertEqual((review.disposition, review.citations), ("source_checked", 1))
        citation.update(relation="transfer", mapping="analogy", assumption="shared physics")
        with self.assertRaisesRegex(AuthorityError, "Transfer"):
            review_sources(result)
        citation.update(relation="background")
        paper["abstract"] = ""
        with self.assertRaisesRegex(AuthorityError, "missing from the acquired"):
            review_sources(result)
