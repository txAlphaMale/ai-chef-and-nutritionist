"""Lab-report import: orchestration over lab_parse_service.

Order of preference, most to least trustworthy:

1. **Deterministic text parse** (lab_parse_service.parse_lab_lines) --
   no model involved. Used alone whenever it recognises enough rows.
2. **Model copies rows it can see** (schema-constrained, no arithmetic),
   used when the text parse found little (an unusual layout), and for
   photos / scanned PDFs where there is no text to parse. Each row is then
   interpreted by the same Python as (1). A row from a TEXT source that
   cannot be found in that text is refused, not shown with a caveat.
   A row read from an image cannot be verified that way; it is kept but
   flagged, and the preview asks the user to compare it with the original.

Nothing is written here. The result is a preview the household confirms
through POST /api/health/metrics, like every other AI-driven intake path.
"""

from __future__ import annotations

import io

from sqlalchemy.orm import Session

from app.models import HouseholdMember
from app.schemas.ai_extraction import ExtractedLabReport, schema_of
from app.services import lab_parse_service as lab
from app.services import log_service, ollama_client

# How many recognised rows the text parse needs before the model is skipped
# entirely. Three is "this is plainly a lab table, not a coincidence".
DETERMINISTIC_ENOUGH = 3
MAX_SCANNED_PAGES = 4

LAB_ROWS_SCHEMA = schema_of(ExtractedLabReport)

LAB_ROWS_PROMPT = """\
Copy the lab results out of the report below, one object per result row, \
exactly as printed. Do NOT convert units, rename tests, or do any arithmetic.
- "label": the test name as printed (e.g. "LDL Cholesterol Calc").
- "result": ONLY the patient's own result for the current report, including \
a leading < or > if printed. Never a reference range, never a previous or \
prior result, never a goal or "optimal" value.
- "unit": the unit printed beside the result, or null.
- "reference_range": the printed reference range, or null.
- "flag": H, L, High, Low, * or similar if printed, else null.
- "collected_date": the date the sample was COLLECTED (not reported or \
printed), as printed, or null
- "patient_name" and "patient_dob": the patient's name and date of birth \
exactly as printed on the report, or null.
Include cholesterol (total, LDL, HDL, non-HDL), triglycerides, glucose, \
non-HDL cholesterol, hemoglobin A1c, apolipoprotein B, lipoprotein(a), \
glucose, insulin, uric acid, ALT, AST, hs-CRP, creatinine, eGFR, ferritin, \
vitamin D, vitamin B12, folate, TSH, tTG IgA, sodium, potassium, weight, \
waist and blood pressure rows. Skip everything else. If a value is not clearly printed, \
leave the row out -- never guess.

{content}"""


def match_patient(db: Session, name: str | None, dob) -> dict:
    """Which household member a report is for, from the name/DOB it prints.

    match      -- name AND date of birth agree with exactly one member.
    possible   -- one of them agrees with exactly one member and nothing
                  contradicts it.
    mismatch   -- the report prints an identity and NO member fits it.
    conflict   -- name fits one member but date of birth fits another.
    ambiguous  -- several members fit equally.
    unknown    -- the report prints no identity (e.g. a photo crop).
    The identity is for display and the wrong-person warning only."""
    out = {"status": "unknown", "member_id": None, "found_name": name, "found_dob": dob.isoformat() if dob else None}
    if not name and not dob:
        return out
    members = db.query(HouseholdMember).all()
    name_ok = {m.id for m in members if name and lab.name_matches(m.name, name)}
    dob_ok = {m.id for m in members if dob and m.birth_date and m.birth_date == dob}
    both = name_ok & dob_ok
    if len(both) == 1:
        out.update(status="match", member_id=next(iter(both)))
    elif len(both) > 1:
        out["status"] = "ambiguous"
    elif name_ok and dob_ok:
        out["status"] = "conflict"
    elif len(name_ok | dob_ok) == 1:
        # Only one printed fact agrees; it is fine unless the OTHER printed
        # fact exists and points nowhere (e.g. right name, different birth date).
        only = next(iter(name_ok | dob_ok))
        member = next(m for m in members if m.id == only)
        contradicts = bool(
            (name and dob and not dob_ok and member.birth_date and member.birth_date != dob)
            or (name and dob and not name_ok)
        )
        out.update(status="mismatch" if contradicts else "possible", member_id=None if contradicts else only)
    elif len(name_ok | dob_ok) > 1:
        out["status"] = "ambiguous"
    else:
        out["status"] = "mismatch"
    return out


