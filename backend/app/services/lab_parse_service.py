"""Deterministic lab-report parsing: text in, verified results out.

Why this exists. Patient portals (Epic MyChart, Quest, Labcorp, Kaiser, a
hospital's own system...) print the same handful of lipid/metabolic results
with different labels, column orders, units and layouts. The first version
of bloodwork import handed the whole page to a 9B model and asked it to
find the numbers AND do the unit arithmetic. That has three failure modes
that matter for a household steering meals by these numbers:

1. A small model does arithmetic badly (mmol/L -> mg/dL).
2. It can pick up a reference-range bound, or a PRIOR result column, as the
   patient's value -- and nothing in the old path could notice.
3. Nothing checked a returned number against the document at all.

So the order of operations is now: read the page with ordinary code
wherever the layout allows it (this module), use the model only to copy
rows it can SEE that this module could not read (lab_extraction in
health_service), convert units in Python, and verify every model-sourced
value against the source text.

Everything here is pure -- no DB, no network -- so it is testable against
fixtures of real portal layouts (tests/fixtures/lab_reports).

Design rules, each of them the opposite of an easy shortcut:

- **A label must match exactly (after normalisation), never by prefix.**
  "Cholesterol" is total cholesterol; "Cholesterol/HDL Ratio", "Non-HDL
  Cholesterol", "VLDL Cholesterol" and "LDL/HDL Ratio" are different
  things that all contain it. Substring matching is how a ratio becomes an
  LDL.
- **A qualified value ("<30", ">1000") is NOT stored as a number.** A
  censored value is a bound, not a measurement; storing 30 would put a
  false point on a trend line. It is surfaced as a warning instead.
- **No unit means "assume the usual unit only if the number is plausible
  in it"**, and the row says it assumed. A bare LDL of 3.2 is implausible
  in mg/dL, so it is refused rather than guessed to be mmol/L.
- **Every row keeps its provenance**: the label as printed, the raw value
  text, the unit as printed, whether a conversion happened, and any
  warning. The preview shows it; nothing is silently normalised.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from datetime import date, datetime

# --- analyte table -----------------------------------------------------------
#
# key            -> the HealthMetricEntry field it feeds
# labels         -> normalised label forms accepted (see normalize_label)
# canonical      -> the unit the field is stored in
# units          -> accepted printed units (normalised) -> multiplier to canonical
# plausible      -> (low, high) in canonical units; outside = refused, not stored
#
# Conversion factors are the standard ones (cholesterol 38.67, triglycerides
# 88.57, glucose 18.016, ApoB g/L x100). HbA1c mmol/mol is not a factor but a
# line (NGSP = 0.09148 x IFCC + 2.152) and is handled separately.

CHOL_UNITS = {"mg/dl": 1.0, "mmol/l": 38.67}


@dataclass(frozen=True)
class Analyte:
    key: str
    labels: tuple[str, ...]
    canonical: str
    units: dict[str, float]
    plausible: tuple[float, float]
    display: str


ANALYTES: dict[str, Analyte] = {
    a.key: a
    for a in [
        Analyte(
            "ldl_mg_dl",
            (
                "ldl", "ldl c", "ldl cholesterol", "ldl chol", "ldl cholesterol calc", "ldl calculated",
                "ldl cholesterol calculated", "ldl direct", "ldl cholesterol direct", "direct ldl",
                "ldl cholesterol measured", "low density lipoprotein", "low density lipoprotein cholesterol",
                "ldl c nih calc", "ldl cholesterol nih calc", "ldl chol calc", "ldl cholesterol martin hopkins",
            ),
            "mg/dl", CHOL_UNITS, (10, 600), "LDL cholesterol",
        ),
        Analyte(
            "hdl_mg_dl",
            ("hdl", "hdl c", "hdl cholesterol", "hdl chol", "high density lipoprotein",
             "high density lipoprotein cholesterol", "cholesterol hdl"),
            "mg/dl", CHOL_UNITS, (5, 200), "HDL cholesterol",
        ),
        Analyte(
            "total_cholesterol_mg_dl",
            ("cholesterol", "cholesterol total", "total cholesterol", "chol total", "total chol", "serum cholesterol",
             "cholesterol serum"),
            "mg/dl", CHOL_UNITS, (50, 700), "Total cholesterol",
        ),
        Analyte(
            "triglycerides_mg_dl",
            ("triglycerides", "triglyceride", "trig", "trigs", "triglycerides fasting", "tg"),
            "mg/dl", {"mg/dl": 1.0, "mmol/l": 88.57}, (10, 5000), "Triglycerides",
        ),
        Analyte(
            "blood_glucose_mg_dl",
            ("glucose", "glucose fasting", "fasting glucose", "glucose serum", "glucose random", "blood glucose",
             "glucose plasma", "glucose level"),
            "mg/dl", {"mg/dl": 1.0, "mmol/l": 18.016}, (20, 900), "Glucose",
        ),
        Analyte(
            "apob_mg_dl",
            ("apob", "apo b", "apolipoprotein b", "apolipoprotein b 100", "apob 100", "apo b 100"),
            "mg/dl", {"mg/dl": 1.0, "g/l": 100.0, "mg/l": 0.1}, (5, 400), "Apolipoprotein B",
        ),
        Analyte(
            "hba1c_percent",
            ("hemoglobin a1c", "hba1c", "a1c", "hgb a1c", "glycohemoglobin", "glycated hemoglobin",
             "hemoglobin a1c hba1c", "hba1c hemoglobin a1c", "haemoglobin a1c", "glycosylated hemoglobin"),
            "%", {"%": 1.0}, (3, 20), "Hemoglobin A1c",
        ),
        Analyte(
            "non_hdl_mg_dl",
            ("non hdl cholesterol", "non hdl", "non hdl c", "cholesterol non hdl", "non hdl chol"),
            "mg/dl", CHOL_UNITS, (10, 600), "Non-HDL cholesterol",
        ),
        Analyte(
            "fasting_insulin_uiu_ml",
            ("insulin", "insulin fasting", "fasting insulin", "insulin serum"),
            "uiu/ml", {"uiu/ml": 1.0, "miu/l": 1.0, "pmol/l": 0.1394}, (0.5, 300), "Fasting insulin",
        ),
        Analyte(
            "uric_acid_mg_dl",
            ("uric acid", "urate", "uric acid serum"),
            "mg/dl", {"mg/dl": 1.0, "umol/l": 0.01681, "mmol/l": 16.81}, (1, 20), "Uric acid",
        ),
        Analyte("alt_u_l", ("alt", "sgpt", "alanine aminotransferase", "alt sgpt", "alanine transaminase"),
                "u/l", {"u/l": 1.0, "iu/l": 1.0}, (2, 2000), "ALT"),
        Analyte("ast_u_l", ("ast", "sgot", "aspartate aminotransferase", "ast sgot", "aspartate transaminase"),
                "u/l", {"u/l": 1.0, "iu/l": 1.0}, (2, 2000), "AST"),
        Analyte(
            "hscrp_mg_l",
            ("hs crp", "hscrp", "crp high sensitivity", "c reactive protein high sensitivity",
             "c reactive protein cardiac", "high sensitivity crp", "crp cardiac", "cardio crp", "hs c reactive protein"),
            "mg/l", {"mg/l": 1.0, "mg/dl": 10.0}, (0.05, 300), "hs-CRP",
        ),
        Analyte(
            "creatinine_mg_dl",
            ("creatinine", "creatinine serum", "creatinine blood"),
            "mg/dl", {"mg/dl": 1.0, "umol/l": 0.011312}, (0.2, 15), "Creatinine",
        ),
        Analyte(
            "egfr_ml_min",
            ("egfr", "estimated gfr", "gfr estimated", "glomerular filtration rate estimated", "egfr cr",
             "egfr non afr american", "egfr african american", "egfr non black", "egfr black"),
            "ml/min", {"ml/min": 1.0}, (3, 200), "eGFR",
        ),
        Analyte(
            "ferritin_ng_ml",
            ("ferritin", "ferritin serum"),
            "ng/ml", {"ng/ml": 1.0, "ug/l": 1.0, "ng/dl": 0.01}, (1, 5000), "Ferritin",
        ),
        Analyte(
            "vitamin_d_ng_ml",
            ("vitamin d", "vitamin d 25 oh", "vitamin d 25 hydroxy", "25 hydroxy vitamin d", "25 oh vitamin d",
             "vitamin d 25 oh total", "vitamin d total 25 oh", "25 hydroxyvitamin d", "vitamin d3 25 hydroxy",
             "vitamin d 25 hydroxy total"),
            "ng/ml", {"ng/ml": 1.0, "nmol/l": 0.4006}, (3, 200), "Vitamin D",
        ),
        Analyte(
            "b12_pg_ml",
            ("vitamin b12", "b12", "cobalamin", "vitamin b 12", "vitamin b12 cobalamin"),
            "pg/ml", {"pg/ml": 1.0, "pmol/l": 1.355, "ng/l": 1.0}, (50, 5000), "Vitamin B12",
        ),
        Analyte(
            "folate_ng_ml",
            ("folate", "folic acid", "folate serum", "folate rbc"),
            "ng/ml", {"ng/ml": 1.0, "nmol/l": 0.4414}, (0.5, 100), "Folate",
        ),
        Analyte(
            "tsh_miu_l",
            ("tsh", "thyroid stimulating hormone", "tsh 3rd generation", "thyrotropin", "tsh ultrasensitive"),
            "miu/l", {"miu/l": 1.0, "uiu/ml": 1.0}, (0.01, 150), "TSH",
        ),
        Analyte(
            "ttg_iga_u_ml",
            ("ttg iga", "tissue transglutaminase iga", "t transglutaminase iga", "tissue transglutaminase iga ab",
             "transglutaminase iga", "ttg iga antibody", "tissue transglutaminase antibody iga"),
            "u/ml", {"u/ml": 1.0, "u/l": 0.001, "iu/ml": 1.0}, (0, 1000), "tTG-IgA",
        ),
        Analyte(
            "sodium_mmol_l",
            ("sodium", "sodium serum"),
            "mmol/l", {"mmol/l": 1.0, "meq/l": 1.0}, (100, 180), "Sodium",
        ),
        Analyte(
            "potassium_mmol_l",
            ("potassium", "potassium serum"),
            "mmol/l", {"mmol/l": 1.0, "meq/l": 1.0}, (1.5, 9), "Potassium",
        ),
        Analyte(
            "weight_kg",
            ("weight", "body weight", "wt"),
            "kg", {"kg": 1.0, "lb": 0.45359237, "lbs": 0.45359237}, (20, 400), "Weight",
        ),
        Analyte(
            "waist_cm",
            ("waist", "waist circumference", "waist circ"),
            "cm", {"cm": 1.0, "in": 2.54, "inches": 2.54}, (30, 250), "Waist circumference",
        ),
    ]
}

# Lipoprotein(a) is deliberately not in ANALYTES: it has TWO units that are
# not interconvertible (see models/health.py), so it is parsed by its own
# rule and keeps the unit it was printed in.
LPA_LABELS = ("lp a", "lipoprotein a", "lipoprotein a lp a", "lp a lipoprotein a", "lpa")
LPA_UNIT_MAP = {"mg/dl": "mg_dl", "nmol/l": "nmol_l"}
LPA_PLAUSIBLE = {"mg_dl": (0.1, 500), "nmol_l": (1, 1500)}

BP_LABELS = ("blood pressure", "bp", "blood pressure systolic diastolic")

# Labels that LOOK like analytes and must never become one. Exact-match
# normalisation already keeps them out; this list exists to make the intent
# testable and to turn them into a visible "skipped" note instead of silence
# when the model path proposes one.
LOOK_ALIKES = (
    "cholesterol hdl ratio", "chol hdl ratio", "total cholesterol hdl ratio", "ldl hdl ratio",
    "vldl cholesterol", "vldl", "vldl cholesterol cal", "hdl large",
    "ldl particle number", "ldl size", "cholesterol ratio", "risk ratio",
)

_UNIT_ALIASES = {
    "mg/dl": "mg/dl", "mg/dl.": "mg/dl", "mgdl": "mg/dl", "mg per dl": "mg/dl", "mg/100ml": "mg/dl",
    "mmol/l": "mmol/l", "mmol/litre": "mmol/l", "mmol per l": "mmol/l", "mmol/liter": "mmol/l",
    "nmol/l": "nmol/l", "nmol per l": "nmol/l",
    "g/l": "g/l", "mg/l": "mg/l", "%": "%", "percent": "%", "mmol/mol": "mmol/mol",
    "kg": "kg", "lb": "lb", "lbs": "lbs", "pounds": "lb", "cm": "cm", "in": "in", "inches": "in",
    "mmhg": "mmhg",
    "u/l": "u/l", "iu/l": "iu/l", "ng/ml": "ng/ml", "pg/ml": "pg/ml", "ng/dl": "ng/dl", "ng/l": "ng/l",
    "ug/l": "ug/l", "µg/l": "ug/l", "uiu/ml": "uiu/ml", "µiu/ml": "uiu/ml", "miu/l": "miu/l", "mu/l": "miu/l",
    "umol/l": "umol/l", "µmol/l": "umol/l", "pmol/l": "pmol/l", "meq/l": "meq/l", "u/ml": "u/ml", "iu/ml": "iu/ml",
    "ml/min/1.73m2": "ml/min", "ml/min/1.73m²": "ml/min", "ml/min/1.73": "ml/min", "ml/min": "ml/min",
}
_UNIT_RE = re.compile(
    r"(?i)(?<![A-Za-z])(ml\s*/\s*min(?:\s*/\s*1\.73\s*m[2\u00b2])?|[u\u00b5\u03bc]?iu\s*/\s*ml|miu\s*/\s*l|mu\s*/\s*l|"
    r"[u\u00b5\u03bc]mol\s*/\s*l|pmol\s*/\s*l|meq\s*/\s*l|ng\s*/\s*(?:ml|dl|l)|pg\s*/\s*ml|"
    r"[u\u00b5\u03bc]g\s*/\s*l|(?:i?u)\s*/\s*(?:ml|l)|mg\s*/\s*d\s*l|mg\s*/\s*100\s*ml|mmol\s*/\s*(?:l|litre|liter)|nmol\s*/\s*l|g\s*/\s*l|mg\s*/\s*l|"
    r"mmol\s*/\s*mol|%|kg|lbs?|cm|inches|mmhg)(?![A-Za-z])"
)
_FLAG_RE = re.compile(r"(?i)^(h|l|hh|ll|a|\*|high|low|abnormal|critical|h\*|l\*|out of range|borderline|ab)$")
_NUM = r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{1,5}(?:[.,]\d{1,3})?)"
_QUAL_VALUE_RE = re.compile(rf"^\s*(?P<qual>[<>≤≥]=?|&lt;|&gt;)?\s*(?P<val>{_NUM})(?![\d.,/-])")
_RANGE_RE = re.compile(
    rf"(?i)(?:{_NUM}\s*[-\u2013\u2014]\s*{_NUM}|[<>≤≥]\s*(?:or\s*=\s*|=\s*)?{_NUM}|{_NUM}\s*to\s*{_NUM})"
)

# --- label normalisation ----------------------------------------------------

_DROP_PAREN_RE = re.compile(r"\([^)]*\)")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def normalize_label(label: str) -> str:
    """"LDL-C (NIH Calc)" -> "ldl c"; "Cholesterol, Total" -> "cholesterol total".

    Parenthetical qualifiers are dropped ONLY when what is left is still a
    recognised label -- "Lipoprotein (a)" would otherwise lose its "(a)".
    Both forms are tried by `match_label`."""
    text = (label or "").lower().replace("&", " and ")
    text = _NON_ALNUM_RE.sub(" ", text)
    return " ".join(text.split())


def _label_candidates(label: str) -> list[str]:
    full = normalize_label(label)
    stripped = normalize_label(_DROP_PAREN_RE.sub(" ", label or ""))
    # drop a trailing annotation word that labs append
    cands = [full, stripped]
    for c in list(cands):
        for suffix in (" result", " level", " serum", " plasma", " fasting", " calc", " calculated", " direct"):
            if c.endswith(suffix):
                cands.append(c[: -len(suffix)])
    return [c for c in dict.fromkeys(cands) if c]


def match_label(label: str) -> str | None:
    """Analyte key, "lpa", "bp", or None. Exact match only."""
    cands = _label_candidates(label)
    if any(c in LOOK_ALIKES for c in cands):
        return None
    for c in cands:
        if c in LPA_LABELS:
            return "lpa"
        if c in BP_LABELS:
            return "bp"
        for key, a in ANALYTES.items():
            if c in a.labels:
                return key
        # eGFR is printed with many suffixes ("eGFR Non-Afr. American", "eGFR (CKD-EPI 2021)").
        if c.startswith("egfr"):
            return "egfr_ml_min"
    return None


# --- values and units --------------------------------------------------------


def parse_number(text: str) -> float | None:
    """"1,020" is a thousand and twenty; "5,6" is a European five point six."""
    try:
        if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", text.strip()):
            return float(text.replace(",", ""))
        return float(text.replace(",", "."))
    except (TypeError, ValueError):
        return None


def normalize_unit(raw: str | None) -> str | None:
    if not raw:
        return None
    text = re.sub(r"\s+", "", raw.lower())
    text = text.replace("litre", "l").replace("liter", "l")
    return _UNIT_ALIASES.get(text) or _UNIT_ALIASES.get(raw.strip().lower())


@dataclass
class LabResult:
    key: str  # entry field name, or "lpa" / "bp"
    label: str  # as printed
    raw_value: str  # as printed, including any qualifier
    value: float | None  # canonical units; None when qualified/refused
    unit_printed: str | None
    converted: bool = False
    flag: str | None = None
    reference: str | None = None
    warnings: list[str] = field(default_factory=list)
    lpa_unit: str | None = None
    systolic: int | None = None
    diastolic: int | None = None
    source: str = "text"  # text | ai_text | ai_image
    verified: bool | None = True  # True: read from the text; False: AI row not found in text; None: image
    line: str = ""
    row_date: str | None = None  # a per-row date (CSV exports), ISO

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "label": self.label,
            "raw_value": self.raw_value,
            "value": self.value,
            "unit_printed": self.unit_printed,
            "converted": self.converted,
            "flag": self.flag,
            "reference": self.reference,
            "warnings": self.warnings,
            "source": self.source,
            "verified": self.verified,
        }


def resolve_value(
    key: str,
    label: str,
    raw_value: str,
    unit_raw: str | None,
    *,
    flag: str | None = None,
    reference: str | None = None,
    source: str = "text",
    verified: bool | None = True,
    line: str = "",
) -> LabResult | None:
    """Turn (label, printed value, printed unit) into a canonical result.
    Returns None only if `raw_value` has no readable number at all."""
    m = _QUAL_VALUE_RE.match(raw_value or "")
    if not m:
        return None
    qual = m.group("qual")
    number = parse_number(m.group("val"))
    if number is None:
        return None
    unit = normalize_unit(unit_raw)
    printed = f"{qual or ''}{m.group('val')}"
    res = LabResult(key, label, printed, None, unit_raw, flag=flag, reference=reference,
                    source=source, verified=verified, line=line)

    if qual:
        res.warnings.append(
            f"Reported as '{qual}{m.group('val')}' (a limit, not a measured value) -- not stored. "
            "Enter it by hand in the notes if you want it recorded."
        )
        return res

    if key == "lpa":
        lpa_unit = LPA_UNIT_MAP.get(unit or "")
        if unit == "mg/l":  # exact: 1 mg/L = 0.1 mg/dL
            number, lpa_unit, res.converted = number / 10.0, "mg_dl", True
        if lpa_unit is None:
            res.warnings.append(
                "Lp(a) has two units (mg/dL and nmol/L) that cannot be converted into each other, "
                "and none was printed -- not stored."
            )
            return res
        lo, hi = LPA_PLAUSIBLE[lpa_unit]
        if not lo <= number <= hi:
            res.warnings.append(f"{number:g} is outside the plausible range for Lp(a) in that unit -- not stored.")
            return res
        res.value, res.lpa_unit = round(number, 2), lpa_unit
        return res

    if key == "bp":
        return res  # handled by parse_bp

    analyte = ANALYTES[key]
    if key == "hba1c_percent" and unit == "mmol/mol":
        number, res.converted = round(0.09148 * number + 2.152, 1), True
        unit = "%"
    if unit is None:
        res.warnings.append(f"No unit printed; assumed {analyte.canonical}.")
        factor = 1.0
    elif unit in analyte.units:
        factor = analyte.units[unit]
    else:
        res.warnings.append(f"Unit '{unit_raw}' is not one this app converts for {analyte.display} -- not stored.")
        return res
    value = number * factor
    if factor != 1.0:
        res.converted = True
    lo, hi = analyte.plausible
    if not lo <= value <= hi:
        res.warnings.append(
            f"{value:g} {analyte.canonical} is outside the plausible range for {analyte.display} "
            f"({lo:g}-{hi:g}). The unit may be missing or misread -- not stored."
        )
        return res
    res.value = round(value, 1)
    if res.converted:
        res.warnings.append(f"Converted from {unit_raw or unit} ({printed}).")
    return res


# --- line parsing ------------------------------------------------------------

_LABEL_VALUE_RE = re.compile(
    rf"^\s*(?P<label>[A-Za-z][A-Za-z0-9 ,()/\-.&']*?)\s*[:\s]\s*(?=(?:[<>≤≥]=?|&lt;|&gt;)?\s*{_NUM}(?!\d|-[A-Za-z]))"
)
_BP_VALUE_RE = re.compile(r"(?P<sys>\d{2,3})\s*/\s*(?P<dia>\d{2,3})")


def _split_delimited(line: str) -> list[str] | None:
    """CSV/TSV/pipe rows -> fields; None for ordinary prose lines."""
    if "\t" in line:
        parts = [p.strip() for p in line.split("\t")]
    elif "|" in line:
        parts = [p.strip() for p in line.strip().strip("|").split("|")]
    elif line.count(",") >= 2 and '"' in line:
        try:
            parts = [p.strip() for p in next(csv.reader([line]))]
        except Exception:
            return None
    elif line.count(",") >= 2 and (
        _QUAL_VALUE_RE.match(line.split(",")[1] or "") or _BP_VALUE_RE.fullmatch((line.split(",")[1] or "").strip())
    ):
        parts = [p.strip() for p in line.split(",")]
    else:
        return None
    parts = [p for p in parts if p != ""]
    return parts if len(parts) >= 2 else None


def _tail_fields(tail: str) -> tuple[str | None, str | None, str | None, int]:
    """(unit, flag, reference, extra_number_count) from the text after the value."""
    unit_m = _UNIT_RE.search(tail)
    unit = unit_m.group(1) if unit_m else None
    ref_m = _RANGE_RE.search(tail)
    reference = ref_m.group(0).strip() if ref_m else None
    flag = None
    for tok in re.split(r"[\s,;]+", tail.strip()):
        if tok and _FLAG_RE.match(tok):
            flag = tok.upper()
            break
    scrub = tail
    if reference:
        scrub = scrub.replace(reference, " ")
    if unit_m:
        scrub = scrub.replace(unit_m.group(0), " ")
    # A prior result is printed as "<number> <date>" (Labcorp's "Previous Result and Date"
    # column). It is expected, so it is consumed here rather than warned about.
    scrub = re.sub(rf"{_NUM}\s*(?:[A-Za-z]{{1,4}}\s+)?\d{{1,2}}[/-]\d{{1,2}}[/-]\d{{2,4}}", " ", scrub)
    scrub = re.sub(r"\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}", " ", scrub)
    extra = len(re.findall(rf"(?<![\w.]){_NUM}(?![\w.])", scrub))
    return unit, flag, reference, extra


def _result_from(label: str, value_text: str, tail: str | None, line: str) -> LabResult | None:
    key = match_label(label)
    if key is None:
        return None
    if tail is None:  # value and the rest of the line arrive together
        vm = _QUAL_VALUE_RE.match(value_text) or _BP_VALUE_RE.match(value_text.strip())
        tail = value_text[vm.end():] if vm else value_text
    unit, flag, reference, extra = _tail_fields(tail)
    if key == "bp":
        bp = _BP_VALUE_RE.search(value_text + " " + tail)
        if not bp:
            return None
        sys_, dia = int(bp.group("sys")), int(bp.group("dia"))
        res = LabResult("bp", label, f"{sys_}/{dia}", None, "mmHg", flag=flag, line=line)
        if 60 <= sys_ <= 260 and 30 <= dia <= 160 and sys_ > dia:
            res.systolic, res.diastolic = sys_, dia
        else:
            res.warnings.append(f"{sys_}/{dia} is not a plausible blood pressure -- not stored.")
        return res
    res = resolve_value(key, label, value_text, unit, flag=flag, reference=reference, line=line)
    if res is None:
        return None
    if extra:
        res.warnings.append(
            "More than one number follows this result on the line (possibly a previous result or a second "
            "column). The FIRST number was used -- check it against the report."
        )
    return res


def parse_lab_lines(text: str) -> list[LabResult]:
    """Every recognised analyte row in `text`. Handles label-then-value on
    one line, delimiter-separated rows (CSV/TSV/pipe tables), and portals
    that put the value on the line BELOW the label."""
    # CRLF must collapse to ONE newline: turning each "\r" and "\n" into its own break
    # doubles every line (a blank line after each), which separates a label from the
    # value and unit beneath it. Found when a Windows-origin paste lost LDL and TG.
    lines = [ln.rstrip() for ln in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    out: list[LabResult] = []
    i = 0
    while i < len(lines):
        raw = lines[i]
        line = raw.strip()
        i += 1
        if not line:
            continue

        # Some EMR print-outs lead each row with a one-letter result status
        # ("F CHOLESTEROL, TOTAL 245 H ..." -- F = final). Drop it, but only
        # when what remains really is an analyte row.
        sm = re.match(r"^[A-Z]\s+(?=[A-Za-z])", line)
        if sm:
            rest_line = line[sm.end():]
            lm0 = _LABEL_VALUE_RE.match(rest_line)
            if (lm0 and match_label(lm0.group("label").strip(" :-"))) or match_label(rest_line.strip(" :")):
                line = rest_line

        fields = _split_delimited(line)
        if fields and len(fields) >= 3 and not match_label(fields[0]) and match_label(f"{fields[0]}, {fields[1]}"):
            fields = [f"{fields[0]}, {fields[1]}", *fields[2:]]  # unquoted "Cholesterol, Total"
        if fields:
            label, value_text = fields[0], fields[1]
            if match_label(label) and (_QUAL_VALUE_RE.match(value_text) or _BP_VALUE_RE.search(value_text)):
                res = _result_from(label, value_text, " ".join(fields[2:]), line)
                if res:
                    row_dates = dates_in(" ".join(fields[2:]))
                    res.row_date = row_dates[0].isoformat() if row_dates else None
                    out.append(res)
                    continue

        m = _LABEL_VALUE_RE.match(line)
        if m:
            label = m.group("label").strip(" :-")
            if match_label(label):
                rest = line[m.end():]
                res = _result_from(label, rest, None, line)
                if res:
                    out.append(res)
                    continue
        # label alone on a line, value on one of the next two lines
        label_only = line.strip(" :")
        if match_label(label_only) and not re.search(r"\d", label_only.replace("A1c", "").replace("a1c", "").replace("(a)", "")):
            # Up to two lines below the label, ignoring blank lines between them.
            candidates = [k for k in range(i, min(i + 4, len(lines))) if lines[k].strip()][:2]
            for look in candidates:
                nxt = lines[look].strip()
                if _QUAL_VALUE_RE.match(nxt) or (match_label(label_only) == "bp" and _BP_VALUE_RE.search(nxt)):
                    # The unit/range often sit on the lines below the value.
                    extra, end = [], look + 1
                    while end < len(lines) and len(extra) < 3:
                        cand = lines[end].strip()
                        if not cand:
                            end += 1  # a blank line between value, range and unit is just spacing
                            if end - look > 6:
                                break
                            continue
                        if match_label(cand.strip(" :")):
                            break
                        if re.search(r"[A-Za-z]", cand) and not (_UNIT_RE.fullmatch(cand) or _FLAG_RE.match(cand)):
                            break
                        extra.append(cand)
                        end += 1
                    res = _result_from(label_only, nxt, None, f"{line} / {nxt}")
                    if res and extra and res.unit_printed is None:
                        tail_unit, _f, tail_ref, _e = _tail_fields(" ".join(extra))
                        if tail_unit:
                            res = resolve_value(res.key, label_only, nxt.split()[0], tail_unit, flag=res.flag,
                                                reference=tail_ref, line=res.line) or res
                    if res:
                        out.append(res)
                        i = end
                    break
                if nxt:
                    break
    return out


# --- dates -------------------------------------------------------------------

_MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec"
_DATE_PATTERNS = [
    (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"), "ymd"),
    (re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b"), "mdy"),
    (re.compile(r"\b(\d{1,2})-(\d{1,2})-(\d{4})\b"), "mdy"),
    (re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{2})\b"), "mdy2"),
    (re.compile(rf"(?i)\b({_MONTHS})[a-z]*\.?\s+(\d{{1,2}}),?\s+(\d{{4}})\b"), "mon_d_y"),
    (re.compile(rf"(?i)\b(\d{{1,2}})[\s-]({_MONTHS})[a-z]*\.?[\s,-]+(\d{{4}})\b"), "d_mon_y"),
]
_MONTH_NUM = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
# "Specimen Received" is when the LAB got the tube, not when it was drawn, so
# "specimen" alone only counts when the same words do not say "received".
_COLLECTED_RE = re.compile(
    r"(?i)(collect|drawn|draw date|date of service|service date|sample date|obtained|date taken|specimen(?!\s+rec))"
)
_REPORTED_RE = re.compile(r"(?i)(report|result|final|received|printed|released|signed|approved)")
# Dates that are never the draw date, whatever else is on the line.
_NEVER_RE = re.compile(r"(?i)(dob|birth|born|\border\b)")


def _to_date(kind: str, g: tuple[str, ...]) -> date | None:
    try:
        if kind == "ymd":
            return date(int(g[0]), int(g[1]), int(g[2]))
        if kind == "mdy":
            a, b, y = int(g[0]), int(g[1]), int(g[2])
            return date(y, a, b) if a <= 12 else date(y, b, a)
        if kind == "mdy2":
            a, b, y = int(g[0]), int(g[1]), 2000 + int(g[2])
            return date(y, a, b) if a <= 12 else date(y, b, a)
        if kind == "mon_d_y":
            return date(int(g[2]), _MONTH_NUM[g[0][:3].lower()], int(g[1]))
        if kind == "d_mon_y":
            return date(int(g[2]), _MONTH_NUM[g[1][:3].lower()], int(g[0]))
    except (ValueError, KeyError):
        return None
    return None


def dates_in(text: str) -> list[date]:
    found = []
    for rx, kind in _DATE_PATTERNS:
        for m in rx.finditer(text or ""):
            d = _to_date(kind, m.groups())
            if d and 1990 <= d.year <= date.today().year + 1:
                found.append(d)
    return found


def _dated_segments(line: str) -> list[tuple[date, str]]:
    """[(date, the words just before it on the line)] -- so "Date Collected:
    04/02/2026  Date Reported: 04/03/2026" classifies each date by its OWN
    label rather than by the line as a whole."""
    hits = []
    for rx, kind in _DATE_PATTERNS:
        for m in rx.finditer(line):
            d = _to_date(kind, m.groups())
            if d and 1990 <= d.year <= date.today().year + 1:
                hits.append((m.start(), m.end(), d))
    hits.sort()
    out, prev_end = [], 0
    for start, end, d in hits:
        out.append((d, line[prev_end:start]))
        prev_end = end
    return out


def find_report_date(text: str) -> tuple[date | None, list[str]]:
    """The draw date, preferring dates labelled "collected"/"specimen"/etc.
    over "reported"/"printed". Returns (date, warnings). Several DIFFERENT
    collection dates are a warning, not a guess."""
    collected: list[date] = []
    reported: list[date] = []
    other: list[date] = []
    lines = (text or "").split("\n")
    for idx, ln in enumerate(lines):
        segs = _dated_segments(ln)
        if not segs and _COLLECTED_RE.search(ln) and idx + 1 < len(lines):
            segs = [(d, ln) for d, _ in _dated_segments(lines[idx + 1])]
        for d, before in segs:
            if _NEVER_RE.search(before):
                continue
            if _COLLECTED_RE.search(before) and not re.search(r"(?i)received", before):
                collected.append(d)
            elif _REPORTED_RE.search(before):
                reported.append(d)
            elif not _tail_looks_like_result(ln):
                other.append(d)
    warns: list[str] = []
    distinct = sorted(set(collected))
    if distinct:
        if len(distinct) > 1:
            warns.append(
                "This report names more than one collection date "
                f"({', '.join(d.isoformat() for d in distinct)}); the earliest was used. "
                "If it holds several draws, import them one at a time."
            )
        return distinct[0], warns
    if reported:
        warns.append("No collection date found; the report/result date was used instead.")
        return sorted(set(reported))[0], warns
    if other:
        warns.append("No collection date found; a date in the document was used -- check it.")
        return other[0], warns
    return None, ["No date found in the report -- choose one."]


def _tail_looks_like_result(line: str) -> bool:
    """A date inside a result row (a prior-result column) is not the report's date."""
    return bool(parse_lab_lines(line))


