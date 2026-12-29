"""Private intelligence invariants using a disposable ledger and real public catalog."""

import json
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from desktop import briefings
from desktop.cloud_actions import execute
from desktop.holdings import Holdings
from desktop.intel_schedule import claim_notice
from desktop.intel_store import add_article, library, save, shelf, topics
from desktop.intel_strategy import check_plan, local_plan, rank, strategy
from desktop.intelligence import claim, collect, read_catalog
from desktop.model import Cabinet
from scripts.collect_cv_papers import Paper
from scripts.research_cloud import ModelConfig
from scripts.research_memory import ResearchStore
from scripts.research_policy import ROOT
from scripts.research_runtime import Runtime


class IntelligenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.catalog = ROOT / "papers.db"
        self.today = date.today()
        self.plan = check_plan(
            {"roots": ["pollen forecast"], "focus": ["regional trend"], "strict": True}
        )
        self.paper = Paper(
            "Regional trends in pollen forecasts",
            abstract="A comparison of regional data. " * 6,
            source="test",
            doi="10.1234/example",
            paper_url="https://doi.org/10.1234/example",
            published_date="2026-01-12",
        )

    def add(self, title="Pollen", online=True):
        return save(self.home, title, "Private unpublished notes", self.plan, online)

    def test_catalog_is_a_view_not_a_new_subscription_event(self):
        public = read_catalog(self.catalog)
        before = briefings.preview(self.home)
        view = Holdings(self.home, self.catalog)
        self.assertFalse(view.notice)
        self.assertEqual(len(view.rows()), len(public))
        self.assertEqual(view.rows("private"), [])
        self.assertEqual(briefings.preview(self.home), before)
        self.assertEqual(shelf(self.home), [])
        self.assertEqual(sum(len(view.rows(day=day)) for day in view.days), len(public))
        self.assertEqual(view.rows("catalog"), view.rows())

    def test_overlapping_catalog_directions_and_dates_stay_distinct(self):
        public = read_catalog(self.catalog)
        ident, paper = public[0]
        a, b = self.add("First"), self.add("Second")
        with library(self.home, write=True) as db:
            article = add_article(db, paper)
            extra = add_article(db, self.paper)
            db.executemany(
                "INSERT INTO shelf VALUES(?,?,?,1,85,'detail','')",
                [
                    (a, article, "2099-01-01"),
                    (b, article, "2099-01-02"),
                    (a, extra, "2099-01-02"),
                ],
            )
        view = Holdings(self.home, self.catalog)
        self.assertEqual(len(view.rows()), len(public) + 1)
        self.assertEqual(len(view.rows("catalog")), len(public))
        self.assertEqual(len(view.rows("private")), 2)
        self.assertEqual(len(view.rows(a)), 2)
        self.assertEqual(len(view.rows(b)), 1)
        original = next(r for r in view.catalog if r["id"] == ident)
        (merged,) = view.rows(keyword=paper.title)
        self.assertIn("First", merged["direction"])
        self.assertIn("Second", merged["direction"])
        self.assertIn(original["day"], merged["reason"])
        self.assertIn("2099-01-01", merged["reason"])
        self.assertIn("2099-01-02", merged["reason"])
        self.assertEqual(
            view.rows(day=original["day"], keyword=paper.title), [original]
        )
        self.assertEqual(view.rows(day="2099-01-01")[0]["direction"], "First")
        self.assertEqual(len(view.rows(day="2099-01-02")), 2)
        missing = self.home / "absent.db"
        offline = Holdings(self.home, missing)
        self.assertTrue(offline.notice)
        self.assertFalse(missing.exists())
        self.assertEqual(len(offline.rows()), 2)

    def test_title_match_does_not_override_conflicting_dois(self):
        public = read_catalog(self.catalog)
        paper = next(p for _, p in public if p.doi)
        self.paper.title = paper.title
        topic = self.add()
        with library(self.home, write=True) as db:
            article = add_article(db, self.paper)
            db.execute(
                "INSERT INTO shelf VALUES(?,?,'2099-01-01',1,85,'detail','')",
                (topic, article),
            )
        self.assertEqual(len(Holdings(self.home, self.catalog).rows()), len(public) + 1)

    def test_revise_pause_resume_revoke_and_stale_change(self):
        key = self.add()
        previous = topics(self.home)[0]
        save(self.home, "Changed", "Revised", self.plan, True, previous=previous)
        with self.assertRaises(ValueError):
            save(self.home, "Stale", "Older", self.plan, previous=previous)
        load = Mock(return_value=[self.paper])
        for target, count in (("paused", 0), ("active", 1), ("revoked", 1)):
            save(
                self.home,
                "Ignored",
                "Ignored",
                self.plan,
                previous=topics(self.home)[0],
                state=target,
            )
            collect(self.home, self.catalog, load=load)
            self.assertEqual(count, len(shelf(self.home, key)))
        self.assertEqual(load.call_count, 1)
        with library(self.home) as db:
            self.assertEqual(
                5, db.execute("SELECT count(*) FROM revisions").fetchone()[0]
            )
        with self.assertRaises(ValueError):
            save(
                self.home,
                "New",
                "More",
                self.plan,
                previous=topics(self.home)[0],
                state="active",
            )

    def test_local_and_remote_zero_spend_and_idempotence(self):
        key = self.add()
        save(
            self.home, "Local", "Public papers", {"roots": ["image restoration"]}, False
        )

        def load(source, terms, year):
            self.assertNotIn("Private", " ".join(terms))
            return [self.paper]

        with patch(
            "desktop.cloud_actions.CloudModel.complete", side_effect=AssertionError
        ):
            search = Mock(side_effect=load)
            first = collect(self.home, self.catalog, load=search)
            second = collect(self.home, self.catalog, load=search)
            self.assertEqual(1, search.call_count)
            self.assertEqual(first, second)
            self.assertGreater(first["added"], 1)
            self.assertEqual(len(shelf(self.home, key)), 1)
            self.assertEqual(len(shelf(self.home, keyword="pollen forecast")), 1)
            self.assertEqual(len(shelf(self.home, day="1901-01-01")), 0)
            self.assertGreater(len(shelf(self.home)), 1)
            self.assertEqual(
                0,
                collect(
                    self.home,
                    self.catalog,
                    today=self.today + timedelta(days=1),
                    load=search,
                )["added"],
            )

    def test_two_topics_one_paper_and_one_weekly_notification(self):
        first = self.add()
        second = self.add("Another")
        second_version = Paper(
            "Pollen forecasts with regional trends",
            abstract=self.paper.abstract,
            doi=self.paper.doi.upper(),
            source="second",
        )
        collect(
            self.home,
            self.catalog,
            load=Mock(side_effect=[[self.paper], [second_version]]),
        )
        self.assertEqual(1, len(shelf(self.home)))
        self.assertEqual(len(shelf(self.home, first)), len(shelf(self.home, second)))
        monday = self.today + timedelta(days=7 - self.today.weekday())
        briefings.publish_due(self.home, monday)
        briefings.publish_due(self.home, monday + timedelta(days=1))
        report = briefings.reports(self.home)[monday.isoformat()]
        self.assertIn("关注 2 个方向，新收 1 篇", report)
        self.assertIn("Pollen", briefings.reports(self.home, first)[monday.isoformat()])
        self.assertEqual(monday.isoformat(), claim_notice(self.home))
        self.assertIsNone(claim_notice(self.home))
        self.assertNotIn("Private unpublished", report)

    def test_private_local_direction_receives_matching_shared_reference(self):
        self.add()
        second = self.add("My local follow-up", online=False)
        load = Mock(return_value=[self.paper])
        collect(self.home, self.catalog, load=load)
        self.assertEqual(1, len(shelf(self.home, second)))
        self.assertEqual(1, len(shelf(self.home)))
        self.assertEqual(1, load.call_count)

    def test_direction_changed_during_fetch_cannot_commit(self):
        self.add()

        def revoke(*_):
            save(
                self.home,
                "Ignored",
                "Ignored",
                self.plan,
                previous=topics(self.home)[0],
                state="revoked",
            )
            return [self.paper]

        collect(self.home, self.catalog, load=revoke)
        self.assertFalse(shelf(self.home))

    def test_limited_recovery_and_no_false_saturation(self):
        self.add()
        load = Mock(side_effect=TimeoutError)
        for _ in range(4):
            result = collect(self.home, self.catalog, load=load)
            self.assertEqual(1, result["partial"])
        self.assertEqual(4, load.call_count)
        self.assertIn("有效采集覆盖不足", briefings.preview(self.home))
        self.assertNotIn("连续三周", briefings.preview(self.home))

    def test_concurrent_claim_and_expired_worker(self):
        self.add()
        item = topics(self.home)[0]
        args = (self.home, item, self.today.isoformat(), "a")
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda _: claim(*args), range(2)))
        self.assertEqual(1, sum(r is not None for r in outcomes))
        with library(self.home, write=True) as db:
            db.execute("UPDATE collections SET until_epoch=0")
        self.assertTrue(claim(*args))

    def test_strict_exclusions_year_and_transfer(self):
        plan = check_plan({**self.plan, "year": 2026, "exclude": ["control group"]})
        self.assertTrue(rank(self.paper, plan))
        self.paper.published_date = "2025"
        self.assertIsNone(rank(self.paper, plan))
        self.paper.published_date = "2026"
        self.paper.abstract += " control group"
        self.assertIsNone(rank(self.paper, plan))
        plan = check_plan(
            {
                "roots": ["astronomy"],
                "focus": ["regional trend", "pollen forecast"],
                "transfer": True,
            }
        )
        result = rank(self.paper, plan)
        self.assertIn("跨领域线索", result[1])
        self.assertLess(result[0], 80)
        self.assertIsNone(rank(self.paper, dict(plan, transfer=False)))

    def test_language_and_strategy_changes(self):
        _, plan = local_plan("关注人工智能的长期记忆机制，排除语音识别")
        self.assertTrue(plan["strict"])
        self.assertIn("speech recognition", plan["exclude"])
        self.assertIsNone(
            rank(Paper("A language model", paper_url="https://example.org"), plan)
        )
        title, plan = local_plan("关注2026年图像复原领域的数据增强方法")
        self.assertEqual(2026, plan["year"])
        self.assertIn("数据增强", title)
        first = strategy(plan, [])[0]
        next_plan = strategy(
            plan, [{"source": first[0], "terms": first[1], "state": "ok", "new": 0}]
        )[0]
        self.assertNotEqual(first[0], next_plan[0])
        self.assertNotEqual(first[1], next_plan[1])
        with self.assertRaises(ValueError):
            check_plan({"roots": ["private https://example.org"]})
        with self.assertRaises(ValueError):
            local_plan("还未定义的研究概念")

    def test_inference_requires_consent_and_shared_budget(self):
        cabinet = Cabinet(self.home)
        cabinet.create("test", "Public", papers=self.catalog)
        revision, data = cabinet.current()
        task = {
            "action": "interpret",
            "operation": uuid.uuid4().hex,
            "instruction": "public test",
        }
        cfg = ModelConfig("https://example.org/v1", "not-real", "test")
        with (
            patch("desktop.cloud_actions.selected_provider", return_value=cfg),
            patch("desktop.cloud_actions.post_with_deadline") as send,
        ):
            with self.assertRaises(ValueError):
                execute(data, task)
            task["confirmed"] = True
            self.assertIn("error", execute(data, task))
            send.assert_not_called()
            for k in ("lifetime", "monthly"):
                data["config"][k].update(model_calls=1, output_tokens=2048)
            cabinet.decide(cabinet.propose(revision, data, "one test"), "准奏")
            data = cabinet.current()[1]
            send.return_value = json.dumps(
                {"choices": [{"message": {"content": json.dumps(self.plan)}}]}
            ).encode()
            self.assertEqual(self.plan, execute(data, task)["plan"])
            self.assertIn("error", execute(data, task))
            send.assert_called_once()
        with ResearchStore(Path(data["state"])) as store:
            self.assertEqual(1, Runtime(store).usage("")["lifetime"]["model_calls"])
            self.assertEqual(
                0,
                store.conn.execute("SELECT count(*) FROM research_runs").fetchone()[0],
            )
            receipt = store.conn.execute(
                "SELECT summary FROM research_ticks WHERE project='@api-checks'"
            ).fetchone()[0]
            self.assertNotIn("public test", receipt)