def _call_text_model(db: Session, text: str) -> tuple[ExtractedLabReport | None, str]:
    budget = ollama_client.content_char_budget(db, prompt_overhead_chars=len(LAB_ROWS_PROMPT), response_reserve_tokens=2500)
    prompt = LAB_ROWS_PROMPT.format(content="Report:\n" + text[:budget])
    raw = ollama_client.chat_json(
        db,
        [{"role": "user", "content": prompt}],
        LAB_ROWS_SCHEMA,
        model=ollama_client.get_extraction_model(db),
        response_tokens=2500,
    )
    return _parse_report(raw), raw


def _call_vision_model(db: Session, image_bytes: bytes) -> tuple[ExtractedLabReport | None, str]:
    prompt = LAB_ROWS_PROMPT.format(content="The report is the attached image.")
    raw = ollama_client.describe_image_json(db, image_bytes, prompt, LAB_ROWS_SCHEMA, response_tokens=2500)
    return _parse_report(raw), raw


def _parse_report(raw: str) -> ExtractedLabReport | None:
    try:
        return ExtractedLabReport.model_validate_json(raw)
    except Exception:
        return None


def rows_to_results(report: ExtractedLabReport | None, source_text: str | None) -> list[lab.LabResult]:
    """Model rows -> LabResults, interpreted by Python. `source_text` is the
    document text to verify against, or None for an image (unverifiable)."""
    results: list[lab.LabResult] = []
    if report is None:
        return results
    for row in report.rows:
        key = lab.match_label(row.label)
        if key is None:
            continue
        verified: bool | None = None if source_text is None else lab.line_contains(source_text, row.label, row.result)
        source = "ai_image" if source_text is None else "ai_text"
        if key == "bp":
            fake = lab.parse_lab_lines(f"{row.label} {row.result} mmHg")
            res = fake[0] if fake else None
            if res:
                res.source, res.verified = source, verified
        else:
            res = lab.resolve_value(
                key, row.label, row.result, row.unit, flag=row.flag, reference=row.reference_range,
                source=source, verified=verified,
            )
        if res is None:
            continue
        if verified is False:
            res.warnings.append(
                "The AI reported this value but it could not be found in the document text -- not stored."
            )
            res.value = None
            res.systolic = res.diastolic = None
        elif verified is None:
            res.warnings.append("Read from a photo by the AI -- compare with the original before confirming.")
        results.append(res)
    return results


def merge(primary: list[lab.LabResult], secondary: list[lab.LabResult]) -> list[lab.LabResult]:
    """Text-parsed rows win. A model row for an analyte the text parse already
    found is dropped -- but a DISAGREEMENT is recorded on the winner."""
    have = {r.key: r for r in primary if r.value is not None or r.systolic is not None}
    out = list(primary)
    for r in secondary:
        mine = have.get(r.key)
        if mine is None:
            out.append(r)
        elif r.value is not None and mine.value is not None and abs(r.value - mine.value) > 1e-6:
            mine.warnings.append(f"The AI read {r.raw_value} for this; the text says {mine.raw_value}. The text was used.")
    return out


