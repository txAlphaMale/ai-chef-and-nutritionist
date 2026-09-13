"""Backlog B17.2 -- the roll-ups read the log where there is one.

B17.1 built the table. This is the item that makes it mean something:
`/nutrition-summary` and `/diet-quality-score` now describe what was
EATEN on days that have a food log, and what was PLANNED on days that do
not, with every day saying which it is.

Two things here are worth more than the rest of the file.

**The units seam.** A log row holds the absolute amount eaten
(per-serving x servings); the planned summary counts each recipe's
per-serving figure once. Swapping one for the other without dividing by
household size would have moved every total by a factor of the household
size, against per-member DRI targets, with nothing on screen to show it.
`test_a_followed_plan_produces_the_same_numbers_from_either_source` is
the guard: cook it exactly as planned and both paths must agree.

**A pre-existing defect this work uncovered.** The diet-quality scorer
summed WHOLE-RECIPE ingredient grams against PER-SERVING calories, and
then divided the two, so every food-group density was inflated by that
recipe's serving count. See the test at the bottom of this file.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from app.models import (
    FoodLogEntry,
    HouseholdPreferences,
    MealPlan,
    MealPlanEntry,
    Recipe,
    RecipeIngredient,
)
from app.services import diet_quality_service, food_log_service

MONDAY = date(2026, 8, 17)


def _plan(db, entries_per_day=1, nutrition=None, servings=2, days=(0, 1)):
    plan = MealPlan(week_start_date=MONDAY, status="active")
    db.add(plan)
    db.commit()
    recipe = Recipe(
        title="Lentil Soup",
        default_servings=4,
        nutrition=nutrition if nutrition is not None else {"calories": 500.0, "protein_g": 20.0},
        nutrition_provenance="computed",
    )
    db.add(recipe)
    db.commit()
    for day in days:
        for _ in range(entries_per_day):
            db.add(
                MealPlanEntry(
                    meal_plan_id=plan.id, day_of_week=day, meal_type="dinner", recipe_id=recipe.id, servings=servings
                )
            )
    db.commit()
    db.refresh(plan)
    return plan, recipe


def _log(db, plan, day_of_week, *, recipe=None, servings=2, nutrition=None, provenance="computed", description="X"):
    """A log row landing on `day_of_week` of the plan's week, at midday
    local time so no timezone offset in the test can push it off the day."""
    eaten = datetime.combine(plan.week_start_date + timedelta(days=day_of_week), time(12, 0), tzinfo=timezone.utc)
    row = FoodLogEntry(
        eaten_at=eaten,
        meal_type="dinner",
        source="meal_plan" if recipe else "manual",
        description=recipe.title if recipe else description,
        recipe_id=recipe.id if recipe else None,
        servings=servings,
        nutrition=nutrition if nutrition is not None else {},
        nutrition_provenance=provenance if nutrition else None,
    )
    db.add(row)
    db.commit()
    return row


def _prefs(db, household_size=2):
    db.add(HouseholdPreferences(household_size=household_size))
    db.commit()


# --- The fallback is per day, and every day says which it is -------------


def test_with_no_log_at_all_every_day_still_reports_the_plan(db_session):
    _prefs(db_session)
    plan, _ = _plan(db_session)

    summary = food_log_service.build_intake_summary(db_session, plan)

    assert [d["source"] for d in summary["days"]] == ["planned", "planned"]
    assert summary["logged_days"] == 0
    assert summary["planned_days"] == 2


def test_a_logged_day_reports_intake_and_an_unlogged_one_reports_the_plan(db_session):
    """The mixture is the point. A household that logs half the week must
    see half real data, and must be able to tell which half."""
    _prefs(db_session)
    plan, recipe = _plan(db_session)
    _log(db_session, plan, 0, recipe=recipe, servings=2, nutrition={"calories": 1000.0})

    days = {d["day_of_week"]: d for d in food_log_service.build_intake_summary(db_session, plan)["days"]}

    assert days[0]["source"] == "logged"
    assert days[1]["source"] == "planned"


def test_a_day_eaten_but_never_planned_still_appears(db_session):
    """Logging a meal on a day the plan left empty must not vanish. It is
    intake, and intake is the thing being summarised."""
    _prefs(db_session)
    plan, recipe = _plan(db_session, days=(0,))
    _log(db_session, plan, 5, recipe=recipe, servings=2, nutrition={"calories": 800.0})

    days = {d["day_of_week"]: d for d in food_log_service.build_intake_summary(db_session, plan)["days"]}

    assert set(days) == {0, 5}
    assert days[5]["source"] == "logged"


# --- The units seam ------------------------------------------------------


def test_a_followed_plan_produces_the_same_numbers_from_either_source(db_session):
    """**The guard on the whole item.** A meal cooked for the household
    and confirmed exactly as planned must read the same whether the
    number comes from the plan or the log.

    The plan counts a recipe's per-serving figure once, on the stated
    assumption that each member eats one serving. The log holds the
    absolute amount -- 2 servings for a household of 2 -- so it is
    divided by household size to land on that same per-person footing.
    If either half of that were wrong, this test reports double or half.
    """
    _prefs(db_session, household_size=2)
    plan, recipe = _plan(db_session, nutrition={"calories": 500.0}, servings=2, days=(0, 1))

    planned = food_log_service.build_intake_summary(db_session, plan)
    planned_monday = next(d for d in planned["days"] if d["day_of_week"] == 0)

    _log(db_session, plan, 0, recipe=recipe, servings=2, nutrition={"calories": 1000.0})
    logged = food_log_service.build_intake_summary(db_session, plan)
    logged_monday = next(d for d in logged["days"] if d["day_of_week"] == 0)

    assert planned_monday["source"] == "planned"
    assert logged_monday["source"] == "logged"
    assert logged_monday["totals"]["calories"] == planned_monday["totals"]["calories"] == 500.0


def test_eating_more_than_planned_shows_up_as_more(db_session):
    """The other half of the same guard: the division must not flatten a
    real difference. Four servings eaten in a household of two is two
    servings each, which is twice the planned one."""
    _prefs(db_session, household_size=2)
    plan, recipe = _plan(db_session, nutrition={"calories": 500.0}, servings=2, days=(0,))
    _log(db_session, plan, 0, recipe=recipe, servings=4, nutrition={"calories": 2000.0})

    monday = food_log_service.build_intake_summary(db_session, plan)["days"][0]

    assert monday["totals"]["calories"] == 1000.0


def test_household_size_of_one_divides_by_one(db_session):
    _prefs(db_session, household_size=1)
    plan, recipe = _plan(db_session, nutrition={"calories": 500.0}, servings=1, days=(0,))
    _log(db_session, plan, 0, recipe=recipe, servings=1, nutrition={"calories": 500.0})

    assert food_log_service.build_intake_summary(db_session, plan)["days"][0]["totals"]["calories"] == 500.0


# --- Unquantified meals are reported, not zeroed -------------------------


def test_a_logged_day_reports_how_many_of_its_meals_had_no_numbers(db_session):
    _prefs(db_session)
    plan, recipe = _plan(db_session, days=(0,))
    _log(db_session, plan, 0, recipe=recipe, servings=2, nutrition={"calories": 1000.0})
    _log(db_session, plan, 0, description="Ate at my sister's")

    monday = food_log_service.build_intake_summary(db_session, plan)["days"][0]

    assert monday["entry_count"] == 2
    assert monday["contributing_entry_count"] == 1
    assert monday["unquantified_entries"] == 1
    assert monday["totals"]["calories"] == 500.0, "the known meal still counts; the unknown one is not a zero"


def test_a_day_of_only_unquantified_meals_is_still_a_logged_day(db_session):
    """It would be tempting to fall back to the plan here, since there are
    no numbers. That would be wrong: the household ate something other
    than the plan, and showing the plan's totals would assert a meal that
    did not happen. Zero totals plus a count of two is the honest answer."""
    _prefs(db_session)
    plan, _ = _plan(db_session, days=(0,))
    _log(db_session, plan, 0, description="Takeaway")
    _log(db_session, plan, 0, description="Cereal")

    monday = food_log_service.build_intake_summary(db_session, plan)["days"][0]

    assert monday["source"] == "logged"
    assert monday["unquantified_entries"] == 2
    assert monday["totals"] == {}


def test_a_days_provenance_is_its_weakest_contributing_meal(db_session):
    _prefs(db_session)
    plan, recipe = _plan(db_session, days=(0,))
    _log(db_session, plan, 0, recipe=recipe, nutrition={"calories": 400.0}, provenance="computed")
    _log(db_session, plan, 0, recipe=recipe, nutrition={"calories": 400.0}, provenance="ai_estimated")

    assert food_log_service.build_intake_summary(db_session, plan)["days"][0]["nutrition_provenance"] == "ai_estimated"


# --- Timezone ------------------------------------------------------------


def test_the_plan_week_window_is_the_households_week_not_utcs(db_session):
    """A meal eaten at 8pm Central on the Sunday of the plan's week is
    stored as 01:00Z on the Monday AFTER it. Queried in UTC it falls
    outside the plan week entirely and the day silently reverts to the
    plan."""
    _prefs(db_session)
    plan, _recipe = _plan(db_session, days=(6,))
    sunday_night_central = datetime(2026, 8, 24, 1, 0, tzinfo=timezone.utc)  # 8pm Sun 23rd, UTC-5
    db_session.add(
        FoodLogEntry(
            eaten_at=sunday_night_central,
            meal_type="dinner",
            source="manual",
            description="Late Sunday dinner",
            servings=2,
            nutrition={"calories": 900.0},
            nutrition_provenance="computed",
        )
    )
    db_session.commit()

    in_utc = food_log_service.build_intake_summary(db_session, plan)
    in_central = food_log_service.build_intake_summary(db_session, plan, tz_offset_minutes=-300)

    assert [d["source"] for d in in_utc["days"]] == ["planned"], "guard on the premise"
    assert [d["source"] for d in in_central["days"]] == ["logged"]
    assert in_central["days"][0]["totals"]["calories"] == 450.0


# --- Diet quality reads the same week ------------------------------------


def test_the_score_is_labelled_by_where_it_came_from(db_session):
    from app.routers.meal_plan import get_meal_plan_diet_quality_score

    _prefs(db_session)
    plan, recipe = _plan(db_session, days=(0, 1))

    assert get_meal_plan_diet_quality_score(plan_id=plan.id, tz_offset_minutes=0, db=db_session)["source"] == "planned"

    _log(db_session, plan, 0, recipe=recipe, servings=2, nutrition={"calories": 1000.0})
    assert get_meal_plan_diet_quality_score(plan_id=plan.id, tz_offset_minutes=0, db=db_session)["source"] == "mixed"

    _log(db_session, plan, 1, recipe=recipe, servings=2, nutrition={"calories": 1000.0})
    assert get_meal_plan_diet_quality_score(plan_id=plan.id, tz_offset_minutes=0, db=db_session)["source"] == "logged"


def test_a_logged_meal_with_no_recipe_is_reported_as_unscorable(db_session):
    """It was eaten and it cannot be scored. Dropping it silently would
    make the score describe only the part of the week that happened to be
    cookable from a saved recipe."""
    from app.routers.meal_plan import get_meal_plan_diet_quality_score

    _prefs(db_session)
    plan, recipe = _plan(db_session, days=(0,))
    _log(db_session, plan, 0, recipe=recipe, servings=2, nutrition={"calories": 1000.0})
    _log(db_session, plan, 0, description="Ate at my sister's")

    result = get_meal_plan_diet_quality_score(plan_id=plan.id, tz_offset_minutes=0, db=db_session)

    assert result["unscorable_entries"] == 1


def test_a_logged_day_replaces_that_days_planned_meals_in_the_score(db_session):
    """Not adds to. Scoring both would count the week twice over and let
    a plan the household ignored keep improving their score."""
    _prefs(db_session)
    plan, recipe = _plan(db_session, days=(0, 1))
    _log(db_session, plan, 0, recipe=recipe, servings=2, nutrition={"calories": 1000.0})

    contributions, _unscorable, logged_days = food_log_service.diet_quality_contributions(db_session, plan)

    assert logged_days == 1
    assert len(contributions) == 2, "one logged meal for Monday, one planned entry for Tuesday -- not three"


# --- The defect this work uncovered --------------------------------------


def test_the_same_food_scores_the_same_whether_written_for_one_or_four(db_session):
    """**A pre-existing bug in the diet-quality scorer, found while
    splitting it for B17.2 and fixed in the same pass.**

    `compute_ingredient_grams` returns the grams in the WHOLE recipe as
    written. Every nutrition figure the scorer sums is PER SERVING. The
    two were then divided by each other -- every adequacy component is
    grams per 1,000 kcal -- so each food-group density came out inflated
    by that recipe's serving count.

    These two recipes are the same food: identical per-serving nutrition,
    ingredient quantities scaled with the serving count. They must score
    identically. Before the fix the four-serving version scored four
    times as fruit-rich, which pinned the adequacy components at maximum
    for essentially every real plan -- which is why nothing ever looked
    wrong on screen.
    """
    # Gram amounts kept deliberately SMALL. HEI components are capped, and
    # a normal portion of fruit is far past the Total Fruits maximum at
    # 200 kcal -- both sides would score full marks and this test would
    # pass without exercising anything. A control run confirmed exactly
    # that with 100g: these amounts sit inside the linear part of the
    # scale, where the inflation actually shows.
    def build(default_servings, gram_multiplier):
        recipe = Recipe(
            title=f"Fruit Bowl x{default_servings}",
            default_servings=default_servings,
            nutrition={"calories": 200.0, "fat_g": 1.0, "saturated_fat_g": 0.2, "sodium_mg": 10.0},
        )
        recipe.ingredients = [
            RecipeIngredient(ingredient_name="apple", quantity=8.0 * gram_multiplier, unit="g"),
            RecipeIngredient(ingredient_name="spinach", quantity=3.0 * gram_multiplier, unit="g"),
        ]
        return recipe

    one_serving = diet_quality_service.score_contributions([(build(1, 1), 1.0)])
    four_servings = diet_quality_service.score_contributions([(build(4, 4), 1.0)])

    by_key = lambda r: {c["key"]: c["points"] for c in r["components"]}  # noqa: E731
    assert by_key(one_serving) == by_key(four_servings)
    assert one_serving["score"]["points"] == four_servings["score"]["points"]


def test_serving_weight_changes_the_balance_between_meals_not_the_overall_scale(db_session):
    """Every HEI component is a density, so scaling everything by the same
    factor cancels. Weighting ONE meal heavier is what actually shifts the
    week, and that is the property that makes logged servings worth
    reading at all."""
    # Deliberately TINY vegetable quantities. HEI components are capped,
    # and 100g of spinach per 200 kcal is far past the Greens & Beans
    # maximum -- both sides would score full marks and the test would pass
    # trivially while proving nothing. These amounts sit inside the linear
    # part of the scale, where a change in balance can actually show.
    def recipe(name, ingredient, grams):
        r = Recipe(title=name, default_servings=1, nutrition={"calories": 200.0, "fat_g": 2.0, "sodium_mg": 20.0})
        r.ingredients = [RecipeIngredient(ingredient_name=ingredient, quantity=grams, unit="g")]
        return r

    greens = recipe("Greens", "spinach", 2.0)
    grains = recipe("White Rice", "white rice", 100.0)

    even = diet_quality_service.score_contributions([(greens, 1.0), (grains, 1.0)])
    doubled = diet_quality_service.score_contributions([(greens, 2.0), (grains, 2.0)])
    greens_heavy = diet_quality_service.score_contributions([(greens, 3.0), (grains, 1.0)])

    assert even["score"]["points"] == doubled["score"]["points"], "uniform scaling must cancel"
    assert greens_heavy["score"]["points"] > even["score"]["points"]