def parse_date_string(value) -> str | None:
    """ISO date from a model- or user-supplied date string, or None."""
    if not value or not isinstance(value, str):
        return None
    ds = dates_in(value)
    if ds:
        return ds[0].isoformat()
    for fmt in ("%Y-%m-%d",):
        try:
            return datetime.strptime(value.strip(), fmt).date().isoformat()
        except ValueError:
            pass
    return None


# --- notes a report states about itself --------------------------------------

_LDL_NOT_CALC_RE = re.compile(r"(?is)\bLDL[^.]{0,60}\bnot\s+(?:calculated|reported|performed)")
_NOT_FASTED_RE = re.compile(r"(?i)(fasting\s*:\s*no\b|not\s+fasted|non[- ]?fasting)")


def report_notes(text: str) -> list[str]:
    """Statements a report makes that change how its numbers should be read.
    Shown as preview warnings; never turned into numbers."""
    notes = []
    if _LDL_NOT_CALC_RE.search(text or ""):
        notes.append(
            "The report says LDL was not calculated (usually because triglycerides were too high for the "
            "formula), so there is no LDL value to import. A direct LDL test would be needed."
        )
    if _NOT_FASTED_RE.search(text or ""):
        notes.append(
            "The report says the sample was NOT fasting. Triglycerides (and any calculated LDL) can read "
            "higher than a fasting result; keep that in mind when comparing with earlier draws."
        )
    return notes


