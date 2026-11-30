"""The household brief (what leaves the app) and the chef_plan import."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest
from fastapi import HTTPException

from app.models import (
    HealthMetricEntry,
    HouseholdMember,
    HouseholdPreferences,
    InventoryItem,
    Recipe,
    RecipeIngredient,
)
from app.routers import meal_plan as mp_router
from app.schemas.meal_plan import ExternalPlanImportRequest
from app.services import external_plan_service as ext
from app.services import gemini_brief_service as brief


def _prefs(db, **kw):
    p = HouseholdPreferences(household_size=2, dietary_restrictions=["gluten-free"], gluten_observance_level="strict",
                             restricted_allergens=["gluten"], **kw)
    db.add(p)
    db.commit()
    return p


# --- brief -----------------------------------------------------------------------


def test_brief_leads_with_hard_rules_and_never_asserts_safety(db_session):
    _prefs(db_session)
    text = brief.build_brief(db_session, today=date(2026, 12, 1))
    assert text.index("Hard rules") < text.index("People") < text.index("In the kitchen now")
    assert "gluten-free" in text and "Treat gluten as a medical restriction" in text
    assert "Do not claim a dish is gluten-free" in text
    assert '"chef_plan": 1' in text


def test_brief_includes_per_member_targets_and_pantry_but_no_prices(db_session):
    _prefs(db_session)
    db_session.add_all([
        HouseholdMember(name="Michelle", dietary_pattern="keto", net_carb_limit_g=25),
        HouseholdMember(name="Jason", diet_notes="keeps apples and honey"),
        InventoryItem(name="cottage cheese", quantity=1, expiration_date=date(2026, 12, 3)),
        InventoryItem(name="rice", quantity=2, unit_price=9.99),
    ])
    db_session.commit()
    text = brief.build_brief(db_session, today=date(2026, 12, 1))
    assert "Michelle: eats strict low-carb" in text and "under 25 g per day" in text
    assert "Jason: keeps apples and honey" in text
    assert "Use soon: cottage cheese (2026-12-03)" in text and "rice" in text
    assert "9.99" not in text


def test_health_is_excluded_by_default_and_value_free_when_requested(db_session):
    _prefs(db_session)
    m = HouseholdMember(name="Jason", sex="male")
    db_session.add(m)
    db_session.commit()
    db_session.add(HealthMetricEntry(household_member_id=m.id, entry_date=date(2026, 5, 1), ldl_mg_dl=131.0, uric_acid_mg_dl=7.9))
    db_session.commit()
    assert "LDL" not in brief.build_brief(db_session)
    text = brief.build_brief(db_session, include_health_flags=True)
    assert "LDL cholesterol (high)" in text and "Uric acid (high)" in text
    assert "131" not in text and "7.9" not in text, "which tests, never the numbers"


# --- chef_plan import --------------------------------------------------------------


def _recipe(db, title, ingredients=("beef",)):
    r = Recipe(title=title, default_servings=2, instructions=[], source="manual")
    r.ingredients = [RecipeIngredient(ingredient_name=i, quantity=1, unit="lb") for i in ingredients]
    db.add(r)
    db.commit()
    return r


def _plan(entries, **extra):
    return json.dumps({"chef_plan": 1, "week_start": "2026-12-07", "entries": entries, **extra})


def test_title_matches_an_existing_recipe_despite_punctuation_and_and(db_session):
    r = _recipe(db_session, "Garlic-Butter Ground Beef & Spaghetti Squash")
    entries, ws, _ = ext.parse_external_plan(
        db_session, _plan([{"day": "Mon", "meal": "dinner", "title": "garlic butter ground beef and spaghetti squash"}])
    )
    assert ws == date(2026, 12, 7) and entries[0]["recipe_id"] == r.id
    entries, _, _ = ext.parse_external_plan(
        db_session, _plan([{"day": "Monday", "meal": "dinner", "title": "Garlic-Butter Ground Beef & Spaghetti Squash!"}])
    )
    assert entries[0]["recipe_id"] == r.id


def test_ambiguous_titles_are_not_guessed(db_session):
    _recipe(db_session, "Chicken soup with rice")
    _recipe(db_session, "Chicken soup with noodles")
    entries, _, _ = ext.parse_external_plan(db_session, _plan([{"day": "Tue", "meal": "lunch", "title": "Chicken soup"}]))
    assert entries[0]["recipe_id"] is None


def test_unmatched_title_with_ingredients_becomes_a_proposed_recipe_with_claims_stripped(db_session):
    entries, _, _ = ext.parse_external_plan(
        db_session,
        _plan([{"day": "Wednesday", "meal": "dinner", "title": "Crispy thighs", "servings": 2,
                "ingredients": [{"name": "chicken thighs", "quantity": 2, "unit": "lb"}, {"name": "cauliflower"}],
                "tags": ["keto", "gluten-free"]}]),
    )
    nr = entries[0]["new_recipe"]
    assert nr["title"] == "Crispy thighs" and len(nr["ingredients"]) == 2
    assert "gluten-free" not in nr["tags"], "an absence claim from another assistant is never trusted"


def test_per_person_adjustments_fold_into_notes_and_bad_rows_are_reported(db_session):
    entries, _, warns = ext.parse_external_plan(
        db_session,
        _plan([
            {"day": "Thu", "meal": "dinner", "title": "x", "notes": "quick",
             "per_person": [{"member": "Michelle", "adjustment": "skip the squash"}]},
            {"day": "Someday", "meal": "dinner", "title": "bad day"},
            {"day": "Fri", "meal": "elevenses", "title": "bad meal"},
            {"day": "Thu", "meal": "dinner", "title": "duplicate slot"},
        ]),
    )
    assert len(entries) == 1 and "Per person -- Michelle: skip the squash" in entries[0]["notes"]
    assert any("unrecognised day" in w for w in warns)
    assert any("unrecognised meal" in w for w in warns)
    assert any("more than once" in w for w in warns)


def test_smoothie_and_main_meal_aliases_map_to_real_slots(db_session):
    entries, _, _ = ext.parse_external_plan(
        db_session, _plan([{"day": "Mon", "meal": "smoothie", "title": "s"}, {"day": "Mon", "meal": "main meal", "title": "m"}])
    )
    assert {e["meal_type"] for e in entries} == {"breakfast", "lunch"}


def test_fenced_json_is_accepted_and_garbage_is_a_clear_error(db_session):
    text = "Here you go!\n```json\n" + _plan([{"day": "Mon", "meal": "dinner", "title": "x"}]) + "\n```"
    entries, _, _ = ext.parse_external_plan(db_session, text)
    assert len(entries) == 1
    with pytest.raises(ext.ImportFormatError):
        ext.parse_external_plan(db_session, "Monday: eat a salad")


def test_endpoint_returns_a_generate_shaped_preview_with_allergen_warnings(db_session):
    _prefs(db_session)
    payload = ExternalPlanImportRequest(
        text=_plan([{"day": "Mon", "meal": "dinner", "title": "Pasta night",
                     "ingredients": [{"name": "wheat pasta", "quantity": 1, "unit": "lb"}]}])
    )
    out = mp_router.import_external_plan(payload, db_session)
    entry = out.plan.entries[0]
    assert out.plan.week_start_date == date(2026, 12, 7) and out.plan.status == "draft"
    assert entry.restriction_warnings, "the household's gluten rule is checked against the imported ingredients"


def test_endpoint_needs_a_week_and_rejects_non_plans(db_session):
    with pytest.raises(HTTPException) as e1:
        mp_router.import_external_plan(ExternalPlanImportRequest(text="nothing useful here"), db_session)
    assert e1.value.status_code == 400
    no_week = json.dumps({"entries": [{"day": "Mon", "meal": "dinner", "title": "x"}]})
    with pytest.raises(HTTPException) as e2:
        mp_router.import_external_plan(ExternalPlanImportRequest(text=no_week), db_session)
    assert "week_start" in e2.value.detail
    ok = mp_router.import_external_plan(
        ExternalPlanImportRequest(text=no_week, week_start_date=date.today() + timedelta(days=1)), db_session
    )
    assert len(ok.plan.entries) == 1


def test_imported_preview_confirms_through_the_normal_create_endpoint(db_session):
    """The whole point of reusing the generate preview shape: what the import
    returns must be accepted, unchanged, by POST /api/meal-plans."""
    _prefs(db_session)
    out = mp_router.import_external_plan(
        ExternalPlanImportRequest(
            text=_plan([{"day": "Wed", "meal": "dinner", "title": "Crispy thighs",
                         "per_person": [{"member": "Michelle", "adjustment": "extra greens"}],
                         "ingredients": [{"name": "chicken thighs", "quantity": 2, "unit": "lb"}]}])
        ),
        db_session,
    )
    saved = mp_router.create_meal_plan(out.plan, db_session)
    entry = saved.entries[0]
    assert entry.recipe_id is not None and "Per person -- Michelle: extra greens" in entry.notes
    recipe = db_session.get(Recipe, entry.recipe_id)
    assert recipe.title == "Crispy thighs" and recipe.source == "ai_generated"


def test_replys_own_week_wins_over_the_form_and_a_disagreement_is_reported(db_session):
    text = _plan([{"day": "Mon", "meal": "dinner", "title": "x"}])  # week_start 2026-12-07
    out = mp_router.import_external_plan(
        ExternalPlanImportRequest(text=text, week_start_date=date(2026, 11, 30)), db_session
    )
    assert out.plan.week_start_date == date(2026, 12, 7)
    assert any("The reply's week was used" in w for w in out.import_warnings)


def test_a_non_monday_week_start_is_snapped_to_its_monday(db_session):
    text = json.dumps({"week_start": "2026-12-09", "entries": [{"day": "Mon", "meal": "dinner", "title": "x"}]})
    out = mp_router.import_external_plan(ExternalPlanImportRequest(text=text), db_session)
    assert out.plan.week_start_date == date(2026, 12, 7)
    assert any("not a Monday" in w for w in out.import_warnings)
