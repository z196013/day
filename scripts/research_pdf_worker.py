"""Isolated text extraction worker for public PDFs. Input is read only from stdin."""

import io
import json
import sys


MAX_PDF_BYTES = 8_000_000
MAX_PAGES = 16


def worker() -> None:
    if sys.platform.startswith("linux"):
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024**2, 512 * 1024**2))
        resource.setrlimit(resource.RLIMIT_CPU, (14, 16))
    # This fixed path comes from the installed package metadata in the trusted parent.
    if not getattr(sys, "frozen", False):
        sys.path.append(sys.argv[1])
    from pypdf import PdfReader

    data = sys.stdin.buffer.read(MAX_PDF_BYTES + 1)
    if len(data) > MAX_PDF_BYTES:
        raise ValueError("pdf_exceeds_byte_limit")
    reader = PdfReader(io.BytesIO(data), strict=False)
    pages = []
    for index in range(min(MAX_PAGES, len(reader.pages))):
        page = reader.pages[index]
        contents = page.get_contents()
        text = page.extract_text() if contents is not None and len(contents.get_data()) <= 8_000_000 else ""
        pages.append(text[:18_000])
    print(json.dumps(pages, ensure_ascii=False))


if __name__ == "__main__":
    worker()
