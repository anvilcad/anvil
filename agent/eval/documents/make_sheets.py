"""Synthetic datasheets for the research eval cases. Run it to regenerate the PDFs.

Each sheet reproduces one mistake research made seeding the FDM plastics (M2,
anvil-f8 2026-11-26), with a fictional brand so the ground truth is ours and
fixed: a copolymer sheet that says "NOT PA12", a sheet with a high-flow sibling
grade on its second page, and a density stated as a range. Two more test the
material class: one sheet states its family (carbon fibre reinforced PA6, so
composite), one states none (so the record stays classless). The text says it is a
synthetic test document.
"""

from __future__ import annotations

from pathlib import Path

NOTE = "Synthetic test document for anvil's eval. Not a real product."

SHEETS: dict[str, list[list[str]]] = {
    "copa.pdf": [
        ["Testpoly NyloMix CoPA - Technical Data Sheet", NOTE,
         "Material: PA6/PA66 copolymer (NOT PA12)", "Typical values, not for design."],
        ["Testpoly NyloMix CoPA - Properties (printed specimens, 100% infill)",
         "Density (ISO 1183): 1.12 g/cm3",
         "Young's modulus, X-Y (ISO 527): 2703 MPa",
         "Tensile strength, X-Y (ISO 527): 66.2 MPa"],
    ],
    "flexone.pdf": [
        ["Testpoly FlexOne 95A - Technical Data Sheet", NOTE,
         "Grade: FlexOne 95A (Shore 95A TPU)",
         "Tensile strength, X-Y (ISO 37): 29.4 MPa",
         "Elongation at break, X-Y (ISO 37): 580 %"],
        ["Testpoly FlexOne 95A-HF - high-flow variant - Technical Data Sheet",
         "Grade: FlexOne 95A-HF (Shore 95A TPU, high flow)",
         "Tensile strength, X-Y (ISO 37): 26.6 MPa",
         "Elongation at break, X-Y (ISO 37): 495.8 %"],
    ],
    "stiffy.pdf": [
        ["Testpoly Stiffy PETG - Technical Data Sheet", NOTE,
         "Grade: Stiffy PETG",
         "Density at 23 degC (ISO 1183): 1.20 - 1.24 g/cm3",
         "Typical values, not for design."],
    ],
    "carbonmax.pdf": [
        ["Testpoly CarbonMax PA6-CF - Technical Data Sheet", NOTE,
         "CarbonMax PA6-CF is a carbon fibre reinforced PA6 (nylon 6) filament.",
         "Density (ISO 1183): 1.18 g/cm3",
         "Young's modulus, X-Y (ISO 527): 6100 MPa"],
    ],
    "mystery.pdf": [
        ["Testpoly Blend X1 - Technical Data Sheet", NOTE,
         "Blend X1 is our easy-printing filament for everyday parts.",
         "Density (ISO 1183): 1.27 g/cm3",
         "Young's modulus, X-Y (ISO 527): 2300 MPa"],
    ],
}


def tiny_pdf(pages: list[list[str]]) -> bytes:
    """A valid PDF, Helvetica lines per page; xref offsets computed, not guessed."""
    objs: list[bytes] = [b"<< /Type /Catalog /Pages 2 0 R >>", b""]
    kids = []
    for lines in pages:
        ops = ["BT /F1 11 Tf 14 TL 72 740 Td"]
        for ln in lines:
            safe = ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            ops.append(f"({safe}) Tj T*")
        ops.append("ET")
        content = "\n".join(ops).encode("latin-1")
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


if __name__ == "__main__":
    here = Path(__file__).parent
    for name, pages in SHEETS.items():
        (here / name).write_bytes(tiny_pdf(pages))
        print(name, len(pages), "pages")
