"""Pydantic request/response models for health-metric trend tracking.
BMI is deliberately excluded from the writable fields -- it's always
computed server-side from weight_kg + the member's height_cm (see
routers/health.py) rather than trusted from the client."""

from __future__ import annotations

import datetime as dt
from datetime import date

from pydantic import BaseModel, ConfigDict


class HealthMetricEntryBase(BaseModel):
    entry_date: date
    weight_kg: float | None = None
    # Backlog B8.2 -- daily step total; see HealthMetricEntry's own
    # docstring comment for why this stays a single integer, not a
    # fuller activity model.
    steps: int | None = None
    ldl_mg_dl: float | None = None
    hdl_mg_dl: float | None = None
    total_cholesterol_mg_dl: float | None = None
    triglycerides_mg_dl: float | None = None
    blood_pressure_systolic: int | None = None
    blood_pressure_diastolic: int | None = None
    blood_glucose_mg_dl: float | None = None
    # Backlog B18.1 -- see app/models/health.py for why Lp(a) carries its
    # own unit instead of being normalized to one scale.
    apob_mg_dl: float | None = None
    lpa_value: float | None = None
    lpa_unit: str | None = None  # mg_dl | nmol_l
    hba1c_percent: float | None = None
    waist_cm: float | None = None
    # 2026-11-30 -- extra imported labs; units are fixed in the field name
    # (see health_metrics.py for labels and typical ranges).
    non_hdl_mg_dl: float | None = None
    fasting_insulin_uiu_ml: float | None = None
    uric_acid_mg_dl: float | None = None
    alt_u_l: float | None = None
    ast_u_l: float | None = None
    hscrp_mg_l: float | None = None
    creatinine_mg_dl: float | None = None
    egfr_ml_min: float | None = None
    ferritin_ng_ml: float | None = None
    vitamin_d_ng_ml: float | None = None
    b12_pg_ml: float | None = None
    folate_ng_ml: float | None = None
    tsh_miu_l: float | None = None
    ttg_iga_u_ml: float | None = None
    sodium_mmol_l: float | None = None
    potassium_mmol_l: float | None = None
    fasting: int | None = None  # 1 fasting | 0 not fasting | None unknown
    notes: str | None = None


class HealthMetricEntryCreate(HealthMetricEntryBase):
    household_member_id: int | None = None
    source: str = "manual"  # manual|import


class HealthMetricEntryUpdate(BaseModel):
    entry_date: date | None = None
    household_member_id: int | None = None
    weight_kg: float | None = None
    steps: int | None = None
    ldl_mg_dl: float | None = None
    hdl_mg_dl: float | None = None
    total_cholesterol_mg_dl: float | None = None
    triglycerides_mg_dl: float | None = None
    blood_pressure_systolic: int | None = None
    blood_pressure_diastolic: int | None = None
    blood_glucose_mg_dl: float | None = None
    # Backlog B18.1 -- see app/models/health.py for why Lp(a) carries its
    # own unit instead of being normalized to one scale.
    apob_mg_dl: float | None = None
    lpa_value: float | None = None
    lpa_unit: str | None = None  # mg_dl | nmol_l
    hba1c_percent: float | None = None
    waist_cm: float | None = None
    # 2026-11-30 -- extra imported labs; units are fixed in the field name
    # (see health_metrics.py for labels and typical ranges).
    non_hdl_mg_dl: float | None = None
    fasting_insulin_uiu_ml: float | None = None
    uric_acid_mg_dl: float | None = None
    alt_u_l: float | None = None
    ast_u_l: float | None = None
    hscrp_mg_l: float | None = None
    creatinine_mg_dl: float | None = None
    egfr_ml_min: float | None = None
    ferritin_ng_ml: float | None = None
    vitamin_d_ng_ml: float | None = None
    b12_pg_ml: float | None = None
    folate_ng_ml: float | None = None
    tsh_miu_l: float | None = None
    ttg_iga_u_ml: float | None = None
    sodium_mmol_l: float | None = None
    potassium_mmol_l: float | None = None
    fasting: int | None = None  # 1 fasting | 0 not fasting | None unknown
    notes: str | None = None


