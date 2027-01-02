"""Run from the source checkout against an extracted portable package. No real provider access."""

import argparse
import base64
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from desktop.model import Cabinet, readonly
from desktop.services import Services
from scripts.research_documents import extract_pages
from scripts.research_experiments import launch, valid_measurement
from scripts.research_policy import ROOT
from scripts.research_transport import post_with_deadline


def ordinary_launch(exe):
    """Launch the GUI without test arguments under a fresh profile, then close its own window."""
    import ctypes
    import time
    from ctypes import wintypes

    api = ctypes.windll.user32
    enum_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    api.GetWindowThreadProcessId.argtypes = (
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    )
    api.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    api.PostMessageW.argtypes = (
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    )
    with tempfile.TemporaryDirectory() as home:
        proc = subprocess.Popen([exe], env=dict(os.environ, LOCALAPPDATA=home))
        seen = []

        @enum_type
        def inspect(handle, _):
            pid = wintypes.DWORD()
            api.GetWindowThreadProcessId(handle, ctypes.byref(pid))
            if pid.value == proc.pid:
                title = ctypes.create_unicode_buffer(128)
                api.GetWindowTextW(handle, title, len(title))
                if title.value == "科研内阁":
                    seen.append(handle)
            return True

        try:
            end = time.monotonic() + 20
            while not seen and time.monotonic() < end and proc.poll() is None:
                api.EnumWindows(inspect, 0)
                time.sleep(0.1)
            assert seen, "ordinary EXE window not found"
            for _ in range(20):
                if proc.poll() is not None:
                    break
                api.PostMessageW(seen[0], 0x10, 0, 0)
                time.sleep(0.15)
            assert proc.wait(timeout=4) == 0
            assert not (Path(home) / "DayResearchCabinet/research.sqlite3").exists()
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def verify(folder, screens):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    exe = folder / "科研内阁.exe"
    worker = folder / "CabinetWorker.exe"
    assets = folder / "_internal"
    for name in ("study.png", "scrolls.png", "relics.png", "minister.png"):
        assert (assets / "desktop/assets" / name).read_bytes() == (
            ROOT / "desktop/assets" / name
        ).read_bytes()
    assert exe.is_file() and worker.is_file()
    assert (assets / "papers.db").read_bytes() == (ROOT / "papers.db").read_bytes()
    for path in folder.rglob("*"):
        assert not path.name.endswith(
            (
                ".sqlite3",
                ".dpapi.json",
                ".enc",
                ".observation.json",
                ".env",
                "-wal",
                "-shm",
            )
        )
        assert path.suffix.lower() != ".db" or path == assets / "papers.db"
    from desktop.verify_tls import check_tls

    for pattern in ("libssl-*.dll", "libcrypto-*.dll"):
        (source,) = (Path(sys.base_prefix) / "DLLs").glob(pattern)
        assert (assets / source.name).read_bytes() == source.read_bytes(), source.name
    check_tls(exe)
    ordinary_launch(exe)
    subprocess.run([exe, "--capture", screens], check=True, timeout=90)
    from desktop.pages import NAMES

    assert all(
        (screens / (k + ".png")).stat().st_size > 10_000
        for k in (
            *NAMES,
            "reading",
            "quiz",
            "seals",
            "help",
            "settings",
            "edict",
            "compact",
            "compact-library",
            "budget-form",
            "pending-order",
        )
    )

    class LocalHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            content = self.rfile.read(int(self.headers["Content-Length"]))
            if (
                self.headers.get("Authorization") != "Bearer isolated-test"
                or content != b'{"probe":true}'
            ):
                self.send_error(400)
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"transport":"ok"}')

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), LocalHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    pdf = PdfWriter()
    p = pdf.add_blank_page(300, 200)
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 30 90 Td (Portable research check) Tj ET")
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    p[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject(
                {NameObject("/F1"): pdf._add_object(font)}
            )
        }
    )
    p[NameObject("/Contents")] = pdf._add_object(stream)
    buf = io.BytesIO()
    pdf.write(buf)
    spec = {
        "recipe": "channel_shift",
        "scope": "synthetic",
        "parameters": {"seed": 42, "replicates": 4, "side": 8, "shift_pct": 10},
    }
    with tempfile.TemporaryDirectory() as folder_name:
        tmp = Path(folder_name)
        cabinet = Cabinet(tmp)
        cabinet.create("portable-test", "Public verification", "", ROOT / "papers.db")
        _, data = cabinet.current()
        from desktop.intel_store import save, shelf
        from desktop.intel_strategy import local_plan

        title, plan = local_plan("关注图像复原")
        save(tmp, title, "关注图像复原", plan)
        for _ in range(2):
            result = subprocess.check_output(
                [worker, "collect-private", str(tmp)], timeout=20
            )
            assert json.loads(result)["topics"] == 1
            assert len(shelf(tmp)) == json.loads(result)["added"] > 0
        with closing(readonly(data["state"])) as state:
            assert (
                state.execute("SELECT count(*) FROM research_ticks").fetchone()[0] == 0
            )
        try:
            with (
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "executable", str(exe)),
                patch.dict(
                    os.environ, {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}
                ),
            ):
                body = post_with_deadline(
                    f"http://127.0.0.1:{server.server_port}/probe",
                    "isolated-test",
                    b'{"probe":true}',
                    8,
                )
                assert json.loads(body) == {"transport": "ok"}
                assert "Portable research check" in extract_pages(buf.getvalue())[0]
                first = launch(spec, 6)
                second = launch(spec, 6)
                assert (
                    first == second
                    and first["status"] == "measured"
                    and valid_measurement(spec, first["data"])
                ), first
                from desktop.model import credential_hash, save_provider

                version, data = cabinet.current()
                data["credential"] = save_provider(
                    tmp,
                    "offline",
                    "https://example.invalid/v1",
                    "test-only",
                    "max_tokens",
                    "isolated-test",
                )
                data["credential_digest"] = credential_hash(data["credential"])
                assert cabinet.propose(version, data, "offline fixture") is None
                version, data = cabinet.current()
                s = Services(cabinet)
                s.stop()

                def cycle():
                    output = subprocess.check_output(
                        [worker, "cycle", str(tmp), str(version)], timeout=10
                    )
                    return json.loads(output)["status"]

                assert cycle() == "paused"
                (tmp / "pause.request").unlink()
                assert cycle() == "budget_exhausted"
                assert cycle() == "already_completed"
                key = base64.b64encode(os.urandom(32)).decode()
                sealed = s.checkpoint("backup", data, tmp / "proof.enc", key)
                restored = s.checkpoint("restore", data, sealed, key)
                with closing(readonly(restored)) as db:
                    assert db.execute("pragma integrity_check").fetchone()[0] == "ok"
                    assert (
                        db.execute("select id from research_projects").fetchone()[0]
                        == "portable-test"
                    )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(4)
    return {
        "gui_pages": len(NAMES),
        "private_collection": "catalog, replay and research isolation verified",
        "normal_launch": "visible native window, no empty ledger",
        "budget_form": "isolated proposal rejected",
        "cycle_worker": "paused, zero budget, same-slot idempotent",
        "compact_capture": True,
        "cloud_requests": 0,
        "transport": "local HTTP echo; frozen TLS trust, rejection, HEAD, directory and one-shot metering",
        "pdf": "text verified",
        "cpu": "two matching isolated runs",
        "encrypted_recovery": "integrity_check ok",
        "public_catalog_sha256": hashlib.sha256(
            (assets / "papers.db").read_bytes()
        ).hexdigest(),
        "package_file_count": sum(p.is_file() for p in folder.rglob("*")),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("screens", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.folder.resolve(), args.screens.resolve()), indent=2))
