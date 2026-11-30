"""The one list of tracked health metrics: label, unit, group, typical range.

Drives the results overview, the "outside typical range" line the meal
planner sees, and (by key) the lab parser's entry fields. Pure data plus two
small functions, so it is testable without a database.

About the ranges. They are the commonly printed adult reference intervals,
used ONLY to notice that a number is outside what labs usually call normal,
so the planner can steer food choices and the household can see it at a
glance. They are not diagnoses and Chef does not hand out risk labels. A
lab's own printed range for a given report can differ (methods and
populations differ); that printed range is shown in the import preview.
Where the usual range depends on sex, the member's `sex` picks it, and an
unknown sex uses the wider (less alarming) bound.

`diet_hint` is deliberately short and limited to associations that are
standard in nutrition references; it is context for the planner, not advice.
A metric with no `lo`/`hi` is displayed but never flagged.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Metric:
    key: str  # HealthMetricEntry field name
    label: str
    unit: str
    group: str
    lo: float | None = None  # below this = "low"
    hi: float | None = None  # at or above this = "high" when hi_inclusive else above
    hi_inclusive: bool = False  # True: value >= hi is high ("<100" style limits)
    lo_f: float | None = None  # sex-specific overrides
    lo_m: float | None = None
    hi_f: float | None = None
    hi_m: float | None = None
    diet_hint: str | None = None


GROUPS = ["Body", "Lipids", "Blood sugar", "Liver & kidney", "Inflammation", "Nutrients & minerals", "Thyroid", "Celiac"]

METRICS: list[Metric] = [
    Metric("weight_kg", "Weight", "kg", "Body"),
    Metric("bmi", "BMI", "kg/m²", "Body"),
    Metric("waist_cm", "Waist", "cm", "Body"),
    Metric("steps", "Steps (daily)", "steps", "Body"),
    # BP is one row in the overview, built from two columns; see bp_status().
    Metric("total_cholesterol_mg_dl", "Total cholesterol", "mg/dL", "Lipids", hi=200, hi_inclusive=True,
           diet_hint="saturated fat and soluble fiber"),
    Metric("ldl_mg_dl", "LDL cholesterol", "mg/dL", "Lipids", hi=100, hi_inclusive=True,
           diet_hint="saturated fat, soluble fiber, plant sterols"),
    Metric("hdl_mg_dl", "HDL cholesterol", "mg/dL", "Lipids", lo_m=40, lo_f=50, lo=40,
           diet_hint="unsaturated fats, refined carbohydrate"),
    Metric("triglycerides_mg_dl", "Triglycerides", "mg/dL", "Lipids", hi=150, hi_inclusive=True,
           diet_hint="refined carbohydrate, added sugar, alcohol"),
    Metric("non_hdl_mg_dl", "Non-HDL cholesterol", "mg/dL", "Lipids", hi=130, hi_inclusive=True,
           diet_hint="saturated fat and soluble fiber"),
    Metric("apob_mg_dl", "ApoB", "mg/dL", "Lipids", hi=90, hi_inclusive=True,
           diet_hint="saturated fat and soluble fiber"),
    # Lp(a) is stored with its own unit; its range is unit-specific (see lpa_status).
    Metric("blood_glucose_mg_dl", "Glucose", "mg/dL", "Blood sugar", lo=70, hi=100, hi_inclusive=True,
           diet_hint="refined carbohydrate and meal composition"),
    Metric("hba1c_percent", "HbA1c", "%", "Blood sugar", hi=5.7, hi_inclusive=True,
           diet_hint="carbohydrate quality and fiber"),
    Metric("fasting_insulin_uiu_ml", "Fasting insulin", "µIU/mL", "Blood sugar", lo=2, hi=25,
           diet_hint="refined carbohydrate and meal composition"),
    Metric("uric_acid_mg_dl", "Uric acid", "mg/dL", "Liver & kidney", lo_f=2.4, lo_m=3.4, hi_f=6.0, hi_m=7.0, hi=7.0,
           diet_hint="purine-rich foods, alcohol, fructose-sweetened drinks"),
    Metric("alt_u_l", "ALT", "U/L", "Liver & kidney", hi=56,
           diet_hint="alcohol, added sugar, saturated fat"),
    Metric("ast_u_l", "AST", "U/L", "Liver & kidney", hi=40,
           diet_hint="alcohol, added sugar, saturated fat"),
    Metric("creatinine_mg_dl", "Creatinine", "mg/dL", "Liver & kidney", lo_f=0.59, lo_m=0.74, hi_f=1.04, hi_m=1.35, lo=0.59, hi=1.35,
           diet_hint="protein, sodium and potassium amounts -- defer to the clinician"),
    Metric("egfr_ml_min", "eGFR", "mL/min/1.73m²", "Liver & kidney", lo=60,
           diet_hint="protein, sodium and potassium amounts -- defer to the clinician"),
    Metric("sodium_mmol_l", "Sodium", "mmol/L", "Liver & kidney", lo=135, hi=145),
    Metric("potassium_mmol_l", "Potassium", "mmol/L", "Liver & kidney", lo=3.5, hi=5.1),
    Metric("hscrp_mg_l", "hs-CRP", "mg/L", "Inflammation", hi=3.0, hi_inclusive=True,
           diet_hint="overall dietary pattern (whole foods, fiber, fish)"),
    Metric("ferritin_ng_ml", "Ferritin", "ng/mL", "Nutrients & minerals", lo_f=11, lo_m=24, hi_f=307, hi_m=336, lo=11, hi=336,
           diet_hint="iron-containing foods (low) -- or defer to the clinician (high)"),
    Metric("vitamin_d_ng_ml", "Vitamin D (25-OH)", "ng/mL", "Nutrients & minerals", lo=30, hi=100,
           diet_hint="fatty fish, fortified foods"),
    Metric("b12_pg_ml", "Vitamin B12", "pg/mL", "Nutrients & minerals", lo=200, hi=900,
           diet_hint="animal-source or fortified foods"),
    Metric("folate_ng_ml", "Folate", "ng/mL", "Nutrients & minerals", lo=4,
           diet_hint="leafy greens, legumes, fortified grains"),
    Metric("tsh_miu_l", "TSH", "mIU/L", "Thyroid", lo=0.4, hi=4.0),
    Metric("ttg_iga_u_ml", "tTG-IgA", "U/mL (lab-specific)", "Celiac"),
]

METRICS_BY_KEY: dict[str, Metric] = {m.key: m for m in METRICS}

# Lp(a): two units, two ranges (see models/health.py for why they are never converted).
LPA_HI = {"mg_dl": 30.0, "nmol_l": 75.0}

# Fields a lab parse may fill (health_metrics keys the parser knows) -- the
# registry's lab-sourced subset, in one place for schemas and the merge logic.
NEW_LAB_FIELDS = [
    "non_hdl_mg_dl", "fasting_insulin_uiu_ml", "uric_acid_mg_dl", "alt_u_l", "ast_u_l", "hscrp_mg_l",
    "creatinine_mg_dl", "egfr_ml_min", "ferritin_ng_ml", "vitamin_d_ng_ml", "b12_pg_ml", "folate_ng_ml",
    "tsh_miu_l", "ttg_iga_u_ml", "sodium_mmol_l", "potassium_mmol_l",
]


def _sex(sex: str | None) -> str | None:
    s = (sex or "").strip().lower()
    if s.startswith("f") or s == "woman":
        return "f"
    if s.startswith("m") or s == "man":
        return "m"
    return None


def metric_status(key: str, value: float | None, sex: str | None = None) -> str | None:
    """"low" | "high" | "normal" | None (no range for this metric, or no value)."""
    m = METRICS_BY_KEY.get(key)
    if m is None or value is None:
        return None
    sx = _sex(sex)
    lo = m.lo_f if sx == "f" and m.lo_f is not None else m.lo_m if sx == "m" and m.lo_m is not None else m.lo
    hi = m.hi_f if sx == "f" and m.hi_f is not None else m.hi_m if sx == "m" and m.hi_m is not None else m.hi
    if lo is None and hi is None:
        return None
    if lo is not None and value < lo:
        return "low"
    if hi is not None and (value >= hi if m.hi_inclusive else value > hi):
        return "high"
    return "normal"


def lpa_status(value: float | None, unit: str | None) -> str | None:
    if value is None or unit not in LPA_HI:
        return None
    return "high" if value >= LPA_HI[unit] else "normal"


def bp_status(systolic: float | None, diastolic: float | None) -> str | None:
    """Same <130/<80 convention the usual guideline tables print."""
    if systolic is None or diastolic is None:
        return None
    return "high" if systolic >= 130 or diastolic >= 80 else "normal"


def range_text(key: str, sex: str | None = None) -> str | None:
    """Human text for the typical range, e.g. "< 100" or "40 - 100"."""
    m = METRICS_BY_KEY.get(key)
    if m is None:
        return None
    sx = _sex(sex)
    lo = m.lo_f if sx == "f" and m.lo_f is not None else m.lo_m if sx == "m" and m.lo_m is not None else m.lo
    hi = m.hi_f if sx == "f" and m.hi_f is not None else m.hi_m if sx == "m" and m.hi_m is not None else m.hi
    if lo is None and hi is None:
        return None
    if lo is not None and hi is not None:
        return f"{lo:g} - {hi:g}"
    if hi is not None:
        return f"{'<' if m.hi_inclusive else '<='} {hi:g}"
    return f">= {lo:g}"
