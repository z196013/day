"""Checks on isolated disposable cabinets. No provider requests and no operator funds."""

import base64
import os
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from desktop.archive import daily, papers, snapshot
from desktop.model import (
    Cabinet,
    active_program,
    credential_hash,
    readonly,
    save_provider,
    selected_provider,
)
from desktop.services import Services
from scripts.research_memory import ResearchStore
from scripts.research_policy import ROOT
from scripts.research_runtime import Journal, Runtime


class CabinetTests(unittest.TestCase):
    def setUp(self):
        obj = tempfile.TemporaryDirectory()
        self.addCleanup(obj.cleanup)
        self.home = Path(obj.name)
        self.c = Cabinet(self.home)
        self.c.create(
            "public-test",
            "Compare public observations",
            "Record measured evidence",
            ROOT / "papers.db",
        )
        self.s = Services(self.c)

    def grant_test_capacity(self):
        rev, d = self.c.current()
        for k, v in (
            ("model_calls", 8),
            ("output_tokens", 20_000),
            ("search_attempts", 12),
        ):
            for level in ("monthly", "lifetime"):
                d["config"][level][k] = v
        order = self.c.propose(rev, d, "test budget")
        self.assertIsInstance(order, int)
        self.c.decide(order, "准奏")

    def test_first_open_and_new_project_share_the_ledger(self):
        _rev, d = self.c.current()
        self.assertEqual(sum(d["config"]["lifetime"].values()), 0)
        self.assertFalse(d["prefs"]["automatic"])
        self.grant_test_capacity()
        _, d = self.c.current()
        with ResearchStore(Path(d["state"])) as store:
            runtime = Runtime(store)
            ticket = runtime.reserve(active_program(d))["ticket"]
            runtime.start(ticket, active_program(d))
            runtime.bind(ticket, "local-test", dict)
            with self.assertRaisesRegex(ValueError, "周期"):
                self.c.create("another", "Another public goal")
            with store.conn:
                runtime.debit(ticket, {"search_attempts": 1}, {"test": "local receipt"})
                runtime.finalize(ticket, {"outcome": "model_error"}, None)
        before = snapshot(d)["spent"]
        self.assertEqual(before["search_attempts"], 1)
        self.c.create("another", "Another public goal")
        _, second = self.c.current()
        self.assertEqual(second["state"], d["state"])
        self.assertEqual(second["config"]["lifetime"], d["config"]["lifetime"])
        self.assertEqual(snapshot(second)["spent"], before)

    def test_raise_requires_separate_durable_decision_and_stale_order_fails(self):
        rev, d = self.c.current()
        d["config"]["lifetime"]["model_calls"] = 3
        stale = self.c.propose(rev, d, "raise")
        self.assertEqual(self.c.current()[1]["config"]["lifetime"]["model_calls"], 0)
        rev, d = self.c.current()
        d["prefs"]["font_size"] = 12
        self.assertIsNone(self.c.propose(rev, d, "font"))
        with self.assertRaises(ValueError):
            self.c.decide(stale, "准奏")
        self.c.decide(stale, "再议")
        self.assertEqual(self.c.rows("orders")[0]["status"], "再议")
        self.assertTrue(self.c.versions())

    def test_experiments_and_autorun_cannot_self_enable(self):
        for key in ("experiment", "autorun", "login"):
            rev, d = self.c.current()
            if key == "experiment":
                d["config"]["experiments"].update(
                    enabled=True, recipes=["channel_shift"]
                )
            else:
                d["prefs"]["automatic" if key == "autorun" else "login"] = True
            order = self.c.propose(rev, d, key)
            self.c.decide(order, "驳回")
        _, d = self.c.current()
        self.assertFalse(
            d["prefs"]["automatic"]
            or d["prefs"]["login"]
            or d["config"]["experiments"]["enabled"]
        )

    def test_new_project_does_not_inherit_other_projects_experiment_authority(self):
        version, data = self.c.current()
        data["config"]["experiments"].update(
            enabled=True, recipes=["paired_estimators"]
        )
        order = self.c.propose(version, data, "fixture permission")
        self.c.decide(order, "准奏")
        self.c.create("other-public", "another public question")
        self.assertFalse(self.c.current()[1]["config"]["experiments"]["enabled"])
        self.assertEqual(self.c.current()[1]["config"]["experiments"]["recipes"], [])

    def test_diagnostics_credential_budget_and_tampered_config(self):
        _, d = self.c.current()
        pages = [p[2] for p in self.s.diagnostics(d, snapshot(d)) if p[3]]
        self.assertIn("engineering", pages)
        self.assertIn("resource", pages)
        path = Path(d["config_file"])
        path.write_bytes(path.read_bytes() + b"\n")
        with self.assertRaises(ValueError):
            active_program(d)
        self.assertEqual(self.s.diagnostics(d, snapshot(d))[0][2], "engineering")

    def test_cooperative_stop_does_not_debit_then_resumes_same_ticket(self):
        self.grant_test_capacity()
        _, d = self.c.current()
        p = active_program(d)
        with ResearchStore(Path(d["state"])) as store:
            r = Runtime(store)
            ticket = r.reserve(p)["ticket"]
            r.start(ticket, p)
            r.bind(ticket, "test", dict)

            def pause():
                raise InterruptedError()

            r.before_dispatch = pause
            with self.assertRaises(InterruptedError):
                Journal(r, ticket).begin("search", 1, {}, {"search_attempts": 1}, {})
            self.assertEqual(
                store.conn.execute(
                    "select count(*) from research_resource_events"
                ).fetchone()[0],
                0,
            )
            r.relinquish(ticket)
            self.assertFalse(
                any(
                    issue[2] == "resource" and issue[3]
                    for issue in self.s.diagnostics(d, snapshot(d))
                )
            )
            again = r.reserve(p)
            self.assertTrue(again["resumed"])
            self.assertEqual(again["ticket"], ticket)

    def test_encrypted_backup_restore_and_copy_keep_all_research_rows(self):
        _, d = self.c.current()
        key = base64.b64encode(os.urandom(32)).decode()
        sealed = self.home / "saved.enc"
        self.s.checkpoint("backup", d, sealed, key)
        with self.assertRaises(ValueError):
            self.s.checkpoint("restore", d, sealed, key, "wrong-context")
        copy = Path(self.s.checkpoint("restore", d, sealed, key))
        with ResearchStore(Path(d["state"])) as store:
            store.project("later", "later goal", "", create=True)
        with self.assertRaisesRegex(ValueError, "历史"):
            self.s.relocate(copy)
        self.s.copy_and_relocate(self.home / "new.db")
        self.assertTrue(Path(d["state"]).exists())
        _, new = self.c.current()
        self.assertNotEqual(d["state"], new["state"])
        with closing(readonly(new["state"])) as db:
            self.assertEqual(
                db.execute("select count(*) from research_projects").fetchone()[0], 2
            )

    def test_project_identity_and_proxy_rejected_without_writes(self):
        rev, d = self.c.current()
        d["config"]["goal"] = "silently replaced"
        with self.assertRaises(ValueError):
            self.c.propose(rev, d, "replace")
        rev, d = self.c.current()
        d["prefs"]["proxy"] = "http://user:pass@localhost"
        with self.assertRaises(ValueError):
            self.c.propose(rev, d, "proxy")
        self.assertEqual(self.c.current()[0], rev)

    def test_public_catalog_and_daily_projection(self):
        first = papers(ROOT / "papers.db", limit=150)
        second = papers(ROOT / "papers.db", offset=150)
        self.assertTrue(second)
        self.assertFalse({r["id"] for r in first} & {r["id"] for r in second})
        rs = papers(ROOT / "papers.db", rating="S")
        self.assertTrue(rs)
        self.assertTrue(all(r["recommendation"] == "S" for r in rs))
        r = daily(ROOT / "papers.db")[0]
        self.assertIsInstance(daily(ROOT / "papers.db", r["id"]), list)

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_dpapi_roundtrip_and_profile_substitution_block(self):
        path = save_provider(
            self.home,
            "local test",
            "https://example.org/v1",
            "model",
            "max_tokens",
            "test-placeholder",
        )
        d = {"credential": path, "credential_digest": credential_hash(path)}
        self.assertNotIn(b"test-placeholder", Path(path).read_bytes())
        self.assertEqual(selected_provider(d).api_key, "test-placeholder")
        Path(path).write_bytes(
            Path(path).read_bytes().replace(b"example.org", b"example.net")
        )
        with self.assertRaises(ValueError):
            selected_provider(d)
