"""Compatibility, isolation and authority contracts for the formal deployment."""

import json
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

from scripts.research_memory import ResearchStore
from scripts.research_policy import Program, ROOT
from scripts.research_runtime import Journal, Runtime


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
