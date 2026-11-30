"""Trend tracking for weight, cholesterol, and other diet-influenced
bloodwork metrics, tied to a household member."""

from __future__ import annotations

from datetime import date

from sqlalchemy import Date, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.base import TimestampMixin
from app.models.encrypted_types import EncryptedFloat, EncryptedInt, EncryptedText


class HealthMetricEntry(Base, TimestampMixin):
    """One dated set of readings for one household member.

    Every result column below is ENCRYPTED at rest (see
    app/models/encrypted_types.py for what that does and does not protect).
    The column list is mirrored by app/services/health_metrics.py, which
    also holds each metric's label, unit and typical range -- add a metric
    in both places and in the Create/Update/Read/Preview schemas."""

    __tablename__ = "health_metric_entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    household_member_id: Mapped[int | None] = mapped_column(ForeignKey("household_members.id"), nullable=True)
    entry_date: Mapped[date] = mapped_column(Date, index=True)

    weight_kg: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)
    bmi: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)  # computed at write time
    # Backlog B8.2: the "activity" half of "weight and
    # activity" wearable import. Deliberately just a daily step total,
    # not a fuller activity model (active minutes, workout sessions,
    # heart rate) -- this table's grain is one row per (member,
    # entry_date), built for occasional point readings (see B8.3's own
    # already-written note on this), and a single daily integer fits
    # that shape without pretending to be a real time-series store.
    # Denser wearable signals (a CGM feed, minute-by-minute heart rate)
    # remain B8.3's explicitly deferred, larger schema question.
    steps: Mapped[int | None] = mapped_column(EncryptedInt, nullable=True)
    ldl_mg_dl: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)
    hdl_mg_dl: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)
    total_cholesterol_mg_dl: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)
    triglycerides_mg_dl: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)
    blood_pressure_systolic: Mapped[int | None] = mapped_column(EncryptedInt, nullable=True)
    blood_pressure_diastolic: Mapped[int | None] = mapped_column(EncryptedInt, nullable=True)
    blood_glucose_mg_dl: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)

    # Backlog B18.1 (2026-08-18). The 2026 ACC/AHA multi-society
    # dyslipidemia guideline names apolipoprotein B and lipoprotein(a) as
    # measurements that change risk assessment, and HbA1c and waist
    # circumference are the two other things a household working on LDL is
    # routinely handed by a doctor. None of them had anywhere to go, in an
    # app whose stated purpose is LDL reduction -- so they were transcribed
    # nowhere and trended never.
    apob_mg_dl: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)

    # Lp(a) is reported in BOTH mg/dL and nmol/L, and the two are NOT
    # reliably interconvertible: the conversion depends on apo(a) isoform
    # size, which varies between people, so any fixed factor is an
    # approximation that different labs and guidelines disagree about.
    # Storing a bare number would silently mix two scales in one trend
    # line. The unit rides WITH the value, and the UI shows it -- same
    # discipline as nutrition provenance: carry what you know, do not
    # convert what you cannot.
    lpa_value: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)
    lpa_unit: Mapped[str | None] = mapped_column(String(10), nullable=True)  # mg_dl | nmol_l (a unit label, not a result: plaintext)

    hba1c_percent: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)

    # Waist circumference, cm. The 2025 Lancet Commission on clinical
    # obesity moved diagnosis off BMI alone toward BMI plus an
    # anthropometric measure; waist-to-height is computed from this and the
    # member's height (see health_service.waist_to_height_ratio).
    waist_cm: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)

    source: Mapped[str] = mapped_column(String(20), default="manual")  # manual|import
    notes: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)

    # Backlog (2026-11-30): results the household asked to have imported even
    # when nothing is wrong, so the planner can react the moment one drifts out
    # of its typical range. Units are fixed in the column name; the parser
    # converts into them (lab_parse_service).
    non_hdl_mg_dl: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)
    fasting_insulin_uiu_ml: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)
    uric_acid_mg_dl: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)
    alt_u_l: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)
    ast_u_l: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)
    hscrp_mg_l: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)
    creatinine_mg_dl: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)
    egfr_ml_min: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)
    ferritin_ng_ml: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)
    vitamin_d_ng_ml: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)
    b12_pg_ml: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)
    folate_ng_ml: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)
    tsh_miu_l: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)
    # tTG-IgA has no universal range or unit scale (kits differ), so it is
    # stored as printed and never flagged by the app -- compare with the
    # lab's own reference printed on the report.
    ttg_iga_u_ml: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)
    sodium_mmol_l: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)
    potassium_mmol_l: Mapped[float | None] = mapped_column(EncryptedFloat, nullable=True)
    # 1 = fasting sample, 0 = not fasting, NULL = unknown. Triglycerides and
    # calculated LDL read differently non-fasting.
    fasting: Mapped[int | None] = mapped_column(EncryptedInt, nullable=True)