_FASTING_YES_RE = re.compile(r"(?i)\bfasting\s*:\s*(?:yes|y)\b|\bfasting specimen\b|\b(?<!non-)(?<!non )fasted\b")


def report_fasting(text: str) -> int | None:
    """1 fasting, 0 not fasting, None unknown. "Not fasting" wins over any
    generic mention of fasting (reports repeat boilerplate about it)."""
    if _NOT_FASTED_RE.search(text or ""):
        return 0
    if _FASTING_YES_RE.search(text or ""):
        return 1
    return None


# --- who the report is for ---------------------------------------------------

_DOB_RE = re.compile(r"(?i)(?:\bDOB\b|date of birth|birth\s*date|\bborn\b)\s*[:#]?\s*")
_NAME_LABEL_RE = re.compile(r"(?i)^\s*(?:patient(?:\s+name)?|name)\s*[:#]\s*(?P<name>[^\n]{3,80})$")


def find_patient(text: str) -> tuple[str | None, date | None]:
    """(name, date of birth) as printed on the report, or None for either.

    Read ONLY to warn when a report belongs to a different household member
    than the one chosen; nothing here is stored. Looks at the first lines
    that carry a "DOB:" (the usual page header, "BENTLEY, Jason DOB: 01/02/1970")
    or a "Patient:" / "Name:" label."""
    name = dob = None
    lines = (text or "").split("\n")
    for ln in lines[:80]:
        m = _DOB_RE.search(ln)
        if m:
            if dob is None:
                ds = dates_in(ln[m.end():m.end() + 24])
                if not ds:  # DOB in "dd-Mon-yyyy" etc. is covered by dates_in; a bare date older than 1990 is not
                    ds = _all_dates_any_year(ln[m.end():m.end() + 24])
                dob = ds[0] if ds else None
            if name is None:
                before = ln[: m.start()].strip(" ,;:-")
                if 3 <= len(before) <= 80 and re.search(r"[A-Za-z]{2}", before):
                    name = before
        nm = _NAME_LABEL_RE.match(ln)
        if nm and name is None:
            name = re.split(r"\s{2,}|\bDOB\b|\bMRN\b", nm.group("name"))[0].strip(" ,;:-")
        if name and dob:
            break
    return name, dob


