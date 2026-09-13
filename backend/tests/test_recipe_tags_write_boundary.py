"""2026-09-13 finding: the absence-claim gate (recipe_service.
split_absence_claim_tags) only ran inside the AI-response parsers
(parse_recipe_response, meal_plan_service's new_recipe path) -- never at
the endpoints that actually persist a recipe's tags. That worked only
because every existing frontend flow happens to route a model/import
response through a parser before it ever reaches POST /api/recipes or
PATCH /api/recipes/{id} -- a convention those endpoints have no way to
verify. These tests hit the write endpoints directly (same
call-the-router-function-with-a-real-db_session pattern as
test_recipe_folder_import_confirm.py) with an absence-claim tag that
never went through a parser, proving the gate now holds at the boundary
itself, keyed on the recipe's own declared `source` -- not on which
caller happened to filter it first."""

from __future__ import annotations

from app.models import Recipe
from app.routers.recipes import confirm_folder_import, create_recipe, update_recipe
from app.schemas.recipe import RecipeCreate, RecipeFolderImportConfirmRequest, RecipeUpdate
from app.services import recipe_service

# --- recipe_service.filter_tags_for_source (pure function) -----------------


def test_filter_tags_for_source_passes_manual_through_unchanged():
    tags = ["gluten_free", "dinner"]
    assert recipe_service.filter_tags_for_source(tags, "manual") == tags


def test_filter_tags_for_source_strips_absence_claims_for_non_manual_source():
    result = recipe_service.filter_tags_for_source(["gluten_free", "dinner"], "import_url")
    assert result == ["dinner"]


# --- POST /api/recipes (create_recipe) --------------------------------------


def test_create_recipe_manual_source_keeps_absence_claim_tag(db_session):
    payload = RecipeCreate(
        title="Household's Own GF Bread",
        source="manual",
        ingredients=[{"ingredient_name": "gluten-free flour", "quantity": 2, "unit": "cup"}],
        tags=["gluten_free"],
    )
    recipe = create_recipe(payload, db_session)
    assert recipe.tags == ["gluten_free"]


def test_create_recipe_import_source_strips_absence_claim_tag_even_unfiltered(db_session):
    # Simulates a bug/future caller that echoes a model's raw tag list
    # straight to the create endpoint without going through
    # coerce_recipe_fields first -- the endpoint itself must still catch it.
    payload = RecipeCreate(
        title="Suspicious Import",
        source="import_text",
        ingredients=[{"ingredient_name": "flour", "quantity": 2, "unit": "cup"}],
        tags=["gluten_free", "dinner"],
    )
    recipe = create_recipe(payload, db_session)
    assert recipe.tags == ["dinner"]


# --- PATCH /api/recipes/{id} (update_recipe) --------------------------------


def test_update_recipe_gates_on_the_recipes_own_persisted_source(db_session):
    existing = Recipe(title="Imported Soup", source="import_url", default_servings=4)
    db_session.add(existing)
    db_session.commit()

    result = update_recipe(existing.id, RecipeUpdate(tags=["gluten_free", "soup"]), db_session)
    assert result.tags == ["soup"]


def test_update_recipe_manual_recipe_keeps_absence_claim_tag(db_session):
    existing = Recipe(title="My Own Soup", source="manual", default_servings=4)
    db_session.add(existing)
    db_session.commit()

    result = update_recipe(existing.id, RecipeUpdate(tags=["gluten_free", "soup"]), db_session)
    assert set(result.tags) == {"gluten_free", "soup"}


# --- POST /api/recipes/import-folder/confirm --------------------------------


def test_confirm_folder_import_strips_absence_claim_tags(db_session):
    payload = RecipeFolderImportConfirmRequest(
        recipes=[
            RecipeCreate(
                title="Scanned Recipe",
                source="import_file",
                ingredients=[{"ingredient_name": "flour", "quantity": 1, "unit": "cup"}],
                tags=["gluten_free", "baking"],
            )
        ]
    )
    result = confirm_folder_import(payload, db_session)
    assert result[0].tags == ["baking"]
