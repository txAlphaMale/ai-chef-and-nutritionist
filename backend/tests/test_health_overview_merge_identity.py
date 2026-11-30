"""Encrypted storage, duplicate-safe import confirm, patient identity, the
results overview, and the planner's out-of-range line."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.models import HealthMetricEntry, HouseholdMember
from app.routers import health as health_router
from app.schemas.health import HealthMetricEntryCreate
from app.services import health_metrics, health_service
from app.services import lab_import_service as imp


def _member(db, name="Jason Bentley", dob=date(1970, 1, 2), sex="male"):
    m = HouseholdMember(name=name, birth_date=dob, sex=sex, height_cm=180)
    db.add(m)
    db.commit()
    return m


# --- encryption ---------------------------------------------------------------


def test_health_values_are_ciphertext_in_the_database_and_plain_through_the_orm(db_session):
    m = _member(db_session)
    db_session.add(HealthMetricEntry(household_member_id=m.id, entry_date=date(2026, 5, 1), ldl_mg_dl=131.0,
                                     uric_acid_mg_dl=7.4, blood_pressure_systolic=128, notes="private"))
    db_session.commit()
    raw = db_session.execute(text("SELECT ldl_mg_dl, uric_acid_mg_dl, blood_pressure_systolic, notes, entry_date "
                                  "FROM health_metric_entries")).fetchone()
    for v in raw[:4]:
        assert v not in ("131.0", "7.4", "128", "private") and len(v) > 40
    assert str(raw[4]) == "2026-05-01"
    db_session.expire_all()
    e = db_session.query(HealthMetricEntry).one()
    assert (e.ldl_mg_dl, e.uric_acid_mg_dl, e.blood_pressure_systolic, e.notes) == (131.0, 7.4, 128, "private")


def test_null_values_stay_null_and_filterable(db_session):
    m = _member(db_session)
    db_session.add(HealthMetricEntry(household_member_id=m.id, entry_date=date(2026, 5, 1), weight_kg=80.0))
    db_session.commit()
    assert db_session.query(HealthMetricEntry).filter(HealthMetricEntry.weight_kg.isnot(None)).count() == 1
    assert db_session.query(HealthMetricEntry).filter(HealthMetricEntry.ldl_mg_dl.is_(None)).count() == 1


# --- import-row: duplicate / merge / conflict --------------------------------


def _import(db, member, **vals):
    payload = HealthMetricEntryCreate(household_member_id=member.id, entry_date=date(2026, 5, 1), source="import", **vals)
    return health_router.import_row(payload, db)


def test_same_report_twice_is_a_duplicate_not_a_second_row(db_session):
    m = _member(db_session)
    assert _import(db_session, m, ldl_mg_dl=131.0, hdl_mg_dl=36.0).status == "created"
    again = _import(db_session, m, ldl_mg_dl=131.0, hdl_mg_dl=36.0)
    assert again.status == "duplicate"
    assert db_session.query(HealthMetricEntry).count() == 1


def test_second_report_from_same_draw_fills_blanks(db_session):
    m = _member(db_session)
    _import(db_session, m, ldl_mg_dl=131.0)
    r = _import(db_session, m, ldl_mg_dl=131.0, hba1c_percent=5.9)
    assert r.status == "merged" and r.added_fields == ["hba1c_percent"]
    assert db_session.query(HealthMetricEntry).count() == 1
    assert db_session.query(HealthMetricEntry).one().hba1c_percent == 5.9


def test_conflicting_value_is_rejected_and_nothing_is_written(db_session):
    m = _member(db_session)
    _import(db_session, m, ldl_mg_dl=131.0)
    with pytest.raises(HTTPException) as exc:
        _import(db_session, m, ldl_mg_dl=150.0, hba1c_percent=5.9)
    assert exc.value.status_code == 409
    assert exc.value.detail["conflicts"][0]["field"] == "ldl_mg_dl"
    e = db_session.query(HealthMetricEntry).one()
    assert e.ldl_mg_dl == 131.0 and e.hba1c_percent is None, "the non-conflicting value was not half-applied"


def test_different_members_never_merge(db_session):
    a, b = _member(db_session), _member(db_session, name="Wife", dob=date(1972, 3, 4), sex="female")
    _import(db_session, a, ldl_mg_dl=131.0)
    assert _import(db_session, b, ldl_mg_dl=99.0).status == "created"
    assert db_session.query(HealthMetricEntry).count() == 2


def test_lpa_value_without_unit_is_never_stored(db_session):
    m = _member(db_session)
    r = _import(db_session, m, ldl_mg_dl=120.0, lpa_value=75.0)
    assert r.entry.lpa_value is None


def test_import_row_requires_a_member(db_session):
    payload = HealthMetricEntryCreate(entry_date=date(2026, 5, 1), ldl_mg_dl=100.0)
    with pytest.raises(HTTPException) as exc:
        health_router.import_row(payload, db_session)
    assert exc.value.status_code == 400


# --- patient identity ----------------------------------------------------------


def test_report_for_the_chosen_member_matches(db_session):
    m = _member(db_session)
    out = imp.match_patient(db_session, "BENTLEY, Jason M", date(1970, 1, 2))
    assert out["status"] == "match" and out["member_id"] == m.id


def test_report_for_someone_else_is_a_mismatch(db_session):
    _member(db_session)
    out = imp.match_patient(db_session, "DOE, Jane", date(1985, 5, 5))
    assert out["status"] == "mismatch" and out["member_id"] is None


def test_right_name_wrong_birth_date_is_a_mismatch_not_a_match(db_session):
    _member(db_session)
    out = imp.match_patient(db_session, "BENTLEY, Jason", date(1999, 9, 9))
    assert out["status"] == "mismatch"


def test_only_a_name_that_fits_is_possible(db_session):
    m = _member(db_session)
    out = imp.match_patient(db_session, "Jason Bentley", None)
    assert out["status"] == "possible" and out["member_id"] == m.id


def test_name_for_one_member_and_dob_of_another_is_a_conflict(db_session):
    _member(db_session)
    _member(db_session, name="Wife Bentley", dob=date(1972, 3, 4), sex="female")
    out = imp.match_patient(db_session, "BENTLEY, Jason", date(1972, 3, 4))
    assert out["status"] == "conflict"


def test_two_members_with_the_same_name_and_dob_are_ambiguous_not_guessed(db_session):
    _member(db_session)
    _member(db_session)
    assert imp.match_patient(db_session, "Jason Bentley", date(1970, 1, 2))["status"] == "ambiguous"


def test_no_identity_on_the_report_is_unknown(db_session):
    assert imp.match_patient(db_session, None, None)["status"] == "unknown"


def test_import_text_carries_the_patient_and_fasting(db_session):
    _member(db_session, name="Jane Doe", dob=date(1970, 1, 2), sex="female")
    import pathlib

    fixture = pathlib.Path(__file__).parent / "fixtures" / "lab_reports" / "quest_emr_custom.txt"
    out = imp.import_text(db_session, fixture.read_text())
    assert out["patient"]["status"] == "match"
    assert out["entries"][0]["fasting"] == 0


# --- overview ------------------------------------------------------------------


def test_overview_has_a_row_per_metric_a_column_per_member_and_na_for_gaps(db_session):
    a, b = _member(db_session), _member(db_session, name="Wife", dob=date(1972, 3, 4), sex="female")
    db_session.add_all([
        HealthMetricEntry(household_member_id=a.id, entry_date=date(2026, 5, 1), ldl_mg_dl=131.0, uric_acid_mg_dl=7.4,
                          blood_pressure_systolic=128, blood_pressure_diastolic=84),
        HealthMetricEntry(household_member_id=a.id, entry_date=date(2026, 6, 1), hba1c_percent=5.4),
    ])
    db_session.commit()
    ov = health_service.build_overview(db_session)
    rows = {r["key"]: r for r in ov["rows"]}
    assert [m["name"] for m in ov["members"]] == ["Jason Bentley", "Wife"]
    ldl = rows["ldl_mg_dl"]["cells"][str(a.id)]
    assert ldl["value"] == 131.0 and ldl["date"] == date(2026, 5, 1) and ldl["status"] == "high"
    assert rows["ldl_mg_dl"]["cells"][str(b.id)] == {}, "no result for the wife -> empty cell (N/A)"
    assert rows["hba1c_percent"]["cells"][str(a.id)]["date"] == date(2026, 6, 1), "each metric keeps its OWN date"
    assert rows["blood_pressure"]["cells"][str(a.id)]["display"] == "128/84"
    assert rows["blood_pressure"]["cells"][str(a.id)]["status"] == "high"
    assert rows["ttg_iga_u_ml"]["cells"][str(a.id)] == {}


# --- ranges and the planner line ----------------------------------------------


def test_metric_status_uses_sex_specific_ranges_and_inclusive_limits():
    assert health_metrics.metric_status("hdl_mg_dl", 45, "male") == "normal"
    assert health_metrics.metric_status("hdl_mg_dl", 45, "female") == "low"
    assert health_metrics.metric_status("hdl_mg_dl", 45, None) == "normal", "unknown sex uses the wider bound"
    assert health_metrics.metric_status("ldl_mg_dl", 100) == "high", "'<100' means 100 is out"
    assert health_metrics.metric_status("ldl_mg_dl", 99) == "normal"
    assert health_metrics.metric_status("ttg_iga_u_ml", 500) is None, "lab-specific: never flagged"
    assert health_metrics.metric_status("uric_acid_mg_dl", 6.5, "female") == "high"
    assert health_metrics.metric_status("uric_acid_mg_dl", 6.5, "male") == "normal"


def test_planner_line_mentions_only_out_of_range_metrics_with_hints(db_session):
    m = _member(db_session)
    db_session.add(HealthMetricEntry(household_member_id=m.id, entry_date=date(2026, 5, 1), ldl_mg_dl=131.0,
                                     uric_acid_mg_dl=7.4, ferritin_ng_ml=120.0, tsh_miu_l=2.0))
    db_session.commit()
    line = health_service.build_health_context_summary(db_session)
    assert "outside typical lab range" in line
    assert "Uric acid 7.4 mg/dL (high)" in line and "LDL cholesterol 131 mg/dL (high)" in line
    assert "Ferritin" not in line.split("outside typical lab range")[1], "in-range values are not repeated"
    assert "purine" in line


def test_nothing_flagged_means_no_out_of_range_text(db_session):
    m = _member(db_session)
    db_session.add(HealthMetricEntry(household_member_id=m.id, entry_date=date(2026, 5, 1), hdl_mg_dl=55.0))
    db_session.commit()
    assert "outside typical" not in health_service.build_health_context_summary(db_session)


def test_manual_entry_accepts_the_extra_metrics_and_fasting_flag(db_session):
    """The Log & trends form sends the extra labs through the ordinary create endpoint."""
    m = _member(db_session)
    payload = HealthMetricEntryCreate(
        household_member_id=m.id, entry_date=date(2026, 6, 2), uric_acid_mg_dl=7.4, ferritin_ng_ml=88.0, fasting=1
    )
    created = health_router.create_metric(payload, db_session)
    assert (created.uric_acid_mg_dl, created.ferritin_ng_ml, created.fasting) == (7.4, 88.0, 1)
    row = {r["key"]: r for r in health_service.build_overview(db_session)["rows"]}["uric_acid_mg_dl"]
    assert row["cells"][str(m.id)]["status"] == "high"
