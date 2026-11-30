"""Lab-report parsing against fixtures shaped like real patient portals.

Each fixture in tests/fixtures/lab_reports is a layout seen in the wild
(Quest, Labcorp with a "previous result" column, MyChart's label-over-value
stacking, a CSV export). The assertions are about the things that go wrong
for a household steering meals by these numbers: a ratio read as LDL, a
reference bound or prior result read as the value, a unit lost, an
mmol/L figure stored as mg/dL.
"""

from __future__ import annotations

import pathlib

import pytest

from app.services import lab_parse_service as lab

FIX = pathlib.Path(__file__).parent / "fixtures" / "lab_reports"


def _entry(name: str) -> tuple[dict, list]:
    text = (FIX / name).read_text()
    results = lab.parse_lab_lines(text)
    d, warns = lab.find_report_date(text)
    return lab.build_entry(results, d.isoformat() if d else None, warns), results


def test_quest_layout_values_flags_and_ratios_excluded():
    e, results = _entry("quest_style.txt")
    assert e["entry_date"] == "2026-03-14", "collected date wins over reported"
    assert (e["total_cholesterol_mg_dl"], e["hdl_mg_dl"], e["triglycerides_mg_dl"], e["ldl_mg_dl"]) == (218, 52, 141, 142)
    assert e["blood_glucose_mg_dl"] == 92 and e["hba1c_percent"] == 5.6
    labels = {r.label for r in results}
    assert not any("RATIO" in label for label in labels), "ratios are not LDL/total"
    assert e["non_hdl_mg_dl"] == 166, "non-HDL is its own metric, not LDL or total"
    assert e["warnings"] == []


def test_labcorp_previous_result_column_does_not_become_the_value():
    e, _ = _entry("labcorp_style.txt")
    assert e["entry_date"] == "2026-04-02", "'Date Collected' beats 'Date Reported' on the same line"
    assert e["ldl_mg_dl"] == 122 and e["total_cholesterol_mg_dl"] == 201, "current, not 107/185 from last year"
    assert e["hdl_mg_dl"] == 61
    assert e["apob_mg_dl"] == 95
    assert not any("VLDL" in p["label"] for p in e["provenance"].values())


def test_qualified_value_is_a_warning_not_a_number():
    e, _ = _entry("labcorp_style.txt")
    assert e["lpa_value"] is None and e["lpa_unit"] is None
    assert any("<10" in w and "not stored" in w for w in e["warnings"])


def test_mychart_stacked_layout_converts_mmol_in_python():
    e, _ = _entry("mychart_style.txt")
    assert e["entry_date"] == "2026-01-09"
    assert e["total_cholesterol_mg_dl"] == 188
    assert e["ldl_mg_dl"] == pytest.approx(119.9, abs=0.1), "3.1 mmol/L x 38.67"
    assert e["hdl_mg_dl"] == pytest.approx(61.9, abs=0.1)
    assert e["triglycerides_mg_dl"] == pytest.approx(106.3, abs=0.1), "1.2 mmol/L x 88.57"
    assert e["hba1c_percent"] == 5.5, "37 mmol/mol -> 5.5 %"
    assert e["provenance"]["ldl_mg_dl"]["converted"] is True


def test_csv_export_rows_with_thousands_separator_bp_and_lpa():
    text = (FIX / "export.csv").read_text()
    results = lab.parse_lab_lines(text)
    by_key = {r.key: r for r in results}
    assert by_key["triglycerides_mg_dl"].value == 1020
    assert (by_key["bp"].systolic, by_key["bp"].diastolic) == (128, 82)
    assert by_key["lpa"].value == 45 and by_key["lpa"].lpa_unit == "mg_dl"
    assert by_key["weight_kg"].value == pytest.approx(82.6, abs=0.1)
    assert {r.row_date for r in results} == {"2026-02-11"}


def test_direct_ldl_wins_over_calculated_and_the_disagreement_is_shown():
    text = "LDL Cholesterol Calc  150 mg/dL\nLDL Cholesterol Direct  138 mg/dL\n"
    e = lab.build_entry(lab.parse_lab_lines(text), "2026-01-01")
    assert e["ldl_mg_dl"] == 138
    assert any("both appear" in w for w in e["warnings"])


@pytest.mark.parametrize(
    "label",
    ["Cholesterol/HDL Ratio", "VLDL Cholesterol", "LDL/HDL Ratio", "HDL Large", "Cholesterol, LDL Particle Number"],
)
def test_look_alike_labels_never_match(label):
    assert lab.match_label(label) is None


