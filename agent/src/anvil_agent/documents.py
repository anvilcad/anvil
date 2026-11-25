"""Read a PDF datasheet for the research agent, with page numbers for citations.

WebFetch cannot read PDFs, and manufacturer datasheets are mostly PDFs: on
2026-11-26 research could not seed PA-CF because every sheet it found was one
(anvil-f8, M2). This fetches the file into the session's scratch directory and
extracts text per page: `pdftotext -layout` (poppler) when it is installed,
else pypdf when it is importable, else a plain "cannot read PDFs here" error.

A refusal by the site (401, 403, 429) is reported as what it is, a block. It
is not retried and not worked around: no other user agent, no proxy.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import __version__

MAX_BYTES = 25 * 1024 * 1024
MAX_CHARS = 60_000
TIMEOUT_S = 60
USER_AGENT = f"anvil-research/{__version__} (materials datasheet reader)"


class DocumentError(Exception):
    pass


def download(url: str, dest: Path) -> tuple[Path, str]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Accept": "application/pdf,*/*;q=0.5"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:  # http(s) only: read() checks the scheme
            final = r.geturl()
            data = r.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 402, 403, 429):
            raise DocumentError(f"{url}: the site refused the download (HTTP {exc.code}). That "
                                "is a block, not a glitch: find the document elsewhere or put "
                                "the property in not_found") from exc
        raise DocumentError(f"{url}: HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise DocumentError(f"{url}: could not download: {exc}") from exc
    if len(data) > MAX_BYTES:
        raise DocumentError(f"{url}: larger than {MAX_BYTES // 2**20} MiB")
    if not data.startswith(b"%PDF"):
        raise DocumentError(f"{url}: not a PDF (it starts {data[:16]!r}); open web pages with "
                            "WebFetch")
    f = dest / (hashlib.sha256(data).hexdigest()[:16] + ".pdf")
    f.write_bytes(data)
    return f, final


def pages_text(pdf: Path) -> tuple[list[str], str]:
    """Text of every page, in order, and the extractor that produced it."""
    exe = shutil.which("pdftotext")
    if exe:
        out = subprocess.run([exe, "-layout", "-enc", "UTF-8", str(pdf), "-"],
                             capture_output=True, timeout=120, check=False)
        if out.returncode == 0:
            pages = out.stdout.decode("utf-8", "replace").split("\f")
            if pages and not pages[-1].strip():
                pages.pop()  # pdftotext ends the last page with a form feed too
            return pages, "pdftotext"
    try:
        from pypdf import PdfReader  # type: ignore[import-not-found]  # optional fallback
    except ImportError:
        if exe:
            raise DocumentError(f"pdftotext could not read this PDF: "
                                f"{out.stderr.decode(errors='replace')[:200]}") from None
        raise DocumentError("this machine cannot read PDFs: neither pdftotext (poppler) "
                            "nor pypdf is installed") from None
    return [p.extract_text() or "" for p in PdfReader(str(pdf)).pages], "pypdf"


def parse_pages(spec: str | None, total: int) -> list[int]:
    """'2-4,7' -> [2, 3, 4, 7] (1-based, clipped to the document)."""
    if not spec:
        return list(range(1, total + 1))
    out: list[int] = []
    for part in str(spec).split(","):
        a, _, b = part.strip().partition("-")
        lo, hi = int(a), int(b or a)
        out += [p for p in range(lo, hi + 1) if 1 <= p <= total and p not in out]
    return out


def read(url: str, *, pages: str | None = None, scratch: Path | None = None) -> dict[str, Any]:
    if not url.startswith(("http://", "https://")):
        raise DocumentError("url must be http(s)")
    dest = scratch or Path(tempfile.mkdtemp(prefix="anvil-docs-"))
    dest.mkdir(parents=True, exist_ok=True)
    pdf, final = download(url, dest)
    texts, how = pages_text(pdf)
    chosen = parse_pages(pages, len(texts))
    out_pages: list[dict[str, Any]] = []
    used, left = 0, []
    for p in chosen:
        t = texts[p - 1].strip()
        if used + len(t) > MAX_CHARS and out_pages:
            left.append(p)
            continue
        out_pages.append({"page": p, "cite": f"{url}#page={p}", "text": t})
        used += len(t)
    res: dict[str, Any] = {
        "url": url, "final_url": final, "pages_total": len(texts), "extractor": how,
        "sha256": hashlib.sha256(pdf.read_bytes()).hexdigest(), "pages": out_pages,
        "cite_as": "the page's cite, then the table or line: '<url>#page=N (Table 2, X-Y)'"}
    if left:
        res["not_returned"] = {"pages": left,
                               "why": f"over {MAX_CHARS} characters; ask for them with pages"}
    if not any(pg["text"] for pg in out_pages):
        res["warning"] = ("no text on these pages: the PDF is probably scanned images, which "
                          "this tool cannot read; do not guess values from it")
    return res
