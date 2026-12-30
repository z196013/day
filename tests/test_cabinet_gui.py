"""Exercise native widgets against a disposable zero-spend public workspace."""

import importlib.util
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from desktop.model import Cabinet
from scripts.research_policy import ROOT


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "optional desktop Qt runtime")
class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.name != "nt":
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from desktop.window import Window

        obj = tempfile.TemporaryDirectory()
        self.addCleanup(obj.cleanup)
        self.c = Cabinet(Path(obj.name))
        self.c.create("gui-public", "Public test goal", "", ROOT / "papers.db")
        self.w = Window(self.c, isolated=True)
        self.w.show()
        self.settle()
        self.addCleanup(self.w.close)

    def settle(self):
        end = time.monotonic() + 7
        while time.monotonic() < end:
            self.app.processEvents()
            if self.w.ready and not self.w.busy:
                return
            time.sleep(0.015)
        self.fail("UI did not become ready")

    def test_inference_cancel_never_dispatches(self):
        from PySide6.QtWidgets import QMessageBox

        from scripts.research_cloud import ModelConfig

        cfg = ModelConfig("https://example.test/v1", "dummy", "fixture")
        with (
            patch("desktop.window.selected_provider", return_value=cfg),
            patch.object(
                QMessageBox, "question", return_value=QMessageBox.StandardButton.No
            ) as question,
            patch.object(self.w, "job") as job,
        ):
            self.w.connection("inference")
            self.assertEqual(QMessageBox.StandardButton.No, question.call_args.args[-1])
            job.assert_not_called()

    def test_library_shows_preexisting_catalog_without_directives(self):
        from contextlib import closing

        from PySide6.QtWidgets import QComboBox, QLineEdit, QTableWidget

        from desktop.intel_store import shelf
        from desktop.model import readonly

        with closing(readonly(self.w.data["papers"])) as db:
            expected = db.execute("SELECT count(*) FROM papers").fetchone()[0]
            day, count = db.execute(
                "SELECT substr(first_seen,1,10),count(*) FROM papers GROUP BY 1 ORDER BY 1 LIMIT 1"
            ).fetchone()
        self.assertGreater(expected, 0)
        self.w.navigation["library"].click()
        page = self.w.scroll.widget()
        self.assertEqual(page.findChild(QTableWidget).rowCount(), expected)
        scope, dates, status = page.findChildren(QComboBox)
        self.assertEqual(status.currentText(), "全部状态")
        self.assertEqual(scope.currentText(), "全部馆藏")
        self.assertGreater(dates.findData(day), 0)
        dates.setCurrentIndex(dates.findData(day))
        listing = page.findChildren(QTableWidget)[-1]
        self.assertEqual(listing.rowCount(), count)
        self.assertEqual(listing.item(0, 2).text(), day)
        with patch.object(self.w, "paper") as detail:
            listing.cellDoubleClicked.emit(0, 0)
            paper = detail.call_args.args[0]
            self.assertIn(day, paper["reason"])
            page.findChild(QLineEdit).setText(paper["title"])
            self.assertIn(
                paper["title"][:120],
                page.findChildren(QTableWidget)[-1].item(0, 0).text(),
            )
        self.assertEqual(shelf(self.c.home), [])

    def test_foyer_navigation_preview_and_reversible_star(self):
        from PySide6.QtWidgets import (
            QComboBox,
            QLabel,
            QLineEdit,
            QPushButton,
            QTableWidget,
        )

        from desktop.folios import Banner
        from desktop.reading import ReadingLog

        self.w.resize(800, 560)
        self.w.navigate("home")
        for key in ("briefings", "home", "library"):
            self.w.rooms[key].click()
            self.app.processEvents()
            page = self.w.scroll.widget()
            self.assertEqual(self.w.current, key)
            self.assertTrue(self.w.rooms[key].isChecked())
            self.assertFalse(page.findChild(Banner).art.isNull())
            self.assertEqual(self.w.scroll.horizontalScrollBar().maximum(), 0, key)
        listing = page.findChild(QTableWidget)
        listing.setCurrentCell(7, 0)
        preview = page.findChild(QLabel, "previewTitle")
        title = preview.text()
        self.assertEqual(listing.item(7, 0).toolTip(), title)
        self.assertEqual(ReadingLog(self.c.home).progress()["total"], 0)
        star = page.findChild(QPushButton, "libraryStar")
        star.click()
        self.assertEqual(listing.currentRow(), 7)
        self.assertEqual(ReadingLog(self.c.home).progress()["star"], 1)
        status = page.findChild(QComboBox, "readingFilter")
        status.setCurrentIndex(status.findData("star"))
        self.assertEqual(listing.rowCount(), 1)
        self.assertEqual(preview.text(), title)
        star.click()
        self.assertEqual(listing.rowCount(), 0)
        self.assertFalse(preview.isVisible())
        self.assertEqual(ReadingLog(self.c.home).entries, {})
        next(
            b for b in page.findChildren(QPushButton) if b.text() == "清除筛选"
        ).click()
        self.assertEqual(listing.rowCount(), self.w.info["papers"])
        page.findChild(QLineEdit).setText("no-such-article-zx-9876")
        self.assertFalse(star.isVisible())
        self.assertEqual(self.w.info["spent"]["model_calls"], 0)

    def test_weekly_direction_text_is_literal_and_reports_stay_frozen(self):
        from datetime import date, timedelta

        from PySide6.QtWidgets import QComboBox, QTextBrowser

        from desktop import briefings
        from desktop.intel_store import save
        from desktop.intel_strategy import local_plan

        _, plan = local_plan("关注图像复原")
        first = save(self.c.home, "Alpha <b>A</b>", "关注图像复原", plan)
        save(self.c.home, "Beta", "关注图像复原", plan)
        briefings.publish_due(self.c.home, date.today() + timedelta(days=7))
        frozen = briefings.reports(self.c.home)
        self.assertTrue(frozen)
        self.w.navigate("briefings")
        page = self.w.scroll.widget()
        view = page.findChild(QTextBrowser, "weeklyText")
        direction, period = page.findChildren(QComboBox)
        self.assertEqual(period.currentIndex(), 1)
        self.assertIn("Beta", view.toPlainText())
        direction.setCurrentIndex(direction.findData(first))
        self.assertEqual(period.currentIndex(), 1)
        for index in (0, 1):
            period.setCurrentIndex(index)
            self.assertIn("Alpha <b>A</b>", view.toPlainText())
            self.assertNotIn("Beta", view.toPlainText())
        self.assertFalse(view.openLinks())
        self.assertEqual(frozen, briefings.reports(self.c.home))

    def test_publish_direction_and_browse_shelf(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import (
            QPlainTextEdit,
            QPushButton,
            QTableWidget,
            QTextBrowser,
        )

        from desktop.intel_store import topics

        def publish():
            dialog = self.app.activeModalWidget()
            dialog.findChild(QPlainTextEdit, "field_instruction").setPlainText(
                "关注图像复原"
            )
            dialog.accept()
            QTimer.singleShot(50, lambda: self.app.activeModalWidget().accept())

        QTimer.singleShot(40, publish)
        next(
            b
            for b in self.w.scroll.widget().findChildren(QPushButton)
            if b.text() == "下达旨意"
        ).click()
        self.settle()
        self.assertEqual("图像复原", topics(self.c.home)[0]["title"])
        from PySide6.QtWidgets import QComboBox

        next(
            b
            for b in self.w.scroll.widget().findChildren(QPushButton)
            if b.text() == "查看论文"
        ).click()
        self.assertEqual(
            self.w.scroll.widget().findChild(QComboBox).currentText(), "图像复原"
        )
        self.assertEqual(
            self.w.scroll.widget().findChild(QTableWidget).rowCount(),
            topics(self.c.home)[0]["total"],
        )
        self.w.navigation["library"].click()
        self.assertEqual(
            self.w.scroll.widget().findChild(QComboBox).currentText(), "全部馆藏"
        )
        self.assertEqual(
            self.w.scroll.widget().findChild(QTableWidget).rowCount(),
            self.w.info["papers"],
        )
        self.w.navigation["briefings"].click()
        self.assertIn(
            "图像复原",
            self.w.scroll.widget().findChild(QTextBrowser, "weeklyText").toPlainText(),
        )
        self.assertEqual(0, self.w.info["spent"]["model_calls"])

    def test_navigation_search_and_diagnostic_jump(self):
        from PySide6.QtWidgets import QPushButton, QTableWidget

        from desktop.pages import NAMES

        for key in NAMES:
            self.w.navigation[key].click()
            self.app.processEvents()
            self.settle()
            self.assertEqual(self.w.current, key)
            if key == "investigate":
                self.assertGreater(
                    self.w.scroll.widget().findChild(QTableWidget).rowCount(), 0
                )
        self.w.start_cycle()
        self.assertEqual(self.w.current, "diagnose")
        next(
            b
            for b in self.w.scroll.widget().findChildren(QPushButton)
            if b.text() == "前往资源部"
        ).click()
        self.assertEqual(self.w.current, "resource")

    def test_edit_budget_then_approve_via_native_controls(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QMessageBox, QPushButton, QSpinBox

        from desktop.settings import edit

        def fill():
            dialog = self.app.activeModalWidget()
            dialog.findChild(QSpinBox, "field_lifetime.model_calls").setValue(1)
            dialog.accept()

        QTimer.singleShot(25, fill)
        edit(self.w, "budget")
        self.settle()
        self.assertEqual(self.w.current, "orders")
        self.assertEqual(self.w.data["config"]["lifetime"]["model_calls"], 0)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            next(
                b
                for b in self.w.scroll.widget().findChildren(QPushButton)
                if b.text() == "准奏"
            ).click()
        self.settle()
        self.assertEqual(self.w.data["config"]["lifetime"]["model_calls"], 1)
        self.assertEqual(self.w.info["spent"]["model_calls"], 0)
        self.w.pause()
        self.settle()
        self.assertTrue((self.c.home / "pause.request").exists())

    def test_graphical_measurement_import_updates_hypothesis(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QLineEdit, QPlainTextEdit
        from test_research_program import hypothesis

        from desktop.settings import observation
        from scripts.research_memory import ResearchStore

        d = self.c.current()[1]
        with patch.object(self.w, "detail") as detail:
            self.w.report(
                {
                    "project": "gui-public",
                    "issue": "prior",
                    "goal": "public legacy goal",
                }
            )
            self.assertIn("public legacy goal", detail.call_args.args[1])
        with ResearchStore(Path(d["state"])) as store:
            store.save(
                {
                    "id": "gui-measure",
                    "project": "gui-public",
                    "mode": "method",
                    "issue": "scope",
                    "issues": [],
                    "searches": [],
                    "evidence": [],
                    "proposal": hypothesis(),
                    "stop": "search_budget",
                }
            )
        sample = self.c.home / "paired.csv"
        sample.write_bytes(b"site,old,new\na,30,28\nb,30,30\n")
        self.w.refresh()
        self.settle()

        def fill():
            form = self.app.activeModalWidget()
            for key, value in (
                ("artifact", str(sample)),
                ("unit", "site"),
                ("control", "old"),
                ("intervention", "new"),
            ):
                form.findChild(QLineEdit, "field_" + key).setText(value)
            form.findChild(QPlainTextEdit, "field_note").setPlainText(
                "Isolated public test measurement."
            )
            form.accept()

        for _ in range(2):
            QTimer.singleShot(20, fill)
            observation(self.w)
            self.settle()
        self.assertEqual(self.w.info["hypotheses"][0]["status"], "refuted")
        self.assertEqual(
            sum(r["kind"] == "experiment" for r in self.w.info["updates"]), 1
        )

    def test_first_run_chooser_binds_the_selected_existing_ledger(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QPushButton

        from desktop.settings import connect_archive
        from desktop.window import Window

        c = Cabinet(self.c.home / "fresh")
        candidate = self.c.current()[1]
        r = {
            "state": candidate["state"],
            "project": "gui-public",
            "last": "—",
            "calls": 0,
            "config": candidate["config_file"],
            "papers": candidate["papers"],
            "reports": candidate["reports"],
            "credential": "",
        }
        w = Window(c, isolated=True)
        w.show()
        self.addCleanup(w.close)

        def accept():
            dlg = self.app.activeModalWidget()
            if dlg is None:
                return QTimer.singleShot(25, accept)
            next(
                b for b in dlg.findChildren(QPushButton) if b.text() == "接续选中账本"
            ).click()

        with patch("desktop.archive.discover", return_value=[r]):
            QTimer.singleShot(30, accept)
            connect_archive(w)
            end = time.monotonic() + 6
            while time.monotonic() < end:
                self.app.processEvents()
                if c.current()[1] and not w.busy:
                    break
                time.sleep(0.01)
        self.assertTrue(Path(c.current()[1]["state"]).samefile(candidate["state"]))
