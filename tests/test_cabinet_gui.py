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

    def test_navigation_search_and_diagnostic_jump(self):
        from desktop.pages import NAMES
        from PySide6.QtWidgets import QTableWidget, QPushButton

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
        from desktop.settings import edit
        from PySide6.QtWidgets import QSpinBox, QMessageBox, QPushButton
        from PySide6.QtCore import QTimer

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
