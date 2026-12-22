"""Acquire and extract bounded, attributable passages from public research PDFs."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

from . import collect_cv_papers as watch
from .research_query import COUNTER_RESULT, words
from .research_pdf_worker import MAX_PAGES, MAX_PDF_BYTES
from .research_ports import BudgetExhausted, ReceiptJournal
from .research_transport import NoRedirect


SECTION = re.compile(r"^(?:[\d.]+\s+)?(materials and methods|experimental setup|methodology|methods?|"
                     r"experiments?|results?|evaluation|discussion|limitations?|conclusions?)\s*[:.]?\s*$", re.I)


def public_pdf(item: dict) -> str:
    """Derive URLs from trusted document identifiers and restrict access to known public routes."""
    for value in (item.get("pdf_url", ""), item.get("url", "")):
        if not isinstance(value, str):
            continue
        try:
            url = urllib.parse.urlsplit(value)
            if url.scheme not in {"http", "https"} or url.username or url.password or url.port not in {None, 443}:
                continue
        except ValueError:
            continue
        if url.hostname in {"arxiv.org", "export.arxiv.org"} and re.fullmatch(
            r"/(?:abs|pdf)/(?:[0-9]{4}\.[0-9]{4,5}|[a-z-]+(?:\.[A-Z]{2})?/[0-9]{7})(?:v[0-9]+)?(?:\.pdf)?",
            url.path,
        ):
            identifier = url.path.split("/", 2)[-1].removesuffix(".pdf")
            return f"https://arxiv.org/pdf/{identifier}"
        if (url.hostname == "openaccess.thecvf.com" and not url.query and ".." not in url.path.split("/")
                and re.fullmatch(r"/content[A-Za-z0-9_/-]+/papers/[A-Za-z0-9_.-]+\.pdf", url.path)):
            return f"https://openaccess.thecvf.com{url.path}"
        if url.hostname == "openreview.net" and url.path in {"/forum", "/pdf"}:
            parameters = urllib.parse.parse_qs(url.query)
            ids = parameters.get("id", [])
            if len(ids) == 1 and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", ids[0]):
                return f"https://openreview.net/pdf?id={ids[0]}"
    return ""


def download_pdf(url: str) -> bytes:
    if not url or url != public_pdf({"url": url}):
        raise ValueError("unapproved_pdf_route")
    deadline = time.monotonic() + 30
    watch.RATE_LIMITER.wait(url, 3.2 if urllib.parse.urlsplit(url).hostname == "arxiv.org" else 1.0)
    request = urllib.request.Request(url, headers={"User-Agent": watch.DEFAULT_USER_AGENT, "Accept": "application/pdf"})
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=15) as response:
        data = bytearray()
        while time.monotonic() < deadline:
            chunk = response.read1(65_536)
            if not chunk:
                if not data.startswith(b"%PDF-"):
                    raise ValueError("response_is_not_pdf")
                return bytes(data)
            data.extend(chunk)
            if len(data) > MAX_PDF_BYTES:
                raise ValueError("pdf_exceeds_byte_limit")
    raise TimeoutError("pdf_download_deadline")


def extract_pages(data: bytes) -> list[str]:
    if len(data) > MAX_PDF_BYTES:
        raise ValueError("pdf_exceeds_byte_limit")
    try:
        dependencies = distribution("pypdf").locate_file("")
    except PackageNotFoundError:
        raise ValueError("missing_pypdf") from None
    env = {key: value for key, value in os.environ.items() if key.upper() in {"SYSTEMROOT", "WINDIR"}}
    script = Path(__file__).resolve().with_name("research_pdf_worker.py")
    with tempfile.TemporaryDirectory(prefix="day-pdf-") as directory:
        command = ([str(Path(sys.executable).with_name("CabinetWorker.exe")), "pdf"] if getattr(sys, "frozen", False)
                   else [sys.executable, "-I", "-S", "-X", "utf8", str(script), str(dependencies)])
        process = subprocess.run(command, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                 input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=18,
                                 cwd=directory, env=env)
    if process.returncode or len(process.stdout) > MAX_PAGES * 18_000 * 6 + 256:
        raise ValueError("pdf_parse_failed")
    pages = json.loads(process.stdout)
    if not isinstance(pages, list) or len(pages) > MAX_PAGES or any(
        not isinstance(page, str) or len(page) > 18_000 for page in pages
    ):
        raise ValueError("invalid_pdf_worker_response")
    return pages


def select_passages(pages: list[str], anchors: set[str], limit: int = 3) -> list[dict]:
    candidates = []
    section = ""
    for number, page in enumerate(pages, 1):
        # Carry section headings across pages and omit a detected bibliography.
        for line in re.split(r"\n(?=(?:[\d.]+\s+)?[A-Za-z][A-Za-z ]{2,28}\s*(?:\n|$))", page):
            head, _, rest = line.strip().partition("\n")
            if head.strip().casefold() in {"references", "bibliography"}:
                return rank_passages(candidates, limit)
            heading = SECTION.fullmatch(head.strip())
            if heading:
                section, line = heading.group(1).lower(), rest
            clean = watch.normalize_whitespace(line)
            for start in range(0, len(clean), 420):
                quote = clean[start:start + 550].strip()
                overlap = len(set(words(quote)) & anchors)
                if len(quote) < 80 or not overlap:
                    continue
                score = min(overlap, 8) + 2 * bool(COUNTER_RESULT.search(quote))
                score += 2 * section.startswith(("result", "limitation", "experiment", "evaluation"))
                candidates.append((score, {"page": number, "section": section, "text": quote}))
    return rank_passages(candidates, limit)


def rank_passages(candidates: list[tuple[int, dict]], limit: int) -> list[dict]:
    passages = []
    for _, candidate in sorted(candidates, key=lambda item: -item[0]):
        if any(candidate["text"][:100] in row["text"] for row in passages):
            continue
        passages.append({"id": f"P{len(passages) + 1}", **candidate})
        if len(passages) == limit:
            break
    return passages


class DocumentReview:
    def __init__(self, maximum: int, debit: Callable[[], None] | None = None, *, journal: ReceiptJournal | None = None) -> None:
        self.maximum = maximum
        self.debit = debit
        self.journal = journal
        self.attempts: list[dict] = []

    def enrich(self, excerpts: list[dict], evidence: dict[str, dict], searches: list[dict]) -> None:
        ranked = sorted(excerpts, key=lambda item: not any(
            row["lane"] in {"counter", "transfer"} and item["id"] in row["qualified_evidence"] for row in searches
        ))
        for excerpt in ranked:
            if len(self.attempts) == self.maximum:
                break
            item = evidence[excerpt["id"]]
            url = public_pdf(item)
            if not url:
                continue
            ordinal = len(self.attempts) + 1
            saved = None
            try:
                if self.journal:
                    saved = self.journal.begin("pdf", ordinal, [url, item["id"]], {"pdf_requests": 1}, {"url": url})
                elif self.debit:
                    self.debit()
            except BudgetExhausted:
                break
            record = {"evidence": excerpt["id"], "url": url}
            self.attempts.append(record)
            if saved and not saved.get("interrupted"):
                record.update(saved["record"], replayed=True)
                document = saved["document"]
            else:
                if saved:
                    record.update(status="interrupted")
                    document = None
                else:
                    document = self.acquire(url, item, searches, record)
                if self.journal:
                    self.journal.complete("pdf", ordinal, {"record": record, "document": document})
            if document:
                excerpt["document"] = item["document"] = document

    @staticmethod
    def acquire(url: str, item: dict, searches: list[dict], record: dict) -> dict | None:
        try:
            data = download_pdf(url)
            record.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
            pages = extract_pages(data)
            anchors = set(words(item["title"]))
            for search in searches:
                if item["id"] in search["evidence"]:
                    anchors.update(words(search["terms"][0]))
            passages = select_passages(pages, anchors, limit=2)
            record.update(pages_examined=len(pages), passages=len(passages), status="ok" if passages else "no_readable_passages")
            if passages:
                return {"url": url, "sha256": record["sha256"], "passages": passages}
        except urllib.error.HTTPError as exc:
            record.update(status="http_error", http_status=exc.code)
            exc.close()
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            record.update(status="failed", error=type(exc).__name__,
                          reason="extraction_timeout" if isinstance(exc, subprocess.TimeoutExpired) else str(exc)[:160])
        return None
