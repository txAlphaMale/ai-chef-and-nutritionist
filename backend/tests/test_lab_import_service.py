"""Orchestration: when the model is (not) used, and what happens to its rows."""

from __future__ import annotations

import json
import pathlib

from app.services import lab_import_service as imp

FIX = pathlib.Path(__file__).parent / "fixtures" / "lab_reports"


def _boom(*a, **k):  # the model must not be called on a readable report
    raise AssertionError("model was called")


def test_readable_report_makes_no_model_call(db_session, monkeypatch):
    monkeypatch.setattr(imp, "_call_text_model", _boom)
    out = imp.import_text(db_session, (FIX / "quest_style.txt").read_text())
    assert out["method"] == "text" and out["raw_model_output"] is None
    assert out["entries"][0]["ldl_mg_dl"] == 142


def _fake_model(rows, date=None):
    raw = json.dumps({"collected_date": date, "patient_name": None, "patient_dob": None, "rows": rows})
    return imp._parse_report(raw), raw


ODD_LAYOUT = "Results\nLow-density cholesterol is 141 as measured today\nCollected 02/02/2026\n"


def test_model_rows_must_exist_in_the_text(db_session, monkeypatch):
    rows = [
        {"label": "LDL Cholesterol", "result": "141", "unit": "mg/dL", "reference_range": None, "flag": None},
        {"label": "HDL Cholesterol", "result": "77", "unit": "mg/dL", "reference_range": None, "flag": None},
    ]
    monkeypatch.setattr(imp, "_call_text_model", lambda db, text: _fake_model(rows))
    # first word of label "ldl" is absent from the text, so even 141 is refused:
    out = imp.import_text(db_session, ODD_LAYOUT)
    e = out["entries"][0]
    assert e["ldl_mg_dl"] is None and e["hdl_mg_dl"] is None
    assert any("could not be found" in w for w in e["warnings"])


def test_verified_model_row_is_kept_and_converted_in_python(db_session, monkeypatch):
    text = "Something odd\nLDL Cholesterol (mmol/L): 3.1 here\nCollected 02/02/2026\n"
    rows = [{"label": "LDL Cholesterol", "result": "3.1", "unit": "mmol/L", "reference_range": None, "flag": None}]
    monkeypatch.setattr(imp, "_call_text_model", lambda db, t: _fake_model(rows))
    out = imp.import_text(db_session, text)
    e = out["entries"][0]
    assert out["method"] == "ai" and round(e["ldl_mg_dl"]) == 120
    assert e["entry_date"] == "2026-02-02"


def test_model_look_alike_label_is_ignored(db_session, monkeypatch):
    text = "x\nLDL/HDL Ratio 2.0\n"
    rows = [{"label": "LDL/HDL Ratio", "result": "2.0", "unit": None, "reference_range": None, "flag": None}]
    monkeypatch.setattr(imp, "_call_text_model", lambda db, t: _fake_model(rows))
    assert imp.import_text(db_session, text)["entries"] == []


def test_text_beats_model_and_disagreement_is_recorded():
    from app.services import lab_parse_service as lab

    text_rows = lab.parse_lab_lines("LDL Cholesterol 142 mg/dL")
    ai_rows = [lab.resolve_value("ldl_mg_dl", "LDL", "150", "mg/dL", source="ai_text")]
    merged = imp.merge(text_rows, ai_rows)
    assert len(merged) == 1 and merged[0].value == 142
    assert any("150" in w for w in merged[0].warnings)


def test_image_rows_are_kept_but_flagged_unverified(db_session, monkeypatch):
    rows = [{"label": "HDL", "result": "55", "unit": "mg/dL", "reference_range": None, "flag": None}]
    monkeypatch.setattr(imp, "_call_vision_model", lambda db, b: _fake_model(rows, "2026-03-03"))
    out = imp.import_image(db_session, b"png")
    e = out["entries"][0]
    assert e["hdl_mg_dl"] == 55 and e["entry_date"] == "2026-03-03"
    assert e["provenance"]["hdl_mg_dl"]["verified"] is None
    assert any("photo" in w for w in e["warnings"])


def test_csv_rows_with_different_dates_become_separate_entries(db_session, monkeypatch):
    monkeypatch.setattr(imp, "_call_text_model", _boom)
    text = "Test,Result,Units,Date\nLDL Cholesterol,140,mg/dL,2026-01-10\nHDL Cholesterol,50,mg/dL,2026-01-10\nTriglycerides,150,mg/dL,2026-01-10\nLDL Cholesterol,120,mg/dL,2026-05-10\n"
    out = imp.import_text(db_session, text)
    assert [e["entry_date"] for e in out["entries"]] == ["2026-01-10", "2026-05-10"]
    assert out["entries"][1]["ldl_mg_dl"] == 120