class HealthMetricEntryRead(HealthMetricEntryBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    household_member_id: int | None = None
    bmi: float | None = None
    source: str


class MetricTrend(BaseModel):
    latest_value: float
    latest_date: date
    baseline_value: float
    baseline_date: date
    delta: float
    days_span: int


class HealthTrendsResponse(BaseModel):
    household_member_id: int
    weight_kg: MetricTrend | None = None
    bmi: MetricTrend | None = None
    ldl_mg_dl: MetricTrend | None = None
    hdl_mg_dl: MetricTrend | None = None
    total_cholesterol_mg_dl: MetricTrend | None = None


# --- Bloodwork import (backlog B8.1) ---------------------------------------


class HealthBloodworkEntryPreview(BaseModel):
    """One extracted-but-unconfirmed row. `entry_date` is a plain string
    (not `date`) and every numeric field stays nullable/unvalidated on
    purpose -- this is a preview for the user to review/edit/reject, not
    a write; the real validation happens at POST /api/health/metrics
    once the user confirms a row, same preview-then-confirm discipline
    as recipe import."""

    entry_date: str | None = None
    weight_kg: float | None = None
    ldl_mg_dl: float | None = None
    hdl_mg_dl: float | None = None
    total_cholesterol_mg_dl: float | None = None
    triglycerides_mg_dl: float | None = None
    blood_pressure_systolic: int | None = None
    blood_pressure_diastolic: int | None = None
    blood_glucose_mg_dl: float | None = None
    # Backlog B18.1 -- see app/models/health.py for why Lp(a) carries its
    # own unit instead of being normalized to one scale.
    apob_mg_dl: float | None = None
    lpa_value: float | None = None
    lpa_unit: str | None = None  # mg_dl | nmol_l
    hba1c_percent: float | None = None
    waist_cm: float | None = None
    # 2026-11-30 -- extra imported labs; units are fixed in the field name
    # (see health_metrics.py for labels and typical ranges).
    non_hdl_mg_dl: float | None = None
    fasting_insulin_uiu_ml: float | None = None
    uric_acid_mg_dl: float | None = None
    alt_u_l: float | None = None
    ast_u_l: float | None = None
    hscrp_mg_l: float | None = None
    creatinine_mg_dl: float | None = None
    egfr_ml_min: float | None = None
    ferritin_ng_ml: float | None = None
    vitamin_d_ng_ml: float | None = None
    b12_pg_ml: float | None = None
    folate_ng_ml: float | None = None
    tsh_miu_l: float | None = None
    ttg_iga_u_ml: float | None = None
    sodium_mmol_l: float | None = None
    potassium_mmol_l: float | None = None
    fasting: int | None = None  # 1 fasting | 0 not fasting | None unknown
    # Why a number is or is not here: warnings (conversions, refused
    # values, ambiguous columns) and per-field provenance (label as
    # printed, raw value, unit, converted?, verified against the text?).
    warnings: list[str] = []
    provenance: dict[str, dict] = {}


class HealthPatientMatch(BaseModel):
    """Who the report says it is for, and which household member that is.
    Read from the document only to warn about a wrong-person import; the
    name and date of birth are shown in the preview and never stored.
    status: match | possible | mismatch | conflict | ambiguous | unknown"""

    status: str = "unknown"
    member_id: int | None = None
    found_name: str | None = None
    found_dob: str | None = None


class HealthBloodworkImportResponse(BaseModel):
    entries: list[HealthBloodworkEntryPreview]
    patient: HealthPatientMatch = HealthPatientMatch()
    # "text" (read by ordinary code, no AI), "text+ai", "ai" (text the code
    # could not read), "ai_image", "ai_scanned_pdf". The preview says so.
    method: str = "text"
    # None when no model was involved.
    raw_model_output: str | None = None


# --- Wearable/health-platform import (backlog B8.2) ------------------------


class HealthWearableEntryPreview(BaseModel):
    """One extracted-but-unconfirmed daily row from an Apple Health /
    Health Connect / other wearable export -- same preview-then-confirm
    discipline as HealthBloodworkEntryPreview above (and reuses the same
    POST /api/health/metrics confirm endpoint), just a narrower field
    set (weight + steps, not lab values)."""

    entry_date: str | None = None
    weight_kg: float | None = None
    steps: int | None = None


class HealthWearableImportResponse(BaseModel):
    entries: list[HealthWearableEntryPreview]
    # "apple_health" (deterministic XML parse) | "ai_extracted" (any
    # other file, extracted via the same free-text Ollama pipeline
    # bloodwork import uses) -- see health_service.py's module comment
    # for why Health Connect specifically has no native path here.
    source_detail: str
    raw_model_output: str | None = None


# --- Import-row confirm (dedup/merge) and the results overview ----------------


class HealthImportRowResponse(BaseModel):
    """created: a new entry. merged: filled blanks on an existing entry for
    that member and date. duplicate: every value was already there."""

    status: str
    entry: HealthMetricEntryRead | None = None
    added_fields: list[str] = []


class OverviewMember(BaseModel):
    id: int
    name: str


class OverviewCell(BaseModel):
    value: float | None = None
    display: str | None = None  # e.g. "128/82", "75 nmol/L" -- composite rows
    unit: str | None = None
    date: dt.date | None = None
    status: str | None = None  # low | high | normal | None
    range: str | None = None


class OverviewRow(BaseModel):
    key: str
    label: str
    unit: str
    group: str
    cells: dict[str, OverviewCell]  # keyed by str(member id)


class HealthOverviewResponse(BaseModel):
    members: list[OverviewMember]
    rows: list[OverviewRow]
