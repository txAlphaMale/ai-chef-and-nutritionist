"""2026-09-13 finding: confirming a meal plan entry was a true dead end --
it deducts inventory and (B17.1) auto-writes a food-log row, with no
in-app way back. A misclick in a dense per-day grid permanently committed
both. `POST /{plan_id}/entries/{entry_id}/unconfirm` reverses exactly what
confirm actually did, using the precise per-item delta confirm recorded
(MealPlanEntry.confirmed_deductions) -- not the nominal recipe quantity,
which would over-restore an item that didn't have enough on hand to begin
with (deduct_item floors quantity at 0)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from app.models import FoodLogEntry, InventoryItem, MealPlan, MealPlanEntry, Recipe, RecipeIngredient
from app.routers.meal_plan import confirm_meal_plan_entry, unconfirm_meal_plan_entry


def _recipe_with_ingredients(db, *, servings=2):
    recipe = Recipe(title="Flour Pancakes", default_servings=servings)
    db.add(recipe)
    db.flush()
    db.add(RecipeIngredient(recipe_id=recipe.id, ingredient_name="flour", quantity=2, unit="cup"))
    db.commit()
    db.refresh(recipe)
    return recipe


def _plan_entry(db, recipe, *, servings=2):
    plan = MealPlan(week_start_date=datetime.now(timezone.utc).date(), status="active")
    db.add(plan)
    db.commit()
    entry = MealPlanEntry(meal_plan_id=plan.id, day_of_week=0, meal_type="dinner", recipe_id=recipe.id, servings=servings)
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry


def test_unconfirm_restores_the_actual_deducted_amount(db_session):
    recipe = _recipe_with_ingredients(db_session)
    item = InventoryItem(name="flour", category="pantry", quantity=10.0, unit="cup")
    db_session.add(item)
    db_session.commit()

    entry = _plan_entry(db_session, recipe)
    confirm_meal_plan_entry(plan_id=entry.meal_plan_id, entry_id=entry.id, payload=None, db=db_session)
    db_session.refresh(item)
    assert item.quantity == 8.0  # 10 - 2 cups

    unconfirm_meal_plan_entry(plan_id=entry.meal_plan_id, entry_id=entry.id, db=db_session)
    db_session.refresh(item)
    db_session.refresh(entry)
    assert item.quantity == 10.0
    assert entry.is_confirmed is False
    assert entry.confirmed_deductions == []


def test_unconfirm_restores_only_the_real_delta_not_the_nominal_quantity(db_session):
    """The recipe wants 2 cups; the item only has 1 on hand, so
    deduct_item floors at 0 and the real delta is 1, not 2. Unconfirm must
    add back 1, not 2 -- adding back the nominal amount would leave the
    household with MORE flour than they had before confirming at all."""
    recipe = _recipe_with_ingredients(db_session)
    item = InventoryItem(name="flour", category="pantry", quantity=1.0, unit="cup")
    db_session.add(item)
    db_session.commit()

    entry = _plan_entry(db_session, recipe)
    confirm_meal_plan_entry(plan_id=entry.meal_plan_id, entry_id=entry.id, payload=None, db=db_session)
    db_session.refresh(item)
    assert item.quantity == 0.0

    unconfirm_meal_plan_entry(plan_id=entry.meal_plan_id, entry_id=entry.id, db=db_session)
    db_session.refresh(item)
    assert item.quantity == 1.0


def test_unconfirm_deletes_the_auto_created_food_log_row(db_session):
    recipe = _recipe_with_ingredients(db_session)
    db_session.add(InventoryItem(name="flour", category="pantry", quantity=10.0, unit="cup"))
    db_session.commit()

    entry = _plan_entry(db_session, recipe)
    confirm_meal_plan_entry(plan_id=entry.meal_plan_id, entry_id=entry.id, payload=None, db=db_session)
    assert db_session.query(FoodLogEntry).filter_by(meal_plan_entry_id=entry.id).count() == 1

    unconfirm_meal_plan_entry(plan_id=entry.meal_plan_id, entry_id=entry.id, db=db_session)
    assert db_session.query(FoodLogEntry).filter_by(meal_plan_entry_id=entry.id).count() == 0


def test_unconfirm_allows_reconfirming_afterward(db_session):
    recipe = _recipe_with_ingredients(db_session)
    item = InventoryItem(name="flour", category="pantry", quantity=10.0, unit="cup")
    db_session.add(item)
    db_session.commit()

    entry = _plan_entry(db_session, recipe)
    confirm_meal_plan_entry(plan_id=entry.meal_plan_id, entry_id=entry.id, payload=None, db=db_session)
    unconfirm_meal_plan_entry(plan_id=entry.meal_plan_id, entry_id=entry.id, db=db_session)

    result = confirm_meal_plan_entry(plan_id=entry.meal_plan_id, entry_id=entry.id, payload=None, db=db_session)
    assert result.is_confirmed is True
    db_session.refresh(item)
    assert item.quantity == 8.0
    assert db_session.query(FoodLogEntry).filter_by(meal_plan_entry_id=entry.id).count() == 1


def test_unconfirm_a_never_confirmed_entry_errors(db_session):
    recipe = _recipe_with_ingredients(db_session)
    entry = _plan_entry(db_session, recipe)
    with pytest.raises(HTTPException) as exc:
        unconfirm_meal_plan_entry(plan_id=entry.meal_plan_id, entry_id=entry.id, db=db_session)
    assert exc.value.status_code == 400


def test_unconfirm_reports_an_inventory_row_deleted_since_confirm(db_session):
    recipe = _recipe_with_ingredients(db_session)
    item = InventoryItem(name="flour", category="pantry", quantity=10.0, unit="cup")
    db_session.add(item)
    db_session.commit()

    entry = _plan_entry(db_session, recipe)
    confirm_meal_plan_entry(plan_id=entry.meal_plan_id, entry_id=entry.id, payload=None, db=db_session)
    db_session.delete(item)
    db_session.commit()

    result = unconfirm_meal_plan_entry(plan_id=entry.meal_plan_id, entry_id=entry.id, db=db_session)
    assert len(result.unconfirm_notes) == 1
    assert result.is_confirmed is False
