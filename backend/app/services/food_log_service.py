"""Writing and reading the food log (backlog B17.1).

Everything that creates a log row goes through here rather than building a
`FoodLogEntry` inline, for one reason: **the per-serving to total
conversion has to happen in exactly one place.**

`Recipe.nutrition` is stored PER SERVING -- `food_data_service.
compute_recipe_nutrition` divides its ingredient totals by
`default_servings` before returning. A log row records what was actually
eaten, so it holds the ABSOLUTE amount, already multiplied by the servings
consumed. Those two facts are one multiplication apart, and a caller that
forgot it would write a plausible-looking number that is wrong by a factor
of two to six with nothing on screen to reveal it. So no caller does the
multiplication.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

from sqlalchemy.orm import Session

from app.models import FoodLogEntry, HouseholdPreferences, MealPlan, MealPlanEntry, Recipe
from app.models.base import utc_now
from app.services import meal_plan_service

# Provenance labels, shared with Recipe.nutrition_provenance. NULL is a
# fifth state and means "no nutrition on this entry at all" -- see the
# model's own comment for why that must never be read as zero.
PROVENANCE_COMPUTED = "computed"
PROVENANCE_PARTIAL = "partial"
PROVENANCE_AI_ESTIMATED = "ai_estimated"


def scale_nutrition(per_serving: dict | None, servings: float | None) -> dict:
    """Per-serving nutrition -> the total for `servings` servings.

    Returns {} for missing/zero/negative servings or missing nutrition
    rather than guessing a portion: a log row with no numbers is honest,
    and one with numbers derived from an assumed serving count is not.
    Non-numeric values are dropped individually, so one bad key in an AI
    estimate cannot discard the rest of the dict.
    """
    if not per_serving or servings is None or servings <= 0:
        return {}
    total: dict[str, float] = {}
    for key, value in per_serving.items():
        try:
            total[key] = round(float(value) * float(servings), 1)
        except (TypeError, ValueError):
            continue
    return total


def log_from_recipe(
    db: Session,
    *,
    recipe: Recipe,
    servings: float,
    meal_type: str,
    source: str,
    eaten_at: datetime | None = None,
    member_id: int | None = None,
    meal_plan_entry_id: int | None = None,
    notes: str | None = None,
) -> FoodLogEntry:
    """One log row for a recipe that was eaten. Does NOT commit -- callers
    own the transaction, the same convention every other service in this
    app follows.

    The recipe's provenance label is carried straight through. Multiplying
    a per-serving figure by a serving count does not make it more or less
    trustworthy than it already was, so a "partial" recipe produces a
    "partial" log row -- it does not get promoted by arriving here, and it
    does not get demoted either.
    """
    entry = FoodLogEntry(
        member_id=member_id,
        eaten_at=eaten_at or utc_now(),
        meal_type=meal_type,
        source=source,
        # Snapshotted, not joined: the log has to survive this recipe
        # being renamed or deleted.
        description=recipe.title,
        recipe_id=recipe.id,
        meal_plan_entry_id=meal_plan_entry_id,
        servings=servings,
        nutrition=scale_nutrition(recipe.nutrition, servings),
        # A recipe with no nutrition at all yields NULL provenance, not a
        # false "ai_estimated" -- nothing estimated anything.
        nutrition_provenance=recipe.nutrition_provenance if recipe.nutrition else None,
        notes=notes,
    )
    db.add(entry)
    return entry


def log_for_confirmed_plan_entry(db: Session, entry: MealPlanEntry) -> FoodLogEntry | None:
    """The automatic half of B17.1: confirming a planned meal records that
    it was eaten, so the plan path stays one click rather than two.

    Returns None, without raising, in the three cases where there is
    nothing honest to write:

    * **The slot has no recipe.** An empty or eating-out slot confirms
      with no recipe attached, and inventing "you ate something" from a
      confirmation of nothing would put a phantom meal in the history.
      B17.3 gives eating-out entries a way to carry a real estimate; until
      then, silence is the correct output.
    * **The recipe row is gone.** Same reasoning.
    * **This slot already has a log row.** The confirm endpoint refuses to
      confirm twice, so this is unreachable today -- it is here because
      the invariant belongs next to the write, not in whichever caller
      happens to enforce it now. The unique index on
      `meal_plan_entry_id` is the third line of defence.

    A LEFTOVER entry (`leftover_of_entry_id` set) IS logged, deliberately,
    even though it deducts no inventory. The origin entry's confirm
    already deducted the ingredients for the whole cook event, so
    deducting again would double-count the pantry -- but the leftovers
    were genuinely eaten on a different day, and a consumption log that
    skipped them would undercount intake for that day and overcount it for
    the day the batch was cooked. Inventory and intake are different
    questions and this is the point where they diverge.
    """
    if entry.recipe_id is None:
        return None
    recipe = db.get(Recipe, entry.recipe_id)
    if recipe is None:
        return None
    existing = db.query(FoodLogEntry).filter_by(meal_plan_entry_id=entry.id).first()
    if existing is not None:
        return None

    return log_from_recipe(
        db,
        recipe=recipe,
        servings=float(entry.servings or 1),
        meal_type=entry.meal_type,
        source="meal_plan",
        # The plan says which day the slot is for, not which minute it was
        # eaten. `utc_now()` is used rather than reconstructing a datetime
        # from week_start_date + day_of_week, because confirming is an act
        # that happens when the meal happens -- and a reconstructed
        # midnight would land the meal on the wrong calendar day for
        # anyone west of UTC, which is the same class of bug the frontend
        # datetime helpers were written to kill.
        eaten_at=utc_now(),
        meal_plan_entry_id=entry.id,
    )


# --- Daily roll-up -------------------------------------------------------
#
# B17.2 re-points the existing nutrient roll-up and diet-quality score at
# this data; the grouping below is the piece both of them need first.

# Weakest wins. A total is exactly as trustworthy as its worst input, so a
# day containing one AI-estimated meal is an AI-estimated day however many
# computed ones sit beside it. Ordered worst-first.
_PROVENANCE_RANK = {PROVENANCE_AI_ESTIMATED: 0, PROVENANCE_PARTIAL: 1, PROVENANCE_COMPUTED: 2}


def weakest_provenance(labels) -> str | None:
    """The least trustworthy label present, or None if none are."""
    known = [x for x in labels if x in _PROVENANCE_RANK]
    if not known:
        return None
    return min(known, key=lambda x: _PROVENANCE_RANK[x])


def summarize_days(entries, tz_offset_minutes: int = 0) -> list[dict]:
    """Group log entries into per-day totals, newest day first.

    **`tz_offset_minutes` is required to be correct and defaults to UTC.**
    Timestamps are stored in UTC, and "which day did I eat that" is a
    question about the eater's wall clock. Grouping in UTC puts a 7pm
    dinner in Texas on the following day, which would misattribute one
    meal in three for this household and make every daily total wrong in
    both directions at once. The frontend passes
    `-new Date().getTimezoneOffset()`; the default is UTC because a
    caller that says nothing gets the unshifted truth rather than a
    guessed locale.

    Every returned day carries `unquantified_entries`. See
    FoodLogDaySummary for why that is a required output and not a
    diagnostic.
    """
    shift = timedelta(minutes=tz_offset_minutes)
    days: dict[str, dict] = {}

    for entry in entries:
        local_date = (entry.eaten_at + shift).date().isoformat()
        day = days.setdefault(
            local_date,
            {"date": local_date, "entry_count": 0, "unquantified_entries": 0, "nutrition": {}, "_labels": []},
        )
        day["entry_count"] += 1
        if not entry.nutrition:
            # No numbers on this entry. Counted, never summed as zero.
            day["unquantified_entries"] += 1
            continue
        day["_labels"].append(entry.nutrition_provenance)
        for key, value in entry.nutrition.items():
            try:
                day["nutrition"][key] = round(day["nutrition"].get(key, 0.0) + float(value), 1)
            except (TypeError, ValueError):
                continue

    out = []
    for day in days.values():
        day["nutrition_provenance"] = weakest_provenance(day.pop("_labels"))
        out.append(day)
    return sorted(out, key=lambda d: d["date"], reverse=True)


# --- B17.2: intake where there is a log, plan where there is not ---------


def _household_size(db: Session) -> int:
    prefs = db.query(HouseholdPreferences).first()
    return max(1, (prefs.household_size if prefs else 2) or 1)


def entries_for_plan_week(db: Session, meal_plan: MealPlan, tz_offset_minutes: int = 0) -> dict[int, list]:
    """Log rows for the seven days of `meal_plan`'s week, grouped by
    `day_of_week` (0=Monday, matching MealPlanEntry).

    The window is computed in the household's local time and then
    converted back to UTC for the query, rather than the other way round:
    a plan week that runs Monday 00:00 to Sunday 24:00 on the kitchen
    wall clock is a different seven days from the same dates in UTC, and
    picking the wrong one moves the first and last meals of the week into
    or out of the plan they belong to.
    """
    shift = timedelta(minutes=tz_offset_minutes)
    week_start_local = datetime.combine(meal_plan.week_start_date, time.min)
    start_utc = (week_start_local - shift).replace(tzinfo=timezone.utc)
    end_utc = start_utc + timedelta(days=7)

    rows = (
        db.query(FoodLogEntry)
        .filter(FoodLogEntry.eaten_at >= start_utc, FoodLogEntry.eaten_at < end_utc)
        .all()
    )

    by_day: dict[int, list] = {}
    for row in rows:
        offset_days = ((row.eaten_at + shift).date() - meal_plan.week_start_date).days
        if 0 <= offset_days < 7:
            by_day.setdefault(offset_days, []).append(row)
    return by_day


def build_intake_summary(db: Session, meal_plan: MealPlan, tz_offset_minutes: int = 0) -> dict:
    """The B17.2 roll-up: **logged intake per day where a log exists, the
    plan where it does not, and every day says which it is.**

    The fallback is per DAY rather than all-or-nothing. A household that
    logs Monday to Wednesday and then forgets should see three days of
    what they actually ate and four of what they meant to -- not a week
    of one or the other. A silent mixture would be worse than either.

    **Logged days are divided by household size to stay per-person.**
    This is the seam where the two sources could have disagreed by a
    factor of two without anything on screen to show it: a log row holds
    the absolute amount eaten (per-serving x servings), while the planned
    summary counts each recipe's per-serving figure once, on the stated
    assumption that every member eats one serving of every planned meal.
    Dividing the logged total by household size expresses it on that same
    per-person footing -- which is what the DRI targets beside it are in.
    The two agree exactly when a meal was cooked for the whole household
    and confirmed as planned, and there is a test pinning that.

    That division carries the same "everyone eats an equal share"
    assumption the planned summary already documents. It is not a new
    approximation, and with real serving counts behind it, it is a
    tighter one.

    Every logged day also reports `unquantified_entries`. A day whose
    meals carry no nutrition totals zero, and a caller showing only the
    total would render the least-known day as the best one.
    """
    planned = meal_plan_service.compute_nutrition_summary(meal_plan)
    planned_by_day = {day["day_of_week"]: day for day in planned["days"]}
    logged_by_day = entries_for_plan_week(db, meal_plan, tz_offset_minutes=tz_offset_minutes)
    size = _household_size(db)

    days = []
    for day_of_week in sorted(set(planned_by_day) | set(logged_by_day)):
        rows = logged_by_day.get(day_of_week)
        if rows:
            totals: dict[str, float] = {}
            unquantified = 0
            contributing = 0
            for row in rows:
                if not row.nutrition:
                    unquantified += 1
                    continue
                contributing += 1
                for key, value in row.nutrition.items():
                    try:
                        totals[key] = totals.get(key, 0.0) + float(value)
                    except (TypeError, ValueError):
                        continue
            days.append(
                {
                    "day_of_week": day_of_week,
                    "source": "logged",
                    "entry_count": len(rows),
                    "contributing_entry_count": contributing,
                    "unquantified_entries": unquantified,
                    "totals": {k: round(v / size, 1) for k, v in totals.items()},
                    "nutrition_provenance": weakest_provenance([r.nutrition_provenance for r in rows if r.nutrition]),
                }
            )
            continue

        day = planned_by_day[day_of_week]
        days.append(
            {
                "day_of_week": day_of_week,
                "source": "planned",
                "entry_count": day["entry_count"],
                "contributing_entry_count": day["contributing_entry_count"],
                # A planned day has no unquantified MEALS in the log sense
                # -- it has planned entries whose recipe carries no
                # nutrition, which the existing contributing_entry_count
                # already reports. Zero here rather than a duplicate
                # count under a second name.
                "unquantified_entries": 0,
                "totals": day["totals"],
                "nutrition_provenance": None,
            }
        )

    week_totals: dict[str, float] = {}
    for day in days:
        for key, value in day["totals"].items():
            week_totals[key] = week_totals.get(key, 0.0) + value

    return {
        "days": days,
        "week_totals": {k: round(v, 1) for k, v in week_totals.items()},
        "logged_days": sum(1 for d in days if d["source"] == "logged"),
        "planned_days": sum(1 for d in days if d["source"] == "planned"),
    }


def diet_quality_contributions(db: Session, meal_plan: MealPlan, tz_offset_minutes: int = 0):
    """`(recipe, weight)` pairs for diet_quality_service.score_contributions,
    drawn from the log for days that have one and the plan for days that
    do not -- the same per-day fallback build_intake_summary uses, so the
    score and the totals beside it always describe the same week.

    Returns `(contributions, unscorable_entries, logged_days)`.
    `unscorable_entries` counts logged meals with no recipe behind them:
    they were eaten and they cannot be scored, and a diet-quality number
    that quietly ignored them would be a score for the part of the week
    that happened to be cookable from a saved recipe.
    """
    logged_by_day = entries_for_plan_week(db, meal_plan, tz_offset_minutes=tz_offset_minutes)
    contributions = []
    unscorable = 0
    for entry in meal_plan.entries:
        if entry.day_of_week in logged_by_day:
            continue
        if entry.is_skipped or entry.recipe is None:
            continue
        contributions.append((entry.recipe, 1.0))
    for rows in logged_by_day.values():
        for row in rows:
            if row.recipe_id is None:
                unscorable += 1
                continue
            recipe = db.get(Recipe, row.recipe_id)
            if recipe is None:
                unscorable += 1
                continue
            contributions.append((recipe, float(row.servings or 1)))
    return contributions, unscorable, len(logged_by_day)
