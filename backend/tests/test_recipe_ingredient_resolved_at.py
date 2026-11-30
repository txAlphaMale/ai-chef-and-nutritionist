"""resolved_at must reach the API: it was set by the resolution pipeline but
dropped by routers/recipes.py::_to_read, the third time that hand-built dict
has lost a field."""

from __future__ import annotations

from app.models import Recipe, RecipeIngredient
from app.models.base import utc_now
from app.routers import recipes as recipes_router


def test_resolved_at_is_serialized_on_the_recipe_detail(db_session):
    stamp = utc_now()
    r = Recipe(title="Soup", default_servings=2, instructions=[], source="manual")
    r.ingredients = [
        RecipeIngredient(ingredient_name="carrot", quantity=2, unit="each", resolved_at=stamp, resolution_source="usda"),
        RecipeIngredient(ingredient_name="salt", quantity=1, unit="tsp"),
    ]
    db_session.add(r)
    db_session.commit()
    read = recipes_router.get_recipe(r.id, db=db_session)
    by_name = {i.ingredient_name: i for i in read.ingredients}
    assert by_name["carrot"].resolved_at is not None
    assert by_name["salt"].resolved_at is None, "never attempted stays None"
