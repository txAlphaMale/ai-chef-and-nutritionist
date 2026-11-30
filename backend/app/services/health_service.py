"""Health/nutrition business logic: BMI calculation and categorization,
trend computation over HealthMetricEntry history, and building the
health/knowledge-file grounding text injected into meal-plan generation
(meal_plan_service.py) so plans can steer toward healthy numbers without
the household having to spell that out every time.

Pure/testable functions (compute_bmi, bmi_category, compute_metric_trend,
format_member_health_line, _format_knowledge_excerpts) are kept separate
from the DB-touching wrappers around them, same pattern as inventory_
service.py, recipe_service.py, and meal_plan_service.py.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy.orm import Session

from app.models import HealthMetricEntry, HouseholdMember
from app.services import health_metrics, knowledge_service, ollama_client
from app.services.recipe_service import _extract_json_object, _safe_float, _safe_int, extract_pdf_text

# --- BMI -----------------------------------------------------------------


def compute_bmi(weight_kg: float | None, height_cm: float | None) -> float | None:
    if not weight_kg or not height_cm or height_cm <= 0:
        return None
    height_m = height_cm / 100
    return round(weight_kg / (height_m**2), 1)


def waist_to_height_ratio(waist_cm: float | None, height_cm: float | None) -> float | None:
    """Backlog B18.3 (2026-08-18). Shown BESIDE BMI, never instead of it.

    The 2025 Lancet Commission on clinical obesity moved diagnosis off BMI
    alone toward BMI plus an anthropometric measure, because BMI cannot
    distinguish where mass sits and central adiposity is what carries the
    cardiometabolic risk this household is trying to move. Waist-to-height
    is the cheapest such measure -- a tape measure and a number already on
    the member's profile.

    Deliberately returns a RATIO and nothing else. No category, no
    threshold, no "your risk is". Interpreting it is a clinician's job and
    this app does not have the standing to hand somebody a risk label. The
    UI shows the number and the trend; that is what a feedback loop needs.
    """
    if not waist_cm or not height_cm or height_cm <= 0:
        return None
    return round(waist_cm / height_cm, 3)


def bmi_category(bmi: float) -> str:
    """Standard WHO adult BMI bands. Informational only -- not medical
    advice; surfaced in the UI/AI grounding as a rough signal, not a
    diagnosis."""
    if bmi < 18.5:
        return "underweight"
    if bmi < 25:
        return "normal"
    if bmi < 30:
        return "overweight"
    return "obese"


# --- Trend computation -----------------------------------------------------


def compute_metric_trend(entries: list[dict], field: str, window_days: int = 90) -> dict | None:
    """entries: list of dicts with an "entry_date" (date) key and the
    metric field, in any order. Compares the most recent data point
    against the oldest data point within `window_days` of it (falling
    back to the oldest data point overall if none fall inside the
    window) -- e.g. "down 3kg over the last 62 days". Returns None if
    fewer than 2 non-null points exist for this field."""
    points = [(e["entry_date"], e[field]) for e in entries if e.get(field) is not None]
    if len(points) < 2:
        return None
    points.sort(key=lambda p: p[0])  # ascending by date
    latest_date, latest_value = points[-1]
    cutoff = latest_date - timedelta(days=window_days)
    candidates = [p for p in points[:-1] if p[0] >= cutoff]
    baseline_date, baseline_value = candidates[0] if candidates else points[0]
    return {
        "latest_value": latest_value,
        "latest_date": latest_date,
        "baseline_value": baseline_value,
        "baseline_date": baseline_date,
        "delta": round(latest_value - baseline_value, 2),
        "days_span": (latest_date - baseline_date).days,
    }


# --- Meal-plan grounding: household health context ------------------------
#
# Consumed by meal_plan_service.gather_generation_context() so generation
# can favor lower-cholesterol, appropriately-portioned meals when a
# member's numbers suggest it, without the household having to restate
# their goals in every generation request.


def format_member_health_line(name: str, latest: dict, weight_trend: dict | None) -> str:
    parts = []
    if latest.get("weight_kg") is not None:
        parts.append(f"weight {latest['weight_kg']}kg")
    if latest.get("bmi") is not None:
        parts.append(f"BMI {latest['bmi']} ({bmi_category(latest['bmi'])})")
    if latest.get("ldl_mg_dl") is not None:
        parts.append(f"LDL {latest['ldl_mg_dl']} mg/dL")
    if latest.get("hdl_mg_dl") is not None:
        parts.append(f"HDL {latest['hdl_mg_dl']} mg/dL")
    if latest.get("total_cholesterol_mg_dl") is not None:
        parts.append(f"total cholesterol {latest['total_cholesterol_mg_dl']} mg/dL")
    # Backlog B18.1. These reach the meal-plan prompt for the same reason
    # LDL always has: they are what this household is trying to move, and a
    # planner that cannot see them is steering blind. Lp(a) carries its unit
    # into the text rather than being normalized -- see the model.
    if latest.get("apob_mg_dl") is not None:
        parts.append(f"ApoB {latest['apob_mg_dl']} mg/dL")
    if latest.get("lpa_value") is not None and latest.get("lpa_unit"):
        unit = "mg/dL" if latest["lpa_unit"] == "mg_dl" else "nmol/L"
        parts.append(f"Lp(a) {latest['lpa_value']} {unit}")
    if latest.get("hba1c_percent") is not None:
        parts.append(f"HbA1c {latest['hba1c_percent']}%")
    if latest.get("waist_cm") is not None:
        parts.append(f"waist {latest['waist_cm']}cm")
    if latest.get("waist_to_height") is not None:
        parts.append(f"waist-to-height {latest['waist_to_height']}")
    if not parts:
        return ""

    line = f"{name}: " + ", ".join(parts)
    if weight_trend and weight_trend["delta"] != 0:
        direction = "down" if weight_trend["delta"] < 0 else "up"
        line += f"; weight {direction} {abs(weight_trend['delta'])}kg over the last {weight_trend['days_span']} days"
    return line


def _latest_value_per_metric(entry_dicts: list[dict]) -> dict:
    """The most recent non-null reading of EACH metric, not the fields of
    the most recent entry.

    Fixed 2026-08-18, alongside B18.1. This previously took
    `entry_dicts[0]` -- the newest entry -- which meant a member who logged
    a weight this morning handed the meal-plan prompt a health line with no
    cholesterol in it at all, because a lipid panel and a weigh-in are
    almost never the same row. The planner then steered for a household
    whose LDL it could not see. Same defect, and the same fix, as the Home
    dashboard's `_health_section`.

    `entry_dicts` must be newest-first, which is how the caller queries.
    """
    latest: dict = {}
    for entry in entry_dicts:
        for field, value in entry.items():
            if field == "entry_date":
                continue
            if value is not None and field not in latest:
                latest[field] = value
    return latest


def _entry_value_dict(e: HealthMetricEntry) -> dict:
    """Every tracked value of one entry, by field name (newest-first callers
    feed these to _latest_value_per_metric)."""
    fields = [m.key for m in health_metrics.METRICS] + [
        "blood_pressure_systolic", "blood_pressure_diastolic", "lpa_value", "lpa_unit", "fasting",
    ]
    d = {f: getattr(e, f, None) for f in dict.fromkeys(fields)}
    d["entry_date"] = e.entry_date
    return d


def out_of_range_summary(latest: dict, sex: str | None) -> str:
    """"uric acid 8.1 mg/dL (high), ALT 62 U/L (high); diet factors commonly
    linked: ..." for the metrics outside their typical range, or "".
    Only flagged metrics appear -- an in-range result adds nothing the
    planner needs. See health_metrics for what the ranges are and are not."""
    flagged, hints = [], []
    for m in health_metrics.METRICS:
        status = health_metrics.metric_status(m.key, latest.get(m.key), sex)
        if status in ("low", "high"):
            flagged.append(f"{m.label} {latest[m.key]:g} {m.unit} ({status})")
            if m.diet_hint and m.diet_hint not in hints:
                hints.append(m.diet_hint)
    if health_metrics.lpa_status(latest.get("lpa_value"), latest.get("lpa_unit")) == "high":
        unit = "mg/dL" if latest["lpa_unit"] == "mg_dl" else "nmol/L"
        flagged.append(f"Lp(a) {latest['lpa_value']:g} {unit} (high)")
    if health_metrics.bp_status(latest.get("blood_pressure_systolic"), latest.get("blood_pressure_diastolic")) == "high":
        flagged.append(f"blood pressure {latest['blood_pressure_systolic']}/{latest['blood_pressure_diastolic']} (high)")
        hints.append("sodium and overall dietary pattern")
    if not flagged:
        return ""
    text = "outside typical lab range: " + ", ".join(flagged)
    if hints:
        text += "; diet factors commonly linked: " + ", ".join(hints)
    return text


def out_of_range_labels(db: Session) -> dict[str, list[str]]:
    """{member name: ["LDL cholesterol (high)", ...]} -- WHICH tests are outside
    their typical range and in which direction, with NO values, dates or
    units. For text that leaves this app (the Gemini brief), where the numbers
    themselves should stay a deliberate choice."""
    out: dict[str, list[str]] = {}
    for member in db.query(HouseholdMember).all():
        entries = (
            db.query(HealthMetricEntry)
            .filter_by(household_member_id=member.id)
            .order_by(HealthMetricEntry.entry_date.desc())
            .all()
        )
        if not entries:
            continue
        latest = _latest_value_per_metric([_entry_value_dict(e) for e in entries])
        labels = []
        for m in health_metrics.METRICS:
            status = health_metrics.metric_status(m.key, latest.get(m.key), member.sex)
            if status in ("low", "high"):
                labels.append(f"{m.label} ({status})")
        if health_metrics.lpa_status(latest.get("lpa_value"), latest.get("lpa_unit")) == "high":
            labels.append("Lipoprotein(a) (high)")
        if health_metrics.bp_status(latest.get("blood_pressure_systolic"), latest.get("blood_pressure_diastolic")) == "high":
            labels.append("Blood pressure (high)")
        if labels:
            out[member.name] = labels
    return out


def build_health_context_summary(db: Session) -> str:
    members = db.query(HouseholdMember).all()
    lines = []
    for member in members:
        entries = (
            db.query(HealthMetricEntry)
            .filter_by(household_member_id=member.id)
            .order_by(HealthMetricEntry.entry_date.desc())
            .all()
        )
        if not entries:
            continue
        entry_dicts = [_entry_value_dict(e) for e in entries]
        latest = _latest_value_per_metric(entry_dicts)
        # Waist-to-height needs the member's height, which lives on the
        # member rather than the entry (B18.3).
        latest["waist_to_height"] = waist_to_height_ratio(latest.get("waist_cm"), member.height_cm)
        weight_trend = compute_metric_trend(entry_dicts, "weight_kg")
        line = format_member_health_line(member.name, latest, weight_trend)
        if line:
            flagged = out_of_range_summary(latest, member.sex)
            if flagged:
                line += "; " + flagged
            lines.append(line)
    return "\n".join(lines)


# --- Meal-plan/chat grounding: nutritionist knowledge files ----------------
#
# Retrieval-based: knowledge_service.search_knowledge embeds `query` and
# returns only the top-k most relevant chunks across the knowledge base,
# so grounding scales past a handful of short files rather than quietly
# truncating large or numerous ones out. See knowledge_service.py's module docstring for the full
# design writeup (chunking, embedding, retrieval, and what was
# deliberately NOT ported from the Fiduciary project this was modeled
# on). `query` should be whatever text best represents what the caller
# actually needs grounded -- meal_plan_service builds one from household
# dietary restrictions/goals; chat_service uses the user's actual
# message, the more natural fit for per-turn retrieval.


def _format_knowledge_results(results: list[dict]) -> str:
    if not results:
        return ""
    return "\n\n".join(f"[{r['source']}]\n{r['text']}" for r in results)


def build_knowledge_context(db: Session, query: str, k: int = 4) -> str:
    results = knowledge_service.search_knowledge(db, query, k=k)
    return _format_knowledge_results(results)


# --- Bloodwork import (backlog B8.1) ---------------------------------------
#
# Metrics were previously only enterable one field at a time via the manual
# form, which the backlog text correctly called out as unrealistic to keep
# up with -- nobody types in six numbers from a lab report every quarter.
# NOTE (2026-11-30): extraction moved to lab_parse_service / lab_import_service
# (deterministic text parse first, schema-constrained row copying second, unit
# conversion and source verification in Python). What remains here is text
# extraction and the date/unit helpers shared with the wearable path.
#
# Same architecture as every other unstructured-document import in this app
# (recipe text/PDF/photo, inventory vision-intake, receipt OCR): extract
# text (or hand a photo straight to the vision model), ask Ollama for
# strict JSON, defensively parse whatever comes back, and return a PREVIEW
# for the user to review/edit -- nothing is written to health_metric_entries
# here. The frontend confirms each accepted row through the existing
# POST /api/health/metrics endpoint, same "preview then reuse the real
# create endpoint" discipline as recipe import and the dining-out
# send-to-meal-plan flow, so BMI still gets computed the one existing way
# rather than duplicating that logic.
#
# Deliberately NOT a per-lab column-mapping profile system the way B10.3's
# order-history importer is: a grocery receipt's column layout is far more
# consistent within one retailer than lab report WORDING is even within one
# lab (LDL alone shows up as "LDL", "LDL Cholesterol", "LDL Cholesterol
# Calc", "LDL-C", etc., often on the same page as an HDL/total/triglyceride
# panel with its own separate wording quirks) -- free-text LLM extraction
# is the better-fitting tool here, the same conclusion recipe/receipt
# import already reached for their own free-text sources.
#
# Unit conversion is asked of the model directly in the prompt (lbs->kg,
# mmol/L->mg/dL) rather than attempted as a separate deterministic pass
# afterward, since which unit a given lab report used has to be read from
# the same unstructured text being parsed anyway. This is honestly a
# weaker guarantee than the deterministic unit_conversion_service used
# elsewhere in this app (B5.3/B10.5) -- flagged plainly in the prompt's own
# "ai_estimated"-equivalent framing below and in HealthPage.jsx's import
# panel copy, not silently presented as exact.

def extract_bloodwork_text(raw_bytes: bytes, filename: str, content_type: str) -> str:
    """Plain-text extraction for the two non-image bloodwork import file
    types (PDF lab reports, CSV/plain-text exports) -- mirrors recipe_
    service.extract_pdf_text's usage exactly. Image files are handled
    separately by the router via ollama_client.describe_image, same
    split as recipe import's photo branch, since a vision call needs the
    raw bytes directly rather than an extracted-text intermediate."""
    filename_lower = (filename or "").lower()
    if content_type == "application/pdf" or filename_lower.endswith(".pdf"):
        return extract_pdf_text(raw_bytes)
    try:
        return raw_bytes.decode("utf-8", errors="replace")
    except Exception:
        return ""


def _parse_entry_date(value) -> str | None:
    """Returns an ISO "YYYY-MM-DD" string if `value` parses as one,
    else None -- never raises. Kept as a string (not a `date`) here since
    this is a JSON-preview response, not a DB write; routers/health.py's
    existing HealthMetricEntryCreate does the real date validation at
    confirm time."""
    if not value or not isinstance(value, str):
        return None
    from datetime import datetime as _datetime

    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m-%d-%Y", "%d/%m/%Y", "%B %d, %Y", "%b %d, %Y", "%d-%b-%Y", "%m/%d/%y"):
        try:
            return _datetime.strptime(value.strip(), fmt).date().isoformat()
        except ValueError:
            continue
    return None


# The only two things `lpa_unit` may be. Anything else the model returns is
# discarded rather than stored, because a value whose scale is unknown is
# worse than no value -- it would join a trend line it does not belong to.
LPA_UNITS = ("mg_dl", "nmol_l")


def normalize_lpa_unit(raw) -> str | None:
    """Accepts the shapes a lab report and a model actually produce --
    "mg/dL", "MG_DL", "nmol/L", "nmol per L" -- and returns one of
    LPA_UNITS or None. Never guesses: an unrecognized unit is None, and
    the caller drops the value with it."""
    if raw is None:
        return None
    text = str(raw).strip().lower().replace(" ", "").replace("/", "_").replace("-", "_")
    if text in ("mg_dl", "mgdl", "mg_perdl", "mg_per_dl"):
        return "mg_dl"
    if text in ("nmol_l", "nmoll", "nmol_perl", "nmol_per_l"):
        return "nmol_l"
    return None


# --- Import-row confirm: no duplicates, fill-the-blanks merge -----------------

_NON_VALUE_FIELDS = {"entry_date", "household_member_id", "source", "notes", "bmi"}
# lpa_unit and BP travel with their value; compared as a unit/pair, below.
_PAIRED = {"lpa_unit"}


class ImportConflict(Exception):
    def __init__(self, conflicts: list[dict]):
        super().__init__("conflicting values on that date")
        self.conflicts = conflicts


def _same(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= 1e-6
    return a == b


def merge_import_row(db: Session, member_id: int, entry_date, values: dict) -> tuple[str, HealthMetricEntry | None, list[str]]:
    """Add one imported row for a member without duplicating anything.

    Looks at the member's existing entries for that DATE:
      - no entry               -> created
      - some values new        -> merged into the newest entry that day (blanks only)
      - all values present     -> duplicate (nothing written)
      - a value differs        -> ImportConflict; NOTHING is written
    Re-uploading the same report is therefore harmless, and a second report
    from the same draw (an A1c PDF beside the lipid PDF) joins the first
    entry instead of making a second one."""
    same_day = (
        db.query(HealthMetricEntry)
        .filter_by(household_member_id=member_id, entry_date=entry_date)
        .order_by(HealthMetricEntry.id.desc())
        .all()
    )
    incoming = {k: v for k, v in values.items() if v is not None and k not in _NON_VALUE_FIELDS and k not in _PAIRED}
    if "lpa_value" in incoming and not values.get("lpa_unit"):
        incoming.pop("lpa_value")  # a bare Lp(a) number never joins a trend (see models/health.py)
    if not same_day:
        return "created", None, list(incoming)

    conflicts, to_fill = [], []
    for field, value in incoming.items():
        present = [getattr(e, field) for e in same_day if getattr(e, field) is not None]
        if any(_same(p, value) for p in present):
            if field == "lpa_value" and not any(
                _same(e.lpa_value, value) and e.lpa_unit == values.get("lpa_unit") for e in same_day
            ):
                conflicts.append({"field": field, "existing": present[0], "incoming": value})
            continue
        if present:
            conflicts.append({"field": field, "existing": present[0], "incoming": value})
        else:
            to_fill.append(field)
    if conflicts:
        raise ImportConflict(conflicts)
    if not to_fill:
        return "duplicate", same_day[0], []
    target = same_day[0]
    for field in to_fill:
        setattr(target, field, incoming[field])
    if "lpa_value" in to_fill:
        target.lpa_unit = values.get("lpa_unit")
    if values.get("notes") and not target.notes:
        target.notes = values["notes"]
    return "merged", target, to_fill


# --- Results overview: each metric a row, each member a column ---------------


def build_overview(db: Session) -> dict:
    """Latest value of EVERY tracked metric per member, with the date of the
    entry it came from and whether it is outside its typical range. A metric
    nobody has a value for still gets a row (cells empty -> "N/A" in the UI),
    so a gap in the household's data is visible rather than hidden."""
    members = db.query(HouseholdMember).order_by(HouseholdMember.id).all()
    latest_by_member: dict[int, dict[str, tuple]] = {}  # key -> (value, date, entry)
    for m in members:
        entries = (
            db.query(HealthMetricEntry)
            .filter_by(household_member_id=m.id)
            .order_by(HealthMetricEntry.entry_date.desc(), HealthMetricEntry.id.desc())
            .all()
        )
        got: dict[str, tuple] = {}
        for e in entries:
            for key in [mt.key for mt in health_metrics.METRICS] + ["blood_pressure", "lpa"]:
                if key in got:
                    continue
                if key == "blood_pressure":
                    if e.blood_pressure_systolic is not None and e.blood_pressure_diastolic is not None:
                        got[key] = ((e.blood_pressure_systolic, e.blood_pressure_diastolic), e.entry_date)
                elif key == "lpa":
                    if e.lpa_value is not None and e.lpa_unit:
                        got[key] = ((e.lpa_value, e.lpa_unit), e.entry_date)
                else:
                    v = getattr(e, key, None)
                    if v is not None:
                        got[key] = (v, e.entry_date)
        latest_by_member[m.id] = got

    def cell_for(member, key):
        hit = latest_by_member[member.id].get(key)
        if hit is None:
            return {}
        value, d = hit
        if key == "blood_pressure":
            return {"display": f"{value[0]}/{value[1]}", "date": d, "unit": "mmHg",
                    "status": health_metrics.bp_status(*value), "range": "< 130/80"}
        if key == "lpa":
            unit = "mg/dL" if value[1] == "mg_dl" else "nmol/L"
            return {"value": value[0], "unit": unit, "date": d, "status": health_metrics.lpa_status(*value),
                    "range": f"< {health_metrics.LPA_HI[value[1]]:g} {unit}"}
        return {"value": value, "date": d, "status": health_metrics.metric_status(key, value, member.sex),
                "range": health_metrics.range_text(key, member.sex)}

    rows = []
    order = {g: i for i, g in enumerate(health_metrics.GROUPS)}
    spec = [(m.key, m.label, m.unit, m.group) for m in health_metrics.METRICS]
    spec += [("blood_pressure", "Blood pressure", "mmHg", "Body"), ("lpa", "Lipoprotein(a)", "mg/dL or nmol/L", "Lipids")]
    spec.sort(key=lambda r: order[r[3]])  # stable: keeps registry order within a group
    for key, label, unit, group in spec:
        rows.append({"key": key, "label": label, "unit": unit, "group": group,
                     "cells": {str(m.id): cell_for(m, key) for m in members}})
    return {"members": [{"id": m.id, "name": m.name} for m in members], "rows": rows}