def _all_dates_any_year(text: str) -> list[date]:
    """dates_in() ignores years before 1990 (a sanity bound for report dates);
    a date of birth is legitimately older."""
    out = []
    for rx, kind in _DATE_PATTERNS:
        for m in rx.finditer(text or ""):
            d = _to_date(kind, m.groups())
            if d:
                out.append(d)
    return out


def _name_tokens(name: str) -> list[str]:
    return [t for t in re.split(r"[^a-z]+", (name or "").lower()) if len(t) > 1]


def name_matches(member_name: str, found_name: str) -> bool:
    """Every word of the member's name appears among the words on the report
    (so "Jason" matches "BENTLEY, Jason M", and "Jason Bentley" matches too).
    A single-word member name matches if that word is in the report name."""
    mine, theirs = _name_tokens(member_name), set(_name_tokens(found_name))
    return bool(mine) and all(t in theirs for t in mine)


# --- assembling an entry -----------------------------------------------------

ENTRY_FIELDS = [
    "weight_kg", "ldl_mg_dl", "hdl_mg_dl", "total_cholesterol_mg_dl", "triglycerides_mg_dl",
    "blood_glucose_mg_dl", "apob_mg_dl", "lpa_value", "hba1c_percent", "waist_cm",
    "non_hdl_mg_dl", "fasting_insulin_uiu_ml", "uric_acid_mg_dl", "alt_u_l", "ast_u_l", "hscrp_mg_l",
    "creatinine_mg_dl", "egfr_ml_min", "ferritin_ng_ml", "vitamin_d_ng_ml", "b12_pg_ml", "folate_ng_ml",
    "tsh_miu_l", "ttg_iga_u_ml", "sodium_mmol_l", "potassium_mmol_l",
]


