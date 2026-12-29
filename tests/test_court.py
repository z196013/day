"""Disposable local archives test the court without model calls or network access."""

import importlib.util
import os
import tempfile
import time
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from desktop import briefings
from desktop.holdings import Holdings
from desktop.intel_store import library, save, shelf
from desktop.intelligence import collect
from desktop.model import Cabinet
from desktop.reading import ReadingLog, milestones, preference
from scripts.research_policy import ROOT

QT = importlib.util.find_spec("PySide6")
CATALOG = ROOT / "papers.db"


class ProgressTests(unittest.TestCase):
    def setUp(self):
        obj = tempfile.TemporaryDirectory()
        self.addCleanup(obj.cleanup)
        self.home = Path(obj.name)
        self.rows = Holdings(self.home, CATALOG).rows()

    def test_manual_marks_cross_days_reversible_and_do_not_change_weekly_report(self):
        before = briefings.preview(self.home)
        log = ReadingLog(self.home)
        day = date(2026, 1, 1)
        tomorrow = day + timedelta(days=1)
        for r in self.rows[:3]:
            log.mark(r, "read", today=day)
        log.mark(self.rows[0], "read", today=tomorrow)
        log.mark(self.rows[0], "star")
        reloaded = ReadingLog(self.home)
        self.assertEqual(reloaded.progress(day)["today"], 3)
        self.assertEqual(reloaded.progress(tomorrow)["today"], 0)
        self.assertEqual(reloaded.progress()["star"], 1)
        self.assertEqual(milestones(reloaded.progress(), 0, 0)[3][-2:], (3, 3))
        log.mark(self.rows[0], "read", False)
        self.assertEqual(ReadingLog(self.home).progress()["total"], 2)
        self.assertEqual(ReadingLog(self.home).progress()["star"], 1)
        self.assertEqual(briefings.preview(self.home), before)
        self.assertEqual(shelf(self.home), [])
        with library(self.home) as db:
            self.assertFalse(
                any(
                    self.rows[0]["title"] in str(tuple(r))
                    for r in db.execute("SELECT * FROM settings")
                )
            )

    def test_direction_and_historical_copy_share_status_and_stay_unbilled(self):
        topic = save(self.home, "Restore", "Restore", {"roots": ["image restoration"]})
        collect(self.home, CATALOG, load=lambda *args: self.fail("network"))
        holdings = Holdings(self.home, CATALOG)
        private = holdings.rows(topic)[0]
        log = ReadingLog(self.home)
        log.mark(private, "star")
        for scope in ("catalog", "private", topic, None):
            rows = holdings.rows(scope)
            self.assertEqual(sum("star" in log.flags(r) for r in rows), 1)
        self.assertEqual(len(holdings.rows()), len(self.rows))
        self.assertEqual(
            log.queue(holdings.rows())[0]["direction"].split("、")[-1], "Restore"
        )

    @unittest.skipUnless(QT, "desktop")
    def test_three_prompts_persist_first_answers_and_rotate_without_read_credit(self):
        from desktop.quiz import Round

        day = date(2026, 4, 4)
        game = Round(self.home, self.rows, day)
        with self.assertRaises(ValueError):
            game.answer(0, "not a choice")
        game.answer(0, game.questions[0][0])
        with self.assertRaises(ValueError):
            game.answer(0, game.questions[0][1])
        other = Round(self.home, self.rows[::-1], day)
        self.assertEqual(other.answers, game.answers)
        self.assertEqual(other.choices(0), game.choices(0))
        other.answer(1, other.questions[1][1])
        other.answer(2, other.questions[2][0])
        self.assertEqual(Round(self.home, self.rows, day).score, 2)
        tomorrow = Round(self.home, self.rows, day + timedelta(days=1))
        self.assertEqual(tomorrow.score, 0)
        self.assertNotEqual(other.questions, tomorrow.questions)
        self.assertEqual(ReadingLog(self.home).progress()["total"], 0)
        with self.assertRaises(ValueError):
            Round(self.home, self.rows[:2], day)