# --- Wearable/health-platform import (backlog B8.2) -------------------
#
# Scoped to what could actually be VERIFIED rather than guessed, per
# this app's standing "never guess a format, or say so" discipline (the
# same discipline B10.3's Walmart research and B4.3's FoodKeeper sourcing
# both already document). Two paths:
#
# 1. Apple Health's `export.xml` (optionally inside the `export.zip` the
#    Health app produces via Share -> Export All Health Data) is a real,
#    stable, long-documented XML format -- HKQuantityTypeIdentifierBodyMass
#    and HKQuantityTypeIdentifierStepCount records, each with a `value`,
#    `unit`, and `startDate`. Parsed deterministically below, no AI call
#    needed at all for this path.
#
# 2. Everything else (a Google Health Connect export, a Withings CSV, a
#    third-party wearable-export tool's own file) is routed through the
#    SAME free-text Ollama extraction pipeline the old bloodwork prompt
#    already established, via a sibling WEARABLE_IMPORT_PROMPT. This is a
#    deliberate choice, not a fallback of convenience: verified live
#    that Android Health Connect's own native
#    "export" is a proprietary backup ZIP meant for Health-Connect-to-
#    Health-Connect restore, not a documented, stable third-party-
#    parseable schema -- no official JSON/CSV export format exists to
#    build a deterministic parser against, the same class of gap this
#    app hit with Walmart's purchase history (B10.3). Rather than guess
#    at an undocumented format and silently misparse it, this reuses the
#    same free-text/CSV extraction path bloodwork import already proved
#    out -- a household exporting via a third-party Health Connect tool
#    (several of which produce CSV) or a Withings export gets a real,
#    working import path, just not a hand-built parser for a format that
#    was never actually verified to exist in a stable, public shape.