@pytest.mark.parametrize(
    "label,key",
    [
        ("LDL-C (NIH Calc)", "ldl_mg_dl"),
        ("Cholesterol, Total", "total_cholesterol_mg_dl"),
        ("CHOLESTEROL", "total_cholesterol_mg_dl"),
        ("HbA1c", "hba1c_percent"),
        ("Hemoglobin A1c", "hba1c_percent"),
        ("Lipoprotein (a)", "lpa"),
        ("Apo B", "apob_mg_dl"),
        ("Glucose, Fasting", "blood_glucose_mg_dl"),
    ],
)
def test_label_variants_map(label, key):
    assert lab.match_label(label) == key


def test_no_unit_and_implausible_in_default_unit_is_refused_not_guessed():
    r = lab.resolve_value("ldl_mg_dl", "LDL", "3.1", None)
    assert r.value is None and any("plausible" in w for w in r.warnings)


def test_no_unit_but_plausible_is_assumed_and_says_so():
    r = lab.resolve_value("ldl_mg_dl", "LDL", "130", None)
    assert r.value == 130 and any("assumed" in w for w in r.warnings)


def test_lpa_without_a_unit_is_not_stored():
    r = lab.resolve_value("lpa", "Lp(a)", "75", None)
    assert r.value is None and r.lpa_unit is None


def test_lpa_mg_per_l_converts_exactly():
    r = lab.resolve_value("lpa", "Lp(a)", "300", "mg/L")
    assert (r.value, r.lpa_unit) == (30.0, "mg_dl")


def test_european_decimal_comma_and_thousands():
    assert lab.parse_number("5,6") == 5.6
    assert lab.parse_number("1,020") == 1020


def test_dates_in_several_portal_formats():
    for text, iso in [
        ("Collected: 2026-07-15", "2026-07-15"),
        ("Collected: 07/15/2026", "2026-07-15"),
        ("Date collected Jul 15, 2026 8:00", "2026-07-15"),
        ("Specimen collected 15-Jul-2026", "2026-07-15"),
        ("Collected 7/15/26", "2026-07-15"),
    ]:
        d, _ = lab.find_report_date(text)
        assert d is not None and d.isoformat() == iso, text


def test_two_different_collection_dates_warn():
    d, warns = lab.find_report_date("Collected: 01/05/2026\nCollected: 04/05/2026\n")
    assert d.isoformat() == "2026-01-05" and any("more than one" in w for w in warns)


def test_no_date_is_reported_not_invented():
    d, warns = lab.find_report_date("LDL 130 mg/dL")
    assert d is None and warns


def test_line_contains_checks_label_and_value_together():
    text = "HDL Cholesterol   52 mg/dL\nTriglycerides 141 mg/dL"
    assert lab.line_contains(text, "HDL Cholesterol", "52")
    assert not lab.line_contains(text, "HDL Cholesterol", "141"), "the number exists, but on another test's line"
    assert not lab.line_contains(text, "LDL", "999")


def test_emr_print_with_status_column_and_several_dates():
    """A clinic EMR print-out: each row leads with a one-letter status ("F"),
    the unit sits in parentheses after the range, LDL is not calculated, and
    there are order / received / collection / report dates plus a DOB."""
    text = (FIX / "quest_emr_custom.txt").read_text()
    results = lab.parse_lab_lines(text)
    by_key = {r.key: r.value for r in results}
    assert by_key == {"total_cholesterol_mg_dl": 245, "hdl_mg_dl": 36, "triglycerides_mg_dl": 410, "non_hdl_mg_dl": 209}
    d, warns = lab.find_report_date(text)
    assert d.isoformat() == "2026-05-01", "collection date, not order (04/28), received/report (05/02) or DOB"
    assert warns == []
    notes = lab.report_notes(text)
    assert any("LDL was not calculated" in n for n in notes)
    assert any("NOT fasting" in n for n in notes)


def test_specimen_received_is_not_labelled_a_collection_date():
    """With no collection date, the earliest receipt/report-side date is the
    closest stand-in for the draw -- but it must be SAID to be a stand-in."""
    d, warns = lab.find_report_date("Specimen Received: 05/01/2026\nReport: 05/03/2026")
    assert d.isoformat() == "2026-05-01" and any("No collection date found" in w for w in warns)