def results_to_entries(results: list[lab.LabResult], doc_date: str | None, doc_warnings: list[str]) -> list[dict]:
    """Group by per-row date (CSV exports) else the document date."""
    groups: dict[str | None, list[lab.LabResult]] = {}
    for r in results:
        groups.setdefault(r.row_date or doc_date, []).append(r)
    entries = []
    for d in sorted(groups, key=lambda x: (x is None, x or "")):
        e = lab.build_entry(groups[d], d, doc_warnings if d == doc_date or len(groups) == 1 else [])
        if lab.entry_has_values(e):
            entries.append(e)
        elif e["warnings"]:
            # Everything on this report was refused (qualified, implausible...). Keep the
            # row so the reasons are visible instead of an unexplained empty preview.
            entries.append(e)
    return entries


def import_text(db: Session, text: str, *, allow_ai: bool = True) -> dict:
    results = lab.parse_lab_lines(text)
    patient = match_patient(db, *lab.find_patient(text))
    found = sum(1 for r in results if r.value is not None or r.systolic is not None)
    doc_date, doc_warnings = lab.find_report_date(text)
    doc_warnings = [*doc_warnings, *lab.report_notes(text)]
    raw_output: str | None = None
    method = "text"
    if allow_ai and found < DETERMINISTIC_ENOUGH:
        report, raw_output = _call_text_model(db, text)
        ai_results = rows_to_results(report, text)
        if report and not doc_date:
            # A model-supplied date is accepted only if the same date really
            # appears somewhere in the text, in any format.
            ai_date = lab.parse_date_string(report.collected_date)
            if ai_date and ai_date in {d.isoformat() for d in lab.dates_in(text)}:
                doc_date, doc_warnings = ai_date, []
        results = merge(results, ai_results)
        method = "text+ai" if found else "ai"
    entries = results_to_entries(results, doc_date.isoformat() if hasattr(doc_date, "isoformat") else doc_date, doc_warnings)
    fasting = lab.report_fasting(text)
    for e in entries:
        e["fasting"] = fasting
    return {"entries": entries, "method": method, "raw_model_output": raw_output, "patient": patient}


def import_image(db: Session, image_bytes: bytes) -> dict:
    report, raw = _call_vision_model(db, image_bytes)
    results = rows_to_results(report, None)
    doc_date = lab.parse_date_string(report.collected_date) if report else None
    warnings = [] if doc_date else ["No date read from the photo -- choose one."]
    return {
        "entries": results_to_entries(results, doc_date, warnings),
        "method": "ai_image",
        "raw_model_output": raw,
        "patient": _patient_from_report(db, report),
    }


def _patient_from_report(db: Session, report: ExtractedLabReport | None) -> dict:
    if report is None:
        return match_patient(db, None, None)
    dob = lab.parse_date_string(report.patient_dob)
    from datetime import date as _date

    return match_patient(db, report.patient_name, _date.fromisoformat(dob) if dob else None)


def render_pdf_pages(pdf_bytes: bytes, limit: int = MAX_SCANNED_PAGES) -> list[bytes]:
    """PNG bytes of the first pages of a scanned (text-less) PDF."""
    import pdfplumber

    pages: list[bytes] = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page in pdf.pages[:limit]:
            buf = io.BytesIO()
            page.to_image(resolution=150).original.save(buf, format="PNG")
            pages.append(buf.getvalue())
    return pages


def import_scanned_pdf(db: Session, pdf_bytes: bytes) -> dict:
    results: list[lab.LabResult] = []
    raws: list[str] = []
    doc_date: str | None = None
    patient = match_patient(db, None, None)
    for png in render_pdf_pages(pdf_bytes):
        report, raw = _call_vision_model(db, png)
        if patient["status"] == "unknown" and report is not None and (report.patient_name or report.patient_dob):
            patient = _patient_from_report(db, report)
        raws.append(raw)
        results = merge(results, rows_to_results(report, None))
        doc_date = doc_date or (lab.parse_date_string(report.collected_date) if report else None)
    warnings = ["This PDF has no text layer; it was read as images."] + ([] if doc_date else ["No date read -- choose one."])
    log_service.info("lab_import", f"scanned PDF read via vision model: {len(results)} rows")
    return {"entries": results_to_entries(results, doc_date, warnings), "method": "ai_scanned_pdf", "raw_model_output": "\n".join(raws), "patient": patient}