WEARABLE_IMPORT_PROMPT = """\
Extract daily body-weight and step-count entries from the content below \
(a Health Connect, Withings, or other fitness/health app export) and \
respond with ONLY a JSON object (no other text, no markdown fences) with \
a single key "entries": an array of objects, one per distinct calendar \
date found in the content. Each entry object has these keys, using null \
for anything not actually present -- NEVER invent a plausible-sounding \
number (use at most 90 entries; if the export has more, take the most recent):
- "entry_date": string "YYYY-MM-DD", or null if genuinely not stated
- "weight_kg": body weight in KILOGRAMS -- convert from pounds if the \
source uses lbs (kg = lbs / 2.20462), or null
- "steps": integer step count for that date (if the source has multiple \
step readings for the same date, sum them into one daily total), or null

Content:
{content}"""


def extract_wearable_text(raw_bytes: bytes, filename: str, content_type: str) -> str:
    """Same plain-text extraction as extract_bloodwork_text, for the
    AI-extraction (non-Apple-Health) path -- PDF via pypdf, else decoded
    as UTF-8 text (covers CSV/JSON/plain-text exports alike, since the
    model reads the raw text either way)."""
    return extract_bloodwork_text(raw_bytes, filename, content_type)


def run_wearable_extraction(db: Session, content: str) -> str:
    """Schema-constrained (ExtractedWearableReport), deterministic sampling --
    the same mechanism every other extraction path uses, replacing the old
    free-text prompt that relied on the bracket-scanning fallback."""
    from app.schemas.ai_extraction import ExtractedWearableReport, schema_of

    budget = ollama_client.content_char_budget(
        db, prompt_overhead_chars=len(WEARABLE_IMPORT_PROMPT), response_reserve_tokens=3000
    )
    prompt = WEARABLE_IMPORT_PROMPT.format(content=content[:budget])
    return ollama_client.chat_json(
        db,
        [{"role": "user", "content": prompt}],
        schema_of(ExtractedWearableReport),
        model=ollama_client.get_extraction_model(db),
        response_tokens=3000,
    )


