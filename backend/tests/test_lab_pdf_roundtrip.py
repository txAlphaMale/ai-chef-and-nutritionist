"""A real PDF (text drawn in table columns, like a portal's print-to-PDF)
through the same extractor the app uses, then the lab parser. Guards the
seam the text fixtures cannot: that pdfplumber's reading of column layout
still yields lines the parser understands."""

from __future__ import annotations

from app.services import lab_import_service as imp
from app.services.recipe_service import extract_pdf_text


def _make_pdf(rows: list[list[tuple[int, str]]]) -> bytes:
    """Minimal one-page PDF; each row is [(x, text), ...] drawn at its own y."""
    ops = ["BT", "/F1 10 Tf"]
    y = 760
    for row in rows:
        for x, text in row:
            safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            ops.append(f"1 0 0 1 {x} {y} Tm ({safe}) Tj")
        y -= 16
    ops.append("ET")
    stream = "\n".join(ops).encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out


def test_column_layout_pdf_is_read_by_ordinary_code(db_session, monkeypatch):
    rows = [
        [(40, "Collected: 04/02/2026"), (300, "Reported: 04/03/2026")],
        [(40, "Test"), (220, "Result"), (300, "Flag"), (350, "Units"), (430, "Reference")],
        [(40, "Cholesterol, Total"), (220, "201"), (300, "H"), (350, "mg/dL"), (430, "100 - 199")],
        [(40, "HDL Cholesterol"), (220, "61"), (350, "mg/dL"), (430, ">39")],
        [(40, "Triglycerides"), (220, "88"), (350, "mg/dL"), (430, "0 - 149")],
        [(40, "LDL Chol Calc (NIH)"), (220, "122"), (300, "H"), (350, "mg/dL"), (430, "0 - 99")],
        [(40, "LDL/HDL Ratio"), (220, "2.0"), (430, "0.0 - 3.2")],
    ]
    text = extract_pdf_text(_make_pdf(rows))
    assert "Cholesterol, Total" in text
    monkeypatch.setattr(imp, "_call_text_model", lambda *a, **k: (_ for _ in ()).throw(AssertionError("model called")))
    out = imp.import_text(db_session, text)
    e = out["entries"][0]
    assert out["method"] == "text"
    assert e["entry_date"] == "2026-04-02"
    assert (e["total_cholesterol_mg_dl"], e["hdl_mg_dl"], e["triglycerides_mg_dl"], e["ldl_mg_dl"]) == (201, 61, 88, 122)


def test_textless_pdf_is_detected_as_scanned(db_session):
    pdf = _make_pdf([])  # a page with no text at all
    assert extract_pdf_text(pdf).strip() == ""


def test_scanned_pdf_pages_render_to_png():
    pages = imp.render_pdf_pages(_make_pdf([[(40, "hello")]]))
    assert len(pages) == 1 and pages[0][:8] == b"\x89PNG\r\n\x1a\n"


def test_scanned_pdf_goes_to_the_vision_model_and_rows_are_flagged(db_session, monkeypatch):
    import json

    rows = [{"label": "LDL Cholesterol", "result": "131", "unit": "mg/dL", "reference_range": None, "flag": None}]
    raw = json.dumps({"collected_date": "2026-05-05", "patient_name": None, "patient_dob": None, "rows": rows})
    monkeypatch.setattr(imp, "_call_vision_model", lambda db, png: (imp._parse_report(raw), raw))
    out = imp.import_scanned_pdf(db_session, _make_pdf([[(40, "hello")]]))
    e = out["entries"][0]
    assert out["method"] == "ai_scanned_pdf" and e["ldl_mg_dl"] == 131 and e["entry_date"] == "2026-05-05"
    assert any("no text layer" in w for w in e["warnings"])
