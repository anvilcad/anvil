from __future__ import annotations

import http.server
import shutil
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from anvil_agent import documents as D


def tiny_pdf(pages: list[str]) -> bytes:
    """A valid PDF with one line of Helvetica text per page (offsets computed, not guessed)."""
    objs: list[bytes] = [b"<< /Type /Catalog /Pages 2 0 R >>", b""]
    kids = []
    for text in pages:
        content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
        objs.append(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
        cid = len(objs)
        objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R "
                    b"/Resources << /Font << /F1 << /Type /Font /Subtype /Type1 "
                    b"/BaseFont /Helvetica >> >> >> >>" % cid)
        kids.append(len(objs))
    objs[1] = (b"<< /Type /Pages /Kids [" + b" ".join(b"%d 0 R" % k for k in kids)
               + b"] /Count %d >>" % len(kids))
    out, offs = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


SHEET = tiny_pdf(["PolyMide CoPA  Technical Data Sheet  NOT PA12",
                  "Density 1.12 g/cm3   Young's modulus X-Y 2703 MPa"])


@pytest.fixture()
def server() -> Iterator[str]:
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/blocked.pdf":
                self.send_response(403)
                self.end_headers()
                return
            body, ctype = ((SHEET, "application/pdf") if self.path == "/tds.pdf"
                           else (b"<html>hi</html>", "text/html"))
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a: object) -> None:
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


needs_reader = pytest.mark.skipif(
    shutil.which("pdftotext") is None and not __import__("importlib").util.find_spec("pypdf"),
    reason="no PDF text extractor here (pdftotext or pypdf)")


@needs_reader
def test_reads_pages_with_cites(server: str, tmp_path: Path) -> None:
    res = D.read(f"{server}/tds.pdf", scratch=tmp_path)
    assert res["pages_total"] == 2
    assert [p["page"] for p in res["pages"]] == [1, 2]
    assert "NOT PA12" in res["pages"][0]["text"]
    assert "2703 MPa" in res["pages"][1]["text"]
    assert res["pages"][1]["cite"] == f"{server}/tds.pdf#page=2"
    only = D.read(f"{server}/tds.pdf", pages="2", scratch=tmp_path)
    assert [p["page"] for p in only["pages"]] == [2]


def test_block_is_reported_as_a_block(server: str, tmp_path: Path) -> None:
    with pytest.raises(D.DocumentError, match=r"refused the download \(HTTP 403\).*block"):
        D.read(f"{server}/blocked.pdf", scratch=tmp_path)


def test_html_goes_to_webfetch(server: str, tmp_path: Path) -> None:
    with pytest.raises(D.DocumentError, match="not a PDF.*WebFetch"):
        D.read(f"{server}/page", scratch=tmp_path)


def test_parse_pages() -> None:
    assert D.parse_pages("2-4,7,3", 6) == [2, 3, 4]
    assert D.parse_pages(None, 3) == [1, 2, 3]


def test_no_extractor_is_a_plain_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import builtins

    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(SHEET)
    monkeypatch.setattr(D.shutil, "which", lambda _: None)
    real = builtins.__import__

    def no_pypdf(name: str, *a: object, **k: object) -> object:
        if name == "pypdf":
            raise ImportError(name)
        return real(name, *a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(builtins, "__import__", no_pypdf)
    with pytest.raises(D.DocumentError, match="cannot read PDFs"):
        D.pages_text(pdf)