def build_entry(results: list[LabResult], entry_date: str | None, extra_warnings: list[str] | None = None) -> dict:
    """One preview entry from a report's results. Where the same analyte
    appears twice (e.g. "LDL Calc" and "LDL Direct"), a DIRECT measurement
    wins and the disagreement is shown, rather than the later line silently
    overwriting the earlier."""
    entry: dict = dict.fromkeys(ENTRY_FIELDS)
    entry.update(
        entry_date=entry_date, lpa_unit=None, blood_pressure_systolic=None, blood_pressure_diastolic=None,
        fasting=None,
        warnings=list(extra_warnings or []), provenance={},
    )
    chosen: dict[str, LabResult] = {}
    for r in results:
        target = {"lpa": "lpa_value", "bp": "blood_pressure"}.get(r.key, r.key)
        entry["warnings"].extend(f"{r.label}: {w}" for w in r.warnings)
        have_value = r.value is not None or (r.key == "bp" and r.systolic is not None)
        if not have_value:
            continue
        prev = chosen.get(target)
        if prev is None:
            chosen[target] = r
            continue
        is_direct = "direct" in normalize_label(r.label)
        prev_direct = "direct" in normalize_label(prev.label)
        if r.value != prev.value or r.systolic != prev.systolic:
            entry["warnings"].append(
                f"{prev.label} and {r.label} both appear with different values "
                f"({prev.raw_value} vs {r.raw_value}); "
                f"{'the direct measurement' if is_direct and not prev_direct else 'the first'} was used."
            )
        if is_direct and not prev_direct:
            chosen[target] = r
    for target, r in chosen.items():
        if target == "blood_pressure":
            entry["blood_pressure_systolic"], entry["blood_pressure_diastolic"] = r.systolic, r.diastolic
        elif target == "lpa_value":
            entry["lpa_value"], entry["lpa_unit"] = r.value, r.lpa_unit
        else:
            entry[target] = r.value
        entry["provenance"][target] = {
            "label": r.label, "raw_value": r.raw_value, "unit": r.unit_printed, "converted": r.converted,
            "flag": r.flag, "reference": r.reference, "source": r.source, "verified": r.verified,
        }
    entry["warnings"] = list(dict.fromkeys(entry["warnings"]))
    return entry


def entry_has_values(entry: dict) -> bool:
    return any(entry.get(f) is not None for f in ENTRY_FIELDS) or (
        entry.get("blood_pressure_systolic") is not None and entry.get("blood_pressure_diastolic") is not None
    )


def line_contains(text: str, label: str, raw_value: str) -> bool:
    """Source check for a model-sourced row: some line of `text` carries
    both the label's first word and the printed value. Case-insensitive,
    whitespace-insensitive. This cannot prove the row is RIGHT -- only that
    it is not invented."""
    first = (normalize_label(label).split() or [""])[0]
    digits = re.sub(r"[<>≤≥=\s]", "", raw_value or "")
    if not first or not digits:
        return False
    for ln in (text or "").split("\n"):
        low = ln.lower()
        if first in low and digits in low.replace(" ", ""):
            return True
    return False
