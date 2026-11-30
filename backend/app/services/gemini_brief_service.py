"""A plain-text "household brief" to paste into another assistant (Gemini,
ChatGPT, ...) so its meal ideas start from this household's real situation,
plus the exact reply format Chef can import back.

Nothing is sent anywhere: this only builds text for the user to copy. What it
includes is therefore the whole privacy story, and it is deliberately narrow:

- Restrictions come FIRST and are worded as hard rules. The cheat sheet that
  prompted this feature never mentioned gluten at all.
- Pantry: item names and expiring dates only. No prices, no barcodes, no
  purchase history.
- Health: NOT included by default. When asked for, only WHICH tests are
  outside their typical range and in which direction -- never a value or a
  date -- because the numbers leaving this app should be an explicit choice.
- Never claims a food is safe. It states the rules and says the assistant
  must flag uncertainty; Chef checks every imported ingredient itself.
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy.orm import Session

from app.models import HouseholdMember, InventoryItem, MealPlan
from app.services import dietary_pattern_service, health_service, meal_plan_service

DAY = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MAX_PANTRY_ITEMS = 60
EXPIRING_DAYS = 7

FORMAT_EXAMPLE = """{
  "chef_plan": 1,
  "week_start": "YYYY-MM-DD (the Monday)",
  "entries": [
    {
      "day": "Monday",
      "meal": "breakfast | lunch | dinner | snack",
      "title": "Dish name",
      "servings": 2,
      "notes": "short note, optional",
      "per_person": [{"member": "Name", "adjustment": "what differs for this person"}],
      "ingredients": [{"name": "ground beef", "quantity": 1.5, "unit": "lb"}],
      "instructions": ["optional steps"],
      "tags": ["quick"]
    }
  ]
}"""


def _restriction_lines(prefs) -> list[str]:
    lines = []
    if prefs is None:
        return lines
    restrictions = [r for r in (prefs.dietary_restrictions or []) if str(r).strip()]
    if restrictions:
        lines.append("Dietary restrictions: " + ", ".join(restrictions) + ".")
    if prefs.restricted_allergens:
        lines.append("Allergens to avoid: " + ", ".join(str(a) for a in prefs.restricted_allergens) + ".")
    level = prefs.gluten_observance_level
    if level:
        lines.append(
            f"Gluten: observance level \"{level}\". Treat gluten as a medical restriction: check labels for "
            "wheat, barley, rye, malt and hidden sources (sauces, dressings, soy sauce, broths, seasoning blends, "
            "supplements), and say so whenever you are not sure an item is gluten-free. Never assume."
        )
    return lines


def build_brief(db: Session, *, include_health_flags: bool = False, today: date | None = None) -> str:
    today = today or date.today()
    prefs = meal_plan_service.get_household_preferences(db)
    members = db.query(HouseholdMember).order_by(HouseholdMember.name).all()
    out: list[str] = [f"# Household brief for meal planning (from Chef, {today.isoformat()})", ""]

    out += ["## Hard rules (never break these)"]
    rules = _restriction_lines(prefs)
    out += [f"- {r}" for r in rules] or ["- None recorded in Chef. Ask me before assuming there are none."]
    out += [
        "- If you are unsure whether an ingredient or product fits these rules, say so instead of guessing.",
        "",
    ]

    out += ["## People"]
    if prefs and prefs.household_size:
        out.append(f"- Household of {prefs.household_size}; most meals are cooked once and shared.")
    targets = dietary_pattern_service.member_targets_for_prompt(members, prefs.dietary_pattern if prefs else None)
    by_name = {t["name"]: t for t in targets}
    flags = health_service.out_of_range_labels(db) if include_health_flags else {}
    for m in members:
        bits = []
        t = by_name.get(m.name)
        if t:
            phrase = dietary_pattern_service._PHRASES.get(t["pattern"] or "")
            if phrase:
                bits.append(phrase)
            if t["net_carb_limit_g"] is not None:
                bits.append(f"keep NET carbs (total minus fiber) under {t['net_carb_limit_g']:g} g per day")
            if t["notes"]:
                bits.append(t["notes"])
        if m.name in flags:
            bits.append("labs outside typical range: " + ", ".join(flags[m.name]))
        out.append(f"- {m.name}: " + ("; ".join(bits) if bits else "follows the household pattern"))
    if prefs and prefs.dietary_pattern:
        guidance = dietary_pattern_service.get_pattern_guidance(prefs.dietary_pattern)
        if guidance:
            out += ["", "Household pattern: " + guidance]
    if prefs and prefs.goals:
        out.append(f"Goals: {prefs.goals}")
    out.append("")

    out += ["## Preferences"]
    if prefs and prefs.max_prep_time_minutes:
        out.append(f"- Prefer meals under {prefs.max_prep_time_minutes} minutes of prep + cook time.")
    if prefs and prefs.indulgence_frequency:
        out.append(f"- A treat meal is fine about {prefs.indulgence_frequency}; otherwise balanced and nutritious.")
    out.append("- Leftovers are welcome; batch-cooking on one prep day is welcome.")
    out.append("")

    soon = today + timedelta(days=EXPIRING_DAYS)
    items = db.query(InventoryItem).order_by(InventoryItem.name).limit(400).all()
    expiring = [i for i in items if i.expiration_date and i.expiration_date <= soon]
    out += ["## In the kitchen now"]
    if expiring:
        out.append("Use soon: " + ", ".join(f"{i.name} ({i.expiration_date.isoformat()})" for i in expiring[:20]))
    if items:
        names = sorted({i.name for i in items})[:MAX_PANTRY_ITEMS]
        out.append("On hand: " + ", ".join(names) + ("" if len(items) <= MAX_PANTRY_ITEMS else ", ..."))
    else:
        out.append("(inventory is empty)")
    out.append("")

    plan = db.query(MealPlan).order_by(MealPlan.week_start_date.desc()).first()
    if plan and plan.entries:
        out += [f"## Current plan in Chef (week of {plan.week_start_date.isoformat()})"]
        for e in sorted(plan.entries, key=lambda x: (x.day_of_week, x.meal_type)):
            if e.is_skipped:
                continue
            title = e.recipe.title if e.recipe else (e.notes or "(open slot)")
            out.append(f"- {DAY[e.day_of_week]} {e.meal_type}: {title}")
        out.append("")

    out += [
        "## How to answer when I ask for a plan I can load into Chef",
        "Reply with ONLY one JSON object in this shape (inside a code block is fine):",
        FORMAT_EXAMPLE,
        "Use real ingredient names and amounts. Put per-person differences in \"per_person\" rather than "
        "writing two separate meals. Do not claim a dish is gluten-free; Chef checks the ingredients itself.",
    ]
    return "\n".join(out) + "\n"