def parse_wearable_ai_response(raw_text: str) -> list[dict]:
    """Same defensive-JSON-object-extraction discipline as
    the old bloodwork parser. Drops entries with neither weight nor
    steps -- a date-only row with nothing else extracted isn't worth a
    preview row."""
    data = _extract_json_object(raw_text)
    entries_raw = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries_raw, list):
        return []

    entries = []
    for e in entries_raw:
        if not isinstance(e, dict):
            continue
        entry = {
            "entry_date": _parse_entry_date(e.get("entry_date")),
            "weight_kg": _safe_float(e.get("weight_kg")),
            "steps": _safe_int(e.get("steps")),
        }
        if entry["weight_kg"] is not None or entry["steps"] is not None:
            entries.append(entry)
    return entries


# Apple HealthKit type identifiers this importer actually reads --
# deliberately a small, verified set (weight + steps, matching the
# backlog's own "weight and activity" framing) rather than attempting
# every HK type an export.xml can contain.
_APPLE_HEALTH_WEIGHT_TYPE = "HKQuantityTypeIdentifierBodyMass"
_APPLE_HEALTH_STEPS_TYPE = "HKQuantityTypeIdentifierStepCount"


def _apple_health_xml_bytes(raw_bytes: bytes, filename: str) -> bytes:
    """Apple's Health app exports a `export.zip` containing `export.xml`
    (usually nested under an `apple_health_export/` folder) -- but also
    accepts a raw, already-unzipped `export.xml` upload directly, since
    a household may have already extracted it. Returns the raw XML bytes
    either way."""
    filename_lower = (filename or "").lower()
    if filename_lower.endswith(".zip") or raw_bytes[:2] == b"PK":
        import zipfile
        from io import BytesIO

        with zipfile.ZipFile(BytesIO(raw_bytes)) as zf:
            xml_names = [n for n in zf.namelist() if n.lower().endswith("export.xml")]
            if not xml_names:
                raise ValueError("This .zip doesn't contain an export.xml -- is it a real Apple Health export?")
            # Prefer the shortest matching path -- Apple nests the real
            # export at "apple_health_export/export.xml"; a longer match
            # is more likely to be the separate, much larger
            # "export_cda.xml" clinical-records companion file, which
            # this importer doesn't parse.
            xml_names.sort(key=len)
            return zf.read(xml_names[0])
    return raw_bytes


