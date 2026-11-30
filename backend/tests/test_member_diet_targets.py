"""Per-member eating targets: the prompt section, folding per-person
variants into notes, the net-carb check, and the API round trip."""

from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from app.models import HouseholdMember
from app.schemas.household import HouseholdMemberCreate, HouseholdMemberUpdate
from app.services import dietary_pattern_service as dps
from app.services import meal_plan_service as mps


def _m(name, pattern=None, limit=None, notes=None, mid=1):
    return HouseholdMember(id=mid, name=name, dietary_pattern=pattern, net_carb_limit_g=limit, diet_notes=notes)


def test_a_household_that_sets_nothing_sends_no_per_person_section():
    members = [_m("Jason"), _m("Michelle")]
    assert dps.member_targets_for_prompt(members, "portfolio_ldl") == []
    assert dps.format_member_targets_section([]) == ""


def test_prompt_lists_each_members_own_target_and_asks_for_one_shared_meal():
    targets = dps.member_targets_for_prompt(
        [_m("Michelle", "keto", 25, mid=2), _m("Jason", None, None, "eats apples, honey and sweetened yogurt", mid=1)],
        "portfolio_ldl",
    )
    text = dps.format_member_targets_section(targets)
    assert "Michelle: eats strict low-carb (keto)" in text
    assert "NET carbs (total carbohydrate minus fiber) under 25 g per day" in text
    assert "Jason: follows the household pattern above; also: eats apples, honey and sweetened yogurt" in text
    assert "ONE shared main dish" in text and "person_variants" in text


def test_member_without_own_pattern_but_with_a_limit_inherits_the_household_pattern():
    t = dps.member_targets_for_prompt([_m("Jason", None, 100)], "portfolio_ldl")
    text = dps.format_member_targets_section(t)
    assert "Portfolio-style" in text and "under 100 g per day" in text


def test_variants_fold_into_notes_without_losing_existing_notes():
    v = [{"member": "Michelle", "adjustment": "skip the rice, double the greens"}, {"member": "", "adjustment": "x"}, "junk"]
    assert dps.fold_person_variants("quick", v) == "quick | Per person -- Michelle: skip the rice, double the greens"
    assert dps.fold_person_variants(None, v) == "Per person -- Michelle: skip the rice, double the greens"
    assert dps.fold_person_variants("quick", []) == "quick"
    assert dps.fold_person_variants("quick", None) == "quick"


def test_parse_meal_plan_response_carries_variants_into_notes():
    raw = (
        '{"entries": [{"day_of_week": 1, "meal_type": "dinner", "recipe_id": null, "servings": 2, '
        '"notes": null, "person_variants": [{"member": "Michelle", "adjustment": "no squash"}]}]}'
    )
    entries = mps.parse_meal_plan_response(raw)
    assert entries[0]["notes"] == "Per person -- Michelle: no squash"


def test_generation_prompt_includes_the_section_only_when_targets_exist(db_session):
    db_session.add_all([_m("Michelle", "keto", 25, mid=1), _m("Jason", mid=2)])
    db_session.commit()
    ctx = mps.gather_generation_context(db_session, None, ["dinner"], None, [], None)
    assert "Per-person targets" in mps.build_generation_prompt(ctx)
    db_session.query(HouseholdMember).delete()
    db_session.commit()
    ctx = mps.gather_generation_context(db_session, None, ["dinner"], None, [], None)
    assert "Per-person targets" not in mps.build_generation_prompt(ctx)


# --- net-carb check --------------------------------------------------------------


def _day(d, carbs, fiber, entries=3, contributing=3, source="planned"):
    totals = {"carbs_g": carbs}
    if fiber is not None:
        totals["fiber_g"] = fiber
    return {"day_of_week": d, "totals": totals, "entry_count": entries, "contributing_entry_count": contributing, "source": source}


def test_net_carbs_subtract_fiber_and_flag_only_members_with_a_limit():
    members = [_m("Michelle", None, 25, mid=2), _m("Jason", mid=1)]
    out = mps.compute_net_carb_checks([_day(0, 40.0, 18.0), _day(1, 60.0, 10.0)], members)
    assert [c["name"] for c in out] == ["Michelle"], "Jason set no limit"
    d0, d1 = out[0]["days"]
    assert d0["net_carbs_g"] == 22.0 and d0["over"] is False
    assert d1["net_carbs_g"] == 50.0 and d1["over"] is True


def test_missing_nutrition_makes_the_figure_incomplete_never_a_false_overage():
    members = [_m("Michelle", None, 25)]
    out = mps.compute_net_carb_checks(
        [_day(0, 10.0, 2.0, entries=3, contributing=1), {"day_of_week": 1, "totals": {}, "entry_count": 2}], members
    )
    d0, d1 = out[0]["days"]
    assert d0["incomplete"] is True and d0["over"] is False
    assert d1["net_carbs_g"] is None and d1["over"] is False and d1["incomplete"] is True


def test_unknown_fiber_is_incomplete():
    out = mps.compute_net_carb_checks([_day(0, 20.0, None)], [_m("M", None, 25)])
    assert out[0]["days"][0]["incomplete"] is True


# --- schema / API ------------------------------------------------------------------


def test_member_schema_validates_pattern_and_limit():
    ok = HouseholdMemberCreate(name="M", dietary_pattern="keto", net_carb_limit_g=25, diet_notes="n")
    assert ok.dietary_pattern == "keto"
    with pytest.raises(ValidationError):
        HouseholdMemberCreate(name="M", dietary_pattern="carnivore")
    with pytest.raises(ValidationError):
        HouseholdMemberUpdate(net_carb_limit_g=-1)


def test_member_round_trip_through_the_router(db_session):
    from app.routers import household as hr

    created = hr.create_member(
        HouseholdMemberCreate(name="Michelle", birth_date=date(1972, 3, 4), dietary_pattern="keto", net_carb_limit_g=25),
        db_session,
    )
    assert (created.dietary_pattern, created.net_carb_limit_g) == ("keto", 25)
    updated = hr.update_member(created.id, HouseholdMemberUpdate(net_carb_limit_g=20, diet_notes="no dairy at night"), db_session)
    assert updated.net_carb_limit_g == 20 and updated.diet_notes == "no dairy at night" and updated.dietary_pattern == "keto"
    cleared = hr.update_member(created.id, HouseholdMemberUpdate(dietary_pattern=None), db_session)
    assert cleared.dietary_pattern is None


def test_keto_is_offered_as_a_pattern_option():
    keys = {p["key"] for p in dps.DIETARY_PATTERNS}
    assert {"portfolio_ldl", "keto"} <= keys
    assert dps.get_pattern_guidance("keto").startswith("This household follows a strict low-carb")
