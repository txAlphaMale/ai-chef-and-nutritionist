"""2026-09-13 finding: leftovers are accounted for correctly once linked
(MealPlanEntry.leftover_of_entry_id, see test_meal_plan_leftovers.py), but
that link could only ever be created manually, AFTER a plan already
existed -- generation itself never proposed one, so a household that
"welcomes leftovers" as a quick-prep strategy got no help from the one
feature positioned to exploit it by default.

Generation can't reference a sibling entry's real id (nothing has one
yet, the whole week is proposed in one response), so it proposes by
day_of_week/meal_type instead -- these tests cover both halves: parsing
(meal_plan_service.parse_meal_plan_response) and resolution
(routers/meal_plan.py's create_meal_plan, once every entry in the batch
actually has an id)."""

from __future__ import annotations

import json

from app.models import MealPlanEntry, Recipe
from app.routers.meal_plan import create_meal_plan
from app.schemas.meal_plan import MealPlanCreate, MealPlanEntryCreate
from app.services import meal_plan_service

# --- parse_meal_plan_response ----------------------------------------------


def _raw(entries):
    return json.dumps({"entries": entries})


def test_parses_a_well_formed_leftover_proposal():
    raw = _raw(
        [
            {"day_of_week": 0, "meal_type": "dinner", "recipe_id": 1, "servings": 6},
            {
                "day_of_week": 1,
                "meal_type": "lunch",
                "recipe_id": 1,
                "leftover_of_day_of_week": 0,
                "leftover_of_meal_type": "dinner",
            },
        ]
    )
    entries = meal_plan_service.parse_meal_plan_response(raw)
    assert entries[1]["leftover_of_day_of_week"] == 0
    assert entries[1]["leftover_of_meal_type"] == "dinner"
    assert entries[0]["leftover_of_day_of_week"] is None


def test_an_invalid_meal_type_is_dropped_not_trusted():
    raw = _raw(
        [
            {
                "day_of_week": 1,
                "meal_type": "lunch",
                "leftover_of_day_of_week": 0,
                "leftover_of_meal_type": "brunch",  # not a real meal_type
            }
        ]
    )
    entries = meal_plan_service.parse_meal_plan_response(raw)
    assert entries[0]["leftover_of_day_of_week"] is None
    assert entries[0]["leftover_of_meal_type"] is None


def test_only_one_of_the_pair_present_is_treated_as_neither():
    raw = _raw([{"day_of_week": 1, "meal_type": "lunch", "leftover_of_day_of_week": 0}])
    entries = meal_plan_service.parse_meal_plan_response(raw)
    assert entries[0]["leftover_of_day_of_week"] is None
    assert entries[0]["leftover_of_meal_type"] is None


# --- create_meal_plan's resolution ------------------------------------------


def _plan_payload(entries):
    from datetime import date

    return MealPlanCreate(week_start_date=date(2026, 9, 14), household_size_snapshot=2, entries=entries)


def test_a_valid_proposal_resolves_to_a_real_leftover_of_entry_id(db_session):
    recipe = Recipe(title="Big Batch Chili", default_servings=2)
    db_session.add(recipe)
    db_session.commit()

    payload = _plan_payload(
        [
            MealPlanEntryCreate(day_of_week=0, meal_type="dinner", recipe_id=recipe.id, servings=6),
            MealPlanEntryCreate(
                day_of_week=1,
                meal_type="lunch",
                recipe_id=recipe.id,
                servings=2,
                leftover_of_day_of_week=0,
                leftover_of_meal_type="dinner",
            ),
        ]
    )
    result = create_meal_plan(payload, db_session)
    origin_entry = next(e for e in result.entries if e.day_of_week == 0)
    leftover_entry = next(e for e in result.entries if e.day_of_week == 1)
    assert leftover_entry.leftover_of_entry_id == origin_entry.id


def test_a_reference_to_a_nonexistent_slot_is_dropped(db_session):
    recipe = Recipe(title="Solo Dish", default_servings=2)
    db_session.add(recipe)
    db_session.commit()

    payload = _plan_payload(
        [
            MealPlanEntryCreate(
                day_of_week=1,
                meal_type="lunch",
                recipe_id=recipe.id,
                # No Sunday dinner slot exists in this plan at all.
                leftover_of_day_of_week=6,
                leftover_of_meal_type="dinner",
            ),
        ]
    )
    result = create_meal_plan(payload, db_session)
    assert result.entries[0].leftover_of_entry_id is None


def test_a_reference_to_a_recipe_less_slot_is_dropped(db_session):
    payload = _plan_payload(
        [
            MealPlanEntryCreate(day_of_week=0, meal_type="dinner"),  # no recipe_id, no new_recipe
            MealPlanEntryCreate(
                day_of_week=1,
                meal_type="lunch",
                leftover_of_day_of_week=0,
                leftover_of_meal_type="dinner",
            ),
        ]
    )
    result = create_meal_plan(payload, db_session)
    leftover_entry = next(e for e in result.entries if e.day_of_week == 1)
    assert leftover_entry.leftover_of_entry_id is None


def test_a_reference_to_a_later_slot_is_dropped_not_trusted(db_session):
    """A hallucinated or out-of-order reference (the "origin" is actually
    LATER in the week) must not resolve -- a leftover cannot come from
    the future."""
    recipe = Recipe(title="Later Dish", default_servings=2)
    db_session.add(recipe)
    db_session.commit()

    payload = _plan_payload(
        [
            MealPlanEntryCreate(
                day_of_week=0,
                meal_type="dinner",
                leftover_of_day_of_week=1,  # Tuesday -- later than this Monday slot
                leftover_of_meal_type="lunch",
            ),
            MealPlanEntryCreate(day_of_week=1, meal_type="lunch", recipe_id=recipe.id),
        ]
    )
    result = create_meal_plan(payload, db_session)
    monday_entry = next(e for e in result.entries if e.day_of_week == 0)
    assert monday_entry.leftover_of_entry_id is None


def test_same_day_earlier_meal_type_is_a_valid_origin(db_session):
    """Breakfast leftovers reused at lunch, same day -- meal_type order
    (breakfast < lunch < dinner < snack) has to be the tiebreak when
    day_of_week is equal, not just day_of_week alone."""
    recipe = Recipe(title="Big Breakfast Bake", default_servings=2)
    db_session.add(recipe)
    db_session.commit()

    payload = _plan_payload(
        [
            MealPlanEntryCreate(day_of_week=2, meal_type="breakfast", recipe_id=recipe.id, servings=6),
            MealPlanEntryCreate(
                day_of_week=2,
                meal_type="lunch",
                recipe_id=recipe.id,
                leftover_of_day_of_week=2,
                leftover_of_meal_type="breakfast",
            ),
        ]
    )
    result = create_meal_plan(payload, db_session)
    breakfast_entry = next(e for e in result.entries if e.meal_type == "breakfast")
    lunch_entry = next(e for e in result.entries if e.meal_type == "lunch")
    assert lunch_entry.leftover_of_entry_id == breakfast_entry.id


def test_no_proposal_means_no_leftover_link_as_before(db_session):
    recipe = Recipe(title="Ordinary Dish", default_servings=2)
    db_session.add(recipe)
    db_session.commit()
    payload = _plan_payload([MealPlanEntryCreate(day_of_week=0, meal_type="dinner", recipe_id=recipe.id)])
    result = create_meal_plan(payload, db_session)
    assert result.entries[0].leftover_of_entry_id is None