def parse_apple_health_export(raw_bytes: bytes, filename: str) -> list[dict]:
    """Deterministic, no-Ollama parse of an Apple Health export.xml (or
    the export.zip containing one). Streams via `iterparse` and clears
    each `<Record>` element immediately after reading it -- a real
    multi-year export.xml can be hundreds of MB to multiple GB and
    holding the whole tree in memory (a plain `ET.parse`) is not viable
    on the modest hardware this app targets.

    Aggregation, per calendar day (the `startDate` attribute's first 10
    characters -- Apple's own "YYYY-MM-DD HH:MM:SS +ZZZZ" format, so a
    plain string slice is correct and doesn't need a timezone-aware
    datetime parse):
    - weight: the LAST sample of the day wins (a body-weight scale is
      typically stepped on once, at most a handful of times, per day --
      most-recent is a more sensible "the weight for that day" signal
      than an average across a handful of same-day readings).
    - steps: SUMMED across the day -- HealthKit records step counts as
      many small increments throughout the day (each walk/errand is its
      own sample), so summing is the only aggregation that produces a
      correct daily total; taking "the last one" would silently report
      only the day's final short walk.

    Unit handling: weight can be exported in "lb" or "kg" (whatever the
    device/Health app was set to at recording time, which can genuinely
    vary sample-to-sample if the household changed their unit
    preference partway through their Health history) -- converted to kg
    per-sample before aggregation, never assumed constant across the
    whole file."""
    import io
    from xml.etree import ElementTree as ET

    xml_bytes = _apple_health_xml_bytes(raw_bytes, filename)

    daily_weight_kg: dict[str, float] = {}
    daily_steps: dict[str, float] = {}

    with io.BytesIO(xml_bytes) as stream:
        for _event, elem in ET.iterparse(stream, events=("end",)):
            if elem.tag != "Record":
                continue
            record_type = elem.get("type")
            day = (elem.get("startDate") or "")[:10]
            if day and record_type == _APPLE_HEALTH_WEIGHT_TYPE:
                value = _safe_float(elem.get("value"))
                unit = (elem.get("unit") or "").strip().lower()
                if value is not None:
                    kg = value / 2.20462 if unit in ("lb", "lbs", "pound", "pounds") else value
                    daily_weight_kg[day] = kg  # last-wins: later records overwrite earlier same-day ones
            elif day and record_type == _APPLE_HEALTH_STEPS_TYPE:
                value = _safe_float(elem.get("value"))
                if value is not None:
                    daily_steps[day] = daily_steps.get(day, 0) + value
            elem.clear()  # bound memory use across a very large export

    all_days = sorted(set(daily_weight_kg) | set(daily_steps))
    return [
        {
            "entry_date": day,
            "weight_kg": round(daily_weight_kg[day], 2) if day in daily_weight_kg else None,
            "steps": round(daily_steps[day]) if day in daily_steps else None,
        }
        for day in all_days
    ]