def test_dob_is_never_used_as_the_report_date():
    d, _ = lab.find_report_date("DOB: 01/02/1970\n")
    assert d is None


def test_extra_metrics_parse_with_unit_conversion():
    text = (
        "Uric Acid 7.4 H mg/dL 3.4-7.0\n"
        "ALT (SGPT) 62 H U/L 7-55\n"
        "AST (SGOT) 31 U/L\n"
        "hs-CRP 4.1 mg/L\n"
        "Creatinine 88 umol/L\n"
        "eGFR Non-Afr. American 72 mL/min/1.73m2\n"
        "Ferritin 210 ng/mL\n"
        "Vitamin D, 25-OH, Total 55 nmol/L\n"
        "Vitamin B12 480 pg/mL\n"
        "Folate 9.1 ng/mL\n"
        "TSH 2.2 mIU/L\n"
        "Insulin 14 uIU/mL\n"
        "tTG IgA 1.1 U/mL\n"
        "Sodium 139 mmol/L\n"
        "Potassium 4.2 mmol/L\n"
    )
    e = lab.build_entry(lab.parse_lab_lines(text), "2026-01-01")
    assert e["uric_acid_mg_dl"] == 7.4 and e["alt_u_l"] == 62 and e["ast_u_l"] == 31 and e["hscrp_mg_l"] == 4.1
    assert e["creatinine_mg_dl"] == pytest.approx(1.0, abs=0.01), "88 umol/L x 0.011312"
    assert e["egfr_ml_min"] == 72 and e["ferritin_ng_ml"] == 210
    assert e["vitamin_d_ng_ml"] == pytest.approx(22.0, abs=0.1), "55 nmol/L x 0.4006"
    assert e["b12_pg_ml"] == 480 and e["folate_ng_ml"] == 9.1 and e["tsh_miu_l"] == 2.2
    assert e["fasting_insulin_uiu_ml"] == 14 and e["ttg_iga_u_ml"] == 1.1
    assert e["sodium_mmol_l"] == 139 and e["potassium_mmol_l"] == 4.2


def test_find_patient_from_a_page_header():
    text = (FIX / "quest_emr_custom.txt").read_text()
    name, dob = lab.find_patient(text)
    assert name == "DOE, Jane" and dob.isoformat() == "1970-01-02"


def test_find_patient_from_a_patient_label():
    name, dob = lab.find_patient("Patient Name: Smith, Alex\nDate of Birth: 3/4/1985\n")
    assert name == "Smith, Alex" and dob.isoformat() == "1985-03-04"


def test_no_patient_printed_is_unknown():
    assert lab.find_patient("LDL 130 mg/dL") == (None, None)


def test_name_matching_is_word_based_and_order_free():
    assert lab.name_matches("Jason", "BENTLEY, Jason M")
    assert lab.name_matches("Jason Bentley", "BENTLEY, Jason")
    assert not lab.name_matches("Jason Bentley", "BENTLEY, Alicia")
    assert not lab.name_matches("", "BENTLEY, Alicia")


def test_fasting_detection_prefers_not_fasting():
    assert lab.report_fasting("FASTING: NO\nFASTING:NO") == 0
    assert lab.report_fasting("Fasting: Yes") == 1
    assert lab.report_fasting("nothing here") is None


def test_windows_line_endings_do_not_separate_a_label_from_its_value_and_unit():
    """CRLF text (a Windows paste or file) once became a blank line after every
    line, so "LDL / 3.1 / <2.6 / mmol/L" lost its unit and the value was refused."""
    text = (FIX / "mychart_style.txt").read_text().replace("\n", "\r\n")
    e = lab.build_entry(lab.parse_lab_lines(text), "2026-01-09")
    assert e["ldl_mg_dl"] == pytest.approx(119.9, abs=0.1)
    assert e["triglycerides_mg_dl"] == pytest.approx(106.3, abs=0.1)


def test_blank_lines_between_value_range_and_unit_are_spacing():
    text = "LDL Cholesterol\n\n3.1\n\n<2.6\n\nmmol/L\n\nTriglycerides\n\n1.2\n\nmmol/L\n"
    e = lab.build_entry(lab.parse_lab_lines(text), "2026-01-09")
    assert e["ldl_mg_dl"] == pytest.approx(119.9, abs=0.1) and e["triglycerides_mg_dl"] == pytest.approx(106.3, abs=0.1)
