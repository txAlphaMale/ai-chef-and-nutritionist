"""Capstone review 2026-08-16, backlog B24.5 -- the meal-plan recipe catalog.

`build_recipe_catalog_summary` sent the first 40 recipes by staple/rating
and said nothing about the rest. That is the same defect the chat catalog
had until earlier the same day, with one extra problem on top: the recipes
most worth surfacing to a PLANNER are the ones that use the food about to
go off, and "uses the spinach that expires Thursday" is uncorrelated with
"is a staple". So a household with a few hundred imported recipes got a
week planned as though it owned forty, chosen on the wrong axis, with the
model unable to tell that the list was a fraction.

As with B24.1, the tests that matter are the ones written to FAIL against
the previous behaviour.
"""

from datetime import date, timedelta

from app.models import FoodLogEntry, HouseholdPreferences, InventoryItem, MealTag, Recipe, RecipeIngredient
from app.models.base import utc_now
from app.services import meal_plan_service


def _recipe(db, title, ingredients=(), tags=(), *, is_staple=False, rating=None):
    recipe = Recipe(title=title, default_servings=2, is_staple=is_staple, rating=rating)
    db.add(recipe)
    db.flush()
    for name in ingredients:
        db.add(RecipeIngredient(recipe_id=recipe.id, ingredient_name=name))
    for tag_name in tags:
        tag = db.query(MealTag).filter_by(name=tag_name).first() or MealTag(name=tag_name)
        db.add(tag)
        db.flush()
        recipe.tags.append(tag)
    db.commit()
    return recipe


def _fill_catalog(db, count, prefix="Filler"):
    """Staples, so they dominate the staple/rating head and crowd out
    anything that is not one."""
    for i in range(count):
        _recipe(db, f"{prefix} {i:03d}", ["water"], is_staple=True)


# --- The synthetic retrieval query ---------------------------------------


def test_the_query_is_built_from_expiring_food_and_slot_guidance():
    query = meal_plan_service.build_catalog_retrieval_query(
        [{"name": "baby spinach", "reasons": ["expires in 2 days"]}, {"name": "rotisserie chicken"}],
        [{"day_of_week": 0, "meal_type": "dinner", "tags": ["quick"], "notes": "something with rice"}],
    )

    assert "baby spinach" in query
    assert "rotisserie chicken" in query
    assert "quick" in query
    assert "rice" in query


def test_the_query_is_empty_when_there_is_nothing_to_steer_on():
    """No expiring food and no guidance means retrieval should not run at
    all -- pulling in arbitrary recipes would be worse than the head alone."""
    assert meal_plan_service.build_catalog_retrieval_query([], []).strip() == ""
    assert meal_plan_service.build_catalog_retrieval_query(None, None).strip() == ""


# --- What actually reaches the catalog ------------------------------------


def test_a_recipe_using_the_expiring_food_reaches_the_catalog_past_the_head(db_session):
    """The defect, reproduced. 60 staples crowd the staple/rating head, so
    the spinach recipe cannot be in the first 40 by any ordering -- and it
    is the single most relevant recipe for this week."""
    _fill_catalog(db_session, 60)
    _recipe(db_session, "Zzz Spinach and Feta Pie", ["baby spinach", "feta", "eggs"])

    head_only = meal_plan_service.build_recipe_catalog_summary(db_session)
    assert "Zzz Spinach and Feta Pie" not in [r["title"] for r in head_only], (
        "guard on the premise: without retrieval this recipe must be absent, "
        "otherwise the test proves nothing"
    )

    with_retrieval = meal_plan_service.build_recipe_catalog_summary(
        db_session,
        priority_ingredients=[{"name": "baby spinach", "reasons": ["expires in 2 days"]}],
        slots=[],
    )

    assert "Zzz Spinach and Feta Pie" in [r["title"] for r in with_retrieval]


def test_slot_guidance_also_pulls_recipes_in(db_session):
    _fill_catalog(db_session, 45)
    _recipe(db_session, "Zzz Weeknight Ramen", ["noodles", "broth"], tags=["quick"])

    catalog = meal_plan_service.build_recipe_catalog_summary(
        db_session,
        priority_ingredients=[],
        slots=[{"day_of_week": 1, "meal_type": "dinner", "tags": [], "notes": "ramen would be good"}],
    )

    assert "Zzz Weeknight Ramen" in [r["title"] for r in catalog]


def test_the_head_is_still_there_and_still_leads(db_session):
    """Retrieval ADDS; it must not displace what the household actually
    cooks. A staple stays in the catalog whether or not it matches this
    week."""
    _recipe(db_session, "Aaa House Chili", ["beans", "beef"], is_staple=True, rating=5)
    _recipe(db_session, "Zzz Spinach Pie", ["baby spinach"])

    catalog = meal_plan_service.build_recipe_catalog_summary(
        db_session, priority_ingredients=[{"name": "baby spinach"}], slots=[]
    )
    titles = [r["title"] for r in catalog]

    assert titles[0] == "Aaa House Chili"
    assert "Zzz Spinach Pie" in titles


