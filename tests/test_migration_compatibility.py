"""SQLite compatibility checks for optional indexes and safety-critical schema."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from scripts.research_memory import ResearchStore
from scripts.research_schema import DIRECTORY, MIGRATIONS


class MigrationCompatibilityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name) / "state.sqlite3"
        self.legacy_schema = (DIRECTORY / MIGRATIONS[0]).read_text(encoding="utf-8")

    def test_existing_performance_index_survives_upgrade_and_reopen(self):
        with closing(sqlite3.connect(self.state)) as conn:
            conn.executescript(self.legacy_schema)
            conn.execute("CREATE INDEX custom_status ON research_hypotheses(status)")
        for _ in range(2):
            with ResearchStore(self.state) as store:
                self.assertEqual(store.conn.execute(
                    "SELECT count(*) FROM sqlite_schema WHERE name='custom_status'").fetchone()[0], 1)

    def test_wrong_columns_in_named_or_unique_index_abort_migration(self):
        for before, after in (("UNIQUE(project, design)", "UNIQUE(project, proof)"),
                              ("research_run_scope ON research_runs(project, mode, id)",
                               "research_run_scope ON research_runs(project, id, mode)")):
            with self.subTest(before=before):
                self.assertEqual(self.legacy_schema.count(before), 1)
                path = self.state.with_name(before.split("(")[0].split()[0] + ".sqlite3")
                with closing(sqlite3.connect(path)) as conn:
                    conn.executescript(self.legacy_schema.replace(before, after))
                with self.assertRaisesRegex(ValueError, "index columns"):
                    ResearchStore(path)
                with closing(sqlite3.connect(path)) as conn:
                    self.assertEqual(conn.execute(
                        "SELECT count(*) FROM sqlite_schema WHERE name='research_migrations'").fetchone()[0], 0)

    def test_missing_audit_guard_is_detected_even_on_versioned_database(self):
        with ResearchStore(self.state) as store, store.conn:
            store.conn.execute("DROP TRIGGER research_governance_no_update")
        with self.assertRaisesRegex(ValueError, "triggers"):
            ResearchStore(self.state)
