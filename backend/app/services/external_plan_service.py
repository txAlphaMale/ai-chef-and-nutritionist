"""Import a meal plan written by another assistant (e.g. Gemini) -- no AI call.

Chef hands the household a prompt (gemini_brief_service) that asks the other
assistant to answer in a fixed JSON shape. This module reads that shape
DETERMINISTICALLY and returns the same preview a generated plan produces, so
it goes through the same review screen, the same allergen check and the same
confirm endpoint as everything else: preview first, nothing saved here.

The shape ("chef_plan" version 1):

    {"chef_plan": 1, "week_start": "2026-12-07",
     "entries": [{"day": "Monday", "meal": "dinner", "title": "...",
                  "servings": 2, "notes": "...",
                  "per_person": [{"member": "Michelle", "adjustment": "..."}],
                  "ingredients": [{"name": "ground beef", "quantity": 1.5, "unit": "lb"}],
                  "instructions": ["..."], "tags": ["quick"]}]}

Each title is matched to an existing catalog recipe (exact after
normalisation, else a single close match); otherwise, if ingredients were
given, it becomes a proposed NEW recipe, and if not, the slot is left empty
with the title kept in its notes. Nothing the other assistant claims is
trusted: tags saying "gluten-free" and similar absence claims are stripped
by recipe_service.coerce_recipe_fields exactly as for any model-sourced
recipe, and every ingredient list is run through the household allergen check.
"""

from __future__ import annotations

import re
from datetime import date

from sqlalchemy.orm import Session

from app.models import Recipe
from app.services import dietary_pattern_service, meal_plan_service, recipe_service

DAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_MEAL_ALIASES = {
    "breakfast": "breakfast", "morning": "breakfast", "smoothie": "breakfast",
    "lunch": "lunch", "midday": "lunch", "main": "lunch", "main meal": "lunch",
    "dinner": "dinner", "supper": "dinner", "evening": "dinner", "light dinner": "dinner",
    "snack": "snack", "snacks": "snack",
}
MAX_ENTRIES = 60


class ImportFormatError(ValueError):
    """The text is not a usable chef_plan (message is shown to the user)."""


def _norm(title: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).split())


def _tokens(title: str) -> set[str]:
    return {t for t in _norm(title).split() if len(t) > 2}


def match_recipe(title: str, catalog: list[tuple[int, str]]) -> int | None:
    """Catalog recipe id for a title: exact normalised match, else the ONLY
    recipe whose word overlap is >= 0.8 (Jaccard). Ambiguity returns None --
    guessing between two recipes would silently plan the wrong meal."""
    want = _norm(title)
    if not want:
        return None
    exact = [rid for rid, t in catalog if _norm(t) == want]
    if len(exact) == 1:
        return exact[0]
    if exact:
        return None
    wt = _tokens(title)
    if not wt:
        return None
    close = []
    for rid, t in catalog:
        ct = _tokens(t)
        if ct and len(wt & ct) / len(wt | ct) >= 0.8:
            close.append(rid)
    return close[0] if len(close) == 1 else None


def _day_index(value) -> int | None:
    if isinstance(value, int) and 0 <= value <= 6:
        return value
    text = str(value or "").strip().lower()
    if text.isdigit() and 0 <= int(text) <= 6:
        return int(text)
    for i, name in enumerate(DAY_NAMES):
        if text == name or (len(text) >= 3 and name.startswith(text[:3]) and text[:3] == name[:3]):
            return i
    return None


def _meal_type(value) -> str | None:
    text = str(value or "dinner").strip().lower()
    return _MEAL_ALIASES.get(text) or (text if text in meal_plan_service.MEAL_TYPE_VALUES else None)


def _ingredients(raw) -> list[dict]:
    out = []
    for i in raw if isinstance(raw, list) else []:
        if not isinstance(i, dict):
            continue
        name = str(i.get("name") or i.get("ingredient_name") or "").strip()
        if not name:
            continue
        qty = i.get("quantity")
        try:
            qty = float(qty) if qty is not None and str(qty).strip() != "" else None
        except (TypeError, ValueError):
            qty = None
        out.append({"ingredient_name": name, "quantity": qty, "unit": (str(i.get("unit")).strip() or None) if i.get("unit") else None,
                    "prep_note": (str(i.get("prep_note")).strip() or None) if i.get("prep_note") else None})
    return out