def test_a_retrieved_recipe_is_not_listed_twice(db_session):
    """A staple that also matches the week is in both halves and must
    appear once -- a duplicated id in the prompt is wasted context and
    invites the model to treat it as two options."""
    _recipe(db_session, "House Spinach Bake", ["baby spinach"], is_staple=True, rating=5)

    catalog = meal_plan_service.build_recipe_catalog_summary(
        db_session, priority_ingredients=[{"name": "baby spinach"}], slots=[]
    )

    ids = [r["id"] for r in catalog]
    assert len(ids) == len(set(ids))


def test_retrieval_does_not_run_without_a_query(db_session):
    # The head has to be FULL for this to mean anything -- with six recipes
    # total, everything lands in the head whether retrieval runs or not.
    _fill_catalog(db_session, meal_plan_service.CATALOG_HEAD_LIMIT + 5)
    _recipe(db_session, "Zzz Unrelated", ["quinoa"])

    catalog = meal_plan_service.build_recipe_catalog_summary(db_session, priority_ingredients=[], slots=[])

    assert "Zzz Unrelated" not in [r["title"] for r in catalog]


# --- Telling the model the list is partial --------------------------------


def test_the_prompt_says_the_catalog_is_partial_and_by_how_much(db_session):
    _fill_catalog(db_session, 80)
    context = meal_plan_service.gather_generation_context(
        db_session,
        household_size=None,
        meal_types=["dinner"],
        kitchen_profile_id=None,
        entry_guidance=[],
        notes=None,
    )

    prompt = meal_plan_service.build_generation_prompt(context)

    assert "PARTIAL" in prompt
    assert "of 80 saved recipes" in prompt


def test_the_prompt_stays_quiet_when_the_catalog_is_complete(db_session):
    _fill_catalog(db_session, 3)

    prompt = meal_plan_service.build_generation_prompt(
        meal_plan_service.gather_generation_context(
        db_session,
        household_size=None,
        meal_types=["dinner"],
        kitchen_profile_id=None,
        entry_guidance=[],
        notes=None,
    )
    )

    assert "PARTIAL" not in prompt


def test_the_generation_context_wires_the_weeks_own_signals_into_retrieval(db_session):
    """End-to-end through the real context builder, not the summary
    function directly -- the B24.1 lesson was that testing the helper
    proves nothing about whether the caller uses it."""
    db_session.add(HouseholdPreferences(household_size=2))
    db_session.add(
        InventoryItem(
            name="baby spinach",
            category="produce",
            quantity=1,
            expiration_date=date.today() + timedelta(days=2),
        )
    )
    db_session.commit()
    _fill_catalog(db_session, 50)
    _recipe(db_session, "Zzz Spinach and Feta Pie", ["baby spinach", "feta"])

    context = meal_plan_service.gather_generation_context(
        db_session,
        household_size=None,
        meal_types=["dinner"],
        kitchen_profile_id=None,
        entry_guidance=[],
        notes=None,
    )
    prompt = meal_plan_service.build_generation_prompt(context)

    assert context["recipe_catalog_total"] == 51
    assert "Zzz Spinach and Feta Pie" in prompt, (
        "the recipe that uses the food expiring this week has to reach the prompt, "
        "which is the entire premise of an inventory-aware planner"
    )


# --- 2026-09-13 finding: nothing told the model "you just cooked this" ------
#
# The catalog HEAD was always the same top-40 by staple/rating, in the
# same order, every week -- an active pull toward a small rotation, with
# nothing pulling back. These pin the negative signal: a recipe eaten
# recently (per the food log -- real intake, not just planned) has to
# reach the prompt with that fact attached, and a recipe that was only
# ever PLANNED (skipped, or never confirmed) must not count.


def _log_eaten(db, recipe, *, days_ago):
    db.add(
        FoodLogEntry(
            recipe_id=recipe.id,
            eaten_at=utc_now() - timedelta(days=days_ago),
            meal_type="dinner",
            source="manual",
            description=recipe.title,
            servings=2,
        )
    )
    db.commit()


def test_a_recently_eaten_recipe_is_marked_in_the_catalog(db_session):
    recipe = _recipe(db_session, "Chicken Stir Fry", ["chicken"], is_staple=True)
    _log_eaten(db_session, recipe, days_ago=3)

    catalog = meal_plan_service.build_recipe_catalog_summary(db_session)
    row = next(r for r in catalog if r["id"] == recipe.id)
    assert row["days_since_eaten"] == 3

    prompt = meal_plan_service._format_recipe_catalog(catalog)
    assert "eaten 3d ago" in prompt


