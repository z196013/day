"""Portable Windows desktop entry point and fixed-function subprocess dispatcher."""

import json
import os
import sys
import tempfile
from pathlib import Path


def main():
    if getattr(sys, "frozen", False) and Path(sys.executable).stem == "CabinetWorker":
        from desktop.worker import main as dispatch

        try:
            dispatch(sys.argv[1:])
            return 0
        except Exception as exc:  # noqa: BLE001 -- never emit private request bodies to a parent process
            print(json.dumps({"status": "failed", "type": type(exc).__name__}))
            return 1
    from PySide6.QtCore import QLockFile, QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox

    from desktop.model import Cabinet
    from desktop.window import Window
    from scripts.research_policy import ROOT

    app = QApplication(sys.argv)
    app.setApplicationName("科研内阁")
    app.setOrganizationName("DayResearch")
    capture = len(sys.argv) == 3 and sys.argv[1] == "--capture"
    tmp = tempfile.TemporaryDirectory() if capture else None
    home = (
        Path(tmp.name)
        if tmp
        else Path(os.environ.get("LOCALAPPDATA", Path.home())) / "DayResearchCabinet"
    )
    home.mkdir(parents=True, exist_ok=True)
    if sys.argv[1:] == ["--daily"]:
        from desktop.intel_schedule import background
        return background(home)
    lock = QLockFile(str(home / "desktop.lock"))
    if not lock.tryLock(50):
        QMessageBox.information(None, "科研内阁", "当前 Windows 账户已有打开的工作台。")
        return 0
    cabinet = Cabinet(home)
    if capture:
        cabinet.create(
            "public-catalog",
            "整理公开文献，比较图像复原研究所采用的观测条件。",
            "先登记证据，再判断研究方法的适用范围。",
            ROOT / "papers.db",
        )
    window = Window(cabinet, isolated=capture)
    window.show()
    if capture:
        from desktop.capture import capture_pages

        QTimer.singleShot(80, lambda: capture_pages(window, Path(sys.argv[2])))
    try:
        return app.exec()
    finally:
        lock.unlock()
        if tmp:
            tmp.cleanup()


if __name__ == "__main__":
    sys.exit(main())