@unittest.skipUnless(QT, "desktop")
class CourtyardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.name != "nt":
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def setup_window(self, new=False):
        from desktop.window import Window

        obj = tempfile.TemporaryDirectory()
        self.addCleanup(obj.cleanup)
        self.c = Cabinet(Path(obj.name))
        if not new:
            self.c.create("public-desk", "Read public material", papers=CATALOG)
        self.w = Window(self.c, isolated=True)
        self.w.show()
        self.addCleanup(self.w.close)
        self.settle()
        return self.w.scroll.widget()

    def settle(self):
        end = time.monotonic() + 8
        while time.monotonic() < end:
            self.app.processEvents()
            if not self.w.busy and self.w.ready:
                return
            time.sleep(0.01)
        self.fail("UI busy")

    def test_first_use_requires_intent_then_local_zero_budget_creation(self):
        from desktop.court import quick_start

        self.setup_window(True)
        self.assertFalse(self.c.current()[1])
        quick_start(self.w)
        self.settle()
        self.assertEqual(self.w.current, "court")
        self.assertGreater(len(self.w.scroll.widget().rows), 0)
        self.assertFalse(any(self.c.current()[1]["config"]["lifetime"].values()))
        self.assertFalse(self.c.current()[1]["prefs"]["automatic"])

    def test_home_map_routes_resize_and_escape(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        scene = self.setup_window()
        self.assertEqual(self.w.current, "court")
        self.assertFalse(scene.art.isNull())
        self.assertTrue(scene.scholar.hasAlphaChannel())
        for size in ((800, 560), (1260, 830), (1600, 900)):
            self.w.resize(*size)
            self.app.processEvents()
            previous = []
            for key, b in scene.signs.items():
                self.assertTrue(scene.rect().contains(b.geometry()), (size, key))
                self.assertFalse(
                    any(r.intersects(b.geometry()) for r in previous), (size, key)
                )
                previous.append(b.geometry())
        for sign, key in (
            ("library", "library"),
            ("week", "briefings"),
            ("home", "home"),
            ("office", "home"),
        ):
            self.w.scroll.widget().signs[sign].click()
            self.assertEqual(self.w.current, key)
            self.assertEqual(self.w.sidebar.isVisible(), sign == "office")
            self.app.processEvents()
            QTest.keyClick(self.w, Qt.Key_Escape)
            self.app.processEvents()
            self.assertEqual(self.w.current, "court")
        self.assertEqual(self.w.info["spent"]["model_calls"], 0)

    def test_desk_bookmark_progress_collection_filter_and_unread(self):
        from PySide6.QtWidgets import QComboBox, QTableWidget

        from desktop.study import Desk

        scene = self.setup_window()
        d = Desk(self.w, scene.rows, resume=True)
        self.assertGreater(len(d.paper.toPlainText()), 20)
        self.assertEqual(d.log.progress()["total"], 0)
        d.read.click()
        d.star.click()
        d.next.click()
        self.assertEqual(preference(self.c.home, "bookmark"), d.row["reading_id"])
        self.assertEqual(
            Desk(self.w, scene.rows, resume=True).row["reading_id"], d.row["reading_id"]
        )
        d.row = {"paper_url": "file:///x", "pdf_url": "https://user@example.org/a"}
        self.assertIsNone(d.url("paper_url"))
        self.assertIsNone(d.url("pdf_url"))
        scene.refresh_marks()
        self.assertEqual(scene.progress["today"], 1)
        scene.signs["library"].click()
        page = self.w.scroll.widget()
        combo = page.findChild(QComboBox, "readingFilter")
        for key, expected in (
            ("star", 1),
            ("read", 1),
            ("unread", len(scene.rows) - 1),
        ):
            combo.setCurrentIndex(combo.findData(key))
            self.assertEqual(page.findChildren(QTableWidget)[-1].rowCount(), expected)

    def test_quiz_feedback_and_no_dispatch(self):
        from desktop.quiz import Challenge

        scene = self.setup_window()
        with patch.object(self.w, "job") as job:
            d = Challenge(self.w, scene.rows)
            for i in range(3):
                self.assertFalse(d.next.isEnabled())
                d.options[d.keys.index(d.game.questions[i][0])].click()
                self.assertTrue(all(not b.isEnabled() for b in d.options))
                self.assertTrue(d.open.isEnabled())
                d.next.click()
            self.assertEqual(d.game.score, 3)
            self.assertEqual(Challenge(self.w, scene.rows).game.score, 3)
            job.assert_not_called()
        self.assertFalse(ReadingLog(self.c.home).entries)

    def test_dialog_shortcuts_and_local_progress_after_restart(self):
        from PySide6.QtCore import Qt, QTimer
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QPushButton

        from desktop.study import Desk

        scene = self.setup_window()
        checks = []

        def use_reader():
            d = self.app.activeModalWidget()
            try:
                if isinstance(d, Desk):
                    first = d.row["reading_id"]
                    d.read.click()
                    d.star.click()
                    QTest.keyClick(d, Qt.Key_Right)
                    checks.append(first != d.row["reading_id"])
                    checks.append("read" not in d.log.flags(d.row))
            finally:
                if d:
                    d.reject()

        QTimer.singleShot(90, use_reader)
        scene.signs["reading"].click()
        self.assertEqual(checks, [True, True])

        def motion():
            d = self.app.activeModalWidget()
            next(
                b for b in d.findChildren(QPushButton) if "关闭落花" in b.text()
            ).click()

        QTimer.singleShot(70, motion)
        scene.signs["settings"].click()
        self.assertFalse(scene.frame.isActive())
        self.w.close()
        from desktop.window import Window

        self.w = Window(self.c, isolated=True)
        self.w.show()
        self.addCleanup(self.w.close)
        self.settle()
        scene = self.w.scroll.widget()
        self.assertFalse(scene.frame.isActive())
        self.assertEqual(scene.progress["star"], 1)
        self.assertEqual(scene.progress["total"], 1)
        self.assertFalse(shelf(self.c.home))