def test_a_recipe_eaten_outside_the_window_is_not_marked(db_session):
    recipe = _recipe(db_session, "Old Favorite", ["rice"], is_staple=True)
    _log_eaten(db_session, recipe, days_ago=meal_plan_service.RECENTLY_USED_WINDOW_DAYS + 5)

    catalog = meal_plan_service.build_recipe_catalog_summary(db_session)
    row = next(r for r in catalog if r["id"] == recipe.id)
    assert "days_since_eaten" not in row


def test_a_recipe_only_ever_planned_never_eaten_is_not_marked(db_session):
    """A skipped or never-confirmed plan entry never wrote a food-log row
    at all -- get_recently_used_recipe_ids reads the log, not the plan,
    specifically so an unconfirmed/skipped meal (which never happened)
    can't count against variety."""
    recipe = _recipe(db_session, "Never Actually Cooked", ["beans"], is_staple=True)

    catalog = meal_plan_service.build_recipe_catalog_summary(db_session)
    row = next(r for r in catalog if r["id"] == recipe.id)
    assert "days_since_eaten" not in row


def test_the_fixed_instruction_names_the_window_and_asks_for_variety():
    """Not just data on the rows -- the model needs to be told what to do
    with it, the same way dietary_pattern_section and prep_day_section
    are explicit instructions rather than passive context."""
    prompt = meal_plan_service.MEAL_PLAN_PROMPT_TEMPLATE
    assert "{recently_used_window_days}" in prompt
    assert "avoid using a recipe" in prompt


def test_a_recently_eaten_recipe_reaches_the_built_prompt_with_its_recency(db_session):
    """End to end through the real context builder and build_generation_
    prompt, not the formatting helper directly -- the B24.1 lesson that
    testing a helper proves nothing about whether the caller uses it."""
    db_session.add(HouseholdPreferences(household_size=2))
    db_session.commit()
    recipe = _recipe(db_session, "Weeknight Pasta", ["pasta"], is_staple=True)
    _log_eaten(db_session, recipe, days_ago=1)

    context = meal_plan_service.gather_generation_context(
        db_session,
        household_size=None,
        meal_types=["dinner"],
        kitchen_profile_id=None,
        entry_guidance=[],
        notes=None,
    )
    prompt = meal_plan_service.build_generation_prompt(context)
    assert "Weeknight Pasta" in prompt
    assert "eaten 1d ago" in prompt
    assert str(meal_plan_service.RECENTLY_USED_WINDOW_DAYS) in prompt


def test_recently_used_recipe_ids_takes_the_most_recent_of_several_log_rows(db_session):
    recipe = _recipe(db_session, "Repeated Dish", ["egg"], is_staple=True)
    _log_eaten(db_session, recipe, days_ago=8)
    _log_eaten(db_session, recipe, days_ago=2)

    recently_used = meal_plan_service.get_recently_used_recipe_ids(db_session)
    assert (utc_now() - recently_used[recipe.id]).days == 2


# --- 2026-09-13 finding: "quick preparations preferred" was never data ------
#
# The catalog row sent to the model dropped prep/cook time entirely, so
# a model told to favor a fast recipe had no way to tell one from a slow
# one even if it wanted to. And the household's own top stated
# constraint had no structured field anywhere -- it only ever reached
# generation as whatever `goals` happened to say, if anything.


def test_catalog_row_carries_prep_and_cook_time(db_session):
    recipe = Recipe(title="Fast Tacos", default_servings=2, prep_time_minutes=10, cook_time_minutes=15)
    db_session.add(recipe)
    db_session.commit()

    catalog = meal_plan_service.build_recipe_catalog_summary(db_session)
    row = next(r for r in catalog if r["id"] == recipe.id)
    assert row["prep_time_minutes"] == 10
    assert row["cook_time_minutes"] == 15
    assert "~25 min total" in meal_plan_service._format_recipe_catalog(catalog)


def test_catalog_row_with_no_recorded_time_renders_as_unknown(db_session):
    recipe = Recipe(title="Mystery Timing Dish", default_servings=2)
    db_session.add(recipe)
    db_session.commit()

    catalog = meal_plan_service.build_recipe_catalog_summary(db_session)
    assert "time unknown" in meal_plan_service._format_recipe_catalog(catalog)


def test_no_max_prep_time_line_when_household_has_not_set_one():
    assert meal_plan_service._format_max_prep_time_line(None) == ""


def test_max_prep_time_reaches_the_built_prompt(db_session):
    """End to end through gather_generation_context and build_generation_
    prompt, not the formatting helper alone -- same B24.1 lesson as the
    recency test above."""
    db_session.add(HouseholdPreferences(household_size=2, max_prep_time_minutes=30))
    db_session.commit()

    context = meal_plan_service.gather_generation_context(
        db_session,
        household_size=None,
        meal_types=["dinner"],
        kitchen_profile_id=None,
        entry_guidance=[],
        notes=None,
    )
    prompt = meal_plan_service.build_generation_prompt(context)
    assert "no more than 30 minutes" in prompt
