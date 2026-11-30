"""Tests for the B8.1 bloodwork import parsing/extraction helpers --
same "pure function, no DB/Ollama" test style as recipe_service's own
parse_recipe_response tests. The router's job-queue wiring itself isn't
exercised here (no live Ollama reaches this sandbox, same standing
constraint as every other AI-consuming endpoint in this project); what's
tested is the defensive parsing that has to handle real, imperfect model
output.
"""

from __future__ import annotations

from app.services import health_service

# --- extract_bloodwork_text -------------------------------------------------


def test_extract_bloodwork_text_plain_text():
    raw = b"LDL: 110 mg/dL\nHDL: 55 mg/dL\n"
    assert health_service.extract_bloodwork_text(raw, "labs.txt", "text/plain") == raw.decode("utf-8")


def test_extract_bloodwork_text_csv_by_extension():
    raw = b"test,value,unit\nLDL,110,mg/dL\n"
    result = health_service.extract_bloodwork_text(raw, "export.csv", "")
    assert "LDL" in result and "110" in result


def test_extract_bloodwork_text_pdf_dispatches_to_the_pdf_extractor(monkeypatch):
    """Named for the seam, not the library behind it: extract_pdf_text
    moved from pypdf to pdfplumber on 2026-08-06 and this test is about
    the dispatch, which did not change."""
    called = {}

    def fake_extract_pdf_text(pdf_bytes):
        called["bytes"] = pdf_bytes
        return "extracted pdf text"

    monkeypatch.setattr(health_service, "extract_pdf_text", fake_extract_pdf_text)
    result = health_service.extract_bloodwork_text(b"%PDF-1.4 fake", "report.pdf", "application/pdf")
    assert result == "extracted pdf text"
    assert called["bytes"] == b"%PDF-1.4 fake"


def test_extract_bloodwork_text_handles_bad_decode_gracefully():
    # Non-UTF8 bytes with no recognizable PDF marker -- errors="replace"
    # means this never raises, just produces replacement characters.
    raw = b"\xff\xfe\x00\x01"
    result = health_service.extract_bloodwork_text(raw, "weird.bin", "")
    assert isinstance(result, str)
