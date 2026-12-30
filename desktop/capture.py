"""Exercise the actual navigation in an isolated public, zero-budget workspace."""

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QPushButton, QSpinBox, QTableWidget

from .pages import NAMES


def capture_pages(window, folder):
    folder.mkdir(parents=True, exist_ok=True)
    keys = iter(NAMES)

    def next_page():
        if not window.ready or window.busy:
            return QTimer.singleShot(100, next_page)
        key = next(keys, None)
        if key is None:
            window.resize(915, 650)
            window.navigation["court"].click()
            return QTimer.singleShot(260, finish)
        window.navigation[key].click()

        def save():
            if window.busy:
                return QTimer.singleShot(100, save)
            if key == "library":
                listing = window.scroll.widget().findChild(QTableWidget)
                if not listing or not listing.rowCount() == window.info["papers"] > 0:
                    return QApplication.exit(5)
            if not window.grab().save(str(folder / (key + ".png"))):
                return QApplication.exit(2)
            if key == "court":
                return visit_court()
            next_page()

        QTimer.singleShot(160, save)

    def visit_court():
        from .study import Study
        from .widgets import Form

        scene = window.scroll.widget()
        for name in ("reading", "quiz", "seals", "help", "settings", "edict"):
            captured = []

            def grab(name=name, captured=captured):
                dlg = QApplication.activeModalWidget()
                if isinstance(dlg, Form if name == "edict" else Study):
                    captured.append(dlg.grab().save(str(folder / (name + ".png"))))
                if dlg:
                    dlg.reject()

            QTimer.singleShot(160, grab)
            scene.signs[name].click()
            if captured != [True]:
                return QApplication.exit(6)
        next_page()

    def finish():
        window.grab().save(str(folder / "compact.png"))
        window.resize(800, 560)
        window.open_library()
        QTimer.singleShot(200, compact_library)

    def compact_library():
        if window.scroll.horizontalScrollBar().maximum() or not window.grab().save(
            str(folder / "compact-library.png")
        ):
            return QApplication.exit(7)
        window.resize(1260, 830)
        window.navigation["resource"].click()

        def submit():
            dialog = QApplication.activeModalWidget()
            dialog.grab().save(str(folder / "budget-form.png"))
            dialog.findChild(QSpinBox, "field_lifetime.model_calls").setValue(1)
            dialog.accept()

        QTimer.singleShot(200, submit)
        from .settings import edit

        edit(window, "budget")
        QTimer.singleShot(150, review)

    def review():
        if window.busy:
            return QTimer.singleShot(100, review)
        if (
            window.current != "orders"
            or window.data["config"]["lifetime"]["model_calls"] != 0
        ):
            return QApplication.exit(3)
        window.grab().save(str(folder / "pending-order.png"))
        next(
            b
            for b in window.scroll.widget().findChildren(QPushButton)
            if b.text() == "驳回"
        ).click()
        QTimer.singleShot(100, close)

    def close():
        if window.busy:
            return QTimer.singleShot(100, close)
        QApplication.exit(0 if window.orders[0]["status"] == "驳回" else 4)

    next_page()