def parse_external_plan(db: Session, text: str, week_start: date | None = None) -> tuple[list[dict], date | None, list[str]]:
    """(entries, week_start, warnings). Entries match meal_plan_service's
    parse_meal_plan_response shape."""
    data = recipe_service._extract_json_object(text or "")
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        raise ImportFormatError(
            "Could not find a plan in that text. Paste the JSON the other assistant returned "
            "(it should contain an \"entries\" list); use \"Copy household brief\" to get the exact format."
        )
    raw_entries = data["entries"][:MAX_ENTRIES]
    warnings: list[str] = []
    if len(data["entries"]) > MAX_ENTRIES:
        warnings.append(f"Only the first {MAX_ENTRIES} entries were read.")

    ws = week_start
    if ws is None and data.get("week_start"):
        try:
            ws = date.fromisoformat(str(data["week_start"])[:10])
        except ValueError:
            warnings.append("The plan's week_start was not a valid date; choose the week below.")

    catalog = [(r.id, r.title) for r in db.query(Recipe.id, Recipe.title).all()]
    entries, seen = [], set()
    for n, e in enumerate(raw_entries, 1):
        if not isinstance(e, dict):
            continue
        day = _day_index(e.get("day", e.get("day_of_week")))
        meal = _meal_type(e.get("meal", e.get("meal_type")))
        title = str(e.get("title") or e.get("recipe") or "").strip()
        if day is None:
            warnings.append(f"Entry {n} ({title or 'untitled'}): unrecognised day \"{e.get('day')}\" -- skipped.")
            continue
        if meal is None:
            warnings.append(f"Entry {n} ({title or 'untitled'}): unrecognised meal \"{e.get('meal')}\" -- skipped.")
            continue
        if (day, meal) in seen:
            warnings.append(f"{DAY_NAMES[day].title()} {meal} appears more than once; only the first was kept.")
            continue
        seen.add((day, meal))

        try:
            servings = int(e.get("servings") or 2)
        except (TypeError, ValueError):
            servings = 2
        notes = str(e.get("notes") or "").strip() or None
        notes = dietary_pattern_service.fold_person_variants(notes, e.get("per_person", e.get("person_variants")))

        recipe_id = match_recipe(title, catalog) if title else None
        new_recipe = None
        ings = _ingredients(e.get("ingredients"))
        if recipe_id is None and title and ings:
            instructions = [str(s).strip() for s in e.get("instructions") or [] if str(s).strip()] if isinstance(e.get("instructions"), list) else []
            new_recipe = recipe_service.coerce_recipe_fields(
                {
                    "title": title,
                    "description": None,
                    "default_servings": max(servings, 1),
                    "instructions": instructions,
                    "ingredients": ings,
                    "tags": [str(t).strip().lower() for t in e.get("tags") or [] if str(t).strip()] if isinstance(e.get("tags"), list) else [],
                    "tips": [],
                }
            )
        elif recipe_id is None and title:
            notes = f"{title} | {notes}" if notes else title
            warnings.append(f"{DAY_NAMES[day].title()} {meal}: \"{title}\" is not in your recipes and no ingredients were given -- "
                            "the title is kept in the notes; pick a recipe or add one.")
        entries.append(
            {
                "day_of_week": day, "meal_type": meal, "recipe_id": recipe_id, "new_recipe": new_recipe,
                "servings": max(servings, 1), "requested_tags": [], "is_indulgence": False, "notes": notes,
                "leftover_of_day_of_week": None, "leftover_of_meal_type": None,
            }
        )
    if not entries:
        raise ImportFormatError("That plan has no usable entries.")
    entries.sort(key=lambda x: (x["day_of_week"], x["meal_type"]))
    return entries, ws, warnings
