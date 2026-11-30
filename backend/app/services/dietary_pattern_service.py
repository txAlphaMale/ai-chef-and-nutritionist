"""Backlog B2.3: a selectable, structured dietary-goal preset that
concretely biases meal-plan generation, rather than leaving a cholesterol
goal as free text (`HouseholdPreferences.goals`) for the model to
interpret differently every week.

Why this exists: `goals` already lets a household type "reduce LDL
cholesterol," and the model reads it -- but nothing in the generation
prompt gives it a concrete lever to pull, so the actual ingredient
choices it makes to satisfy that goal vary run to run and are never
checkable. This module is a small, server-driven registry (same pattern
as `allergen_service.ALLERGEN_CHOICES`/`OBSERVANCE_LEVELS`) mapping a
preset key to a specific block of generation guidance, so a household
selects a pattern once and every subsequent generation gets the same
concrete instructions.

Only one preset is implemented: `portfolio_ldl`, matching the author's
own stated LDL-reduction goal and this app's own
`default_knowledge/portfolio_diet_ldl_cholesterol.md` reference file
(B2.1) -- the two are meant to be read together, not duplicated content.
DASH and Mediterranean were both named as candidate patterns in the
original B2 backlog text; this module's registry shape supports adding
either later (a new dict entry plus its own guidance string), but doing
so is deliberately left as future work rather than built speculatively
here -- Portfolio is the pattern the household's own stated goal
actually calls for.
"""

from __future__ import annotations

DIETARY_PATTERNS: list[dict] = [
    {
        "key": "portfolio_ldl",
        "label": "Portfolio diet (LDL cholesterol reduction)",
        "description": (
            "Biases ingredient selection toward the Portfolio diet's four "
            "cholesterol-lowering components: viscous/soluble fiber, plant "
            "sterols, soy protein, and nuts. See the bundled "
            "portfolio_diet_ldl_cholesterol.md knowledge file for the "
            "research this is based on."
        ),
        "member_phrase": (
            "follows a Portfolio-style LDL-lowering pattern: soluble fiber (oats, legumes, okra, eggplant, "
            "psyllium), plant sterols, soy protein and nuts, with lower saturated fat"
        ),
    },
    {
        "key": "keto",
        "label": "Strict low-carb / keto",
        "description": (
            "Keeps net carbohydrate (total carbohydrate minus fiber) very low: non-starchy vegetables, eggs, "
            "meat, fish, cheese, nuts, seeds and olive oil, with no grains, starchy vegetables or added sugar. "
            "Pair it with a daily net-carb limit on the member."
        ),
        "member_phrase": (
            "eats strict low-carb (keto): build meals from non-starchy vegetables, eggs, meat, fish, cheese, "
            "nuts, seeds and olive oil; no grains, starchy vegetables, added sugar or fruit beyond a small "
            "portion of berries"
        ),
    },
]
DIETARY_PATTERN_KEYS: frozenset[str] = frozenset(p["key"] for p in DIETARY_PATTERNS)

# Keyed the same as DIETARY_PATTERNS so a future second preset is just
# another dict entry here, not a structural change.
_PATTERN_GUIDANCE: dict[str, str] = {
    "portfolio_ldl": (
        "This household follows a Portfolio-diet-inspired approach to "
        "reduce LDL cholesterol. Across the week (not necessarily every "
        "single meal), work in a sensible mix of:\n"
        "- Viscous/soluble fiber: oats (certified gluten-free if the "
        "household restricts gluten), barley (only if gluten is not "
        "restricted), psyllium, eggplant, okra, or legumes (beans, "
        "lentils, chickpeas).\n"
        "- Plant sterols: foods naturally containing them (vegetable "
        "oils, nuts, seeds) or a sterol-fortified product only if one is "
        "already in the household's inventory or recipe catalog -- do "
        "not invent a fortified product that doesn't exist.\n"
        "- Soy protein: tofu, soy milk, edamame, or similar, used in "
        "place of some animal protein on at least a couple of meals.\n"
        "- Tree nuts: almonds, walnuts, or similar as a snack or recipe "
        "component, in place of less healthy fat sources.\n"
        "Favor lower-saturated-fat preparations generally. Do not treat "
        "this as a rule that every meal must contain all four components "
        "-- that isn't how the pattern works and produces an unrealistic, "
        "repetitive plan. Never claim a specific numeric cholesterol "
        "outcome; this is a dietary pattern, not a guaranteed result."
    ),
    "keto": (
        "This household follows a strict low-carb (keto) pattern. Build meals from non-starchy vegetables, "
        "eggs, meat, fish, cheese, nuts, seeds and olive oil; avoid grains, starchy vegetables, added sugar "
        "and most fruit (a small portion of berries is fine). Count net carbs (total carbohydrate minus "
        "fiber) and keep each day within any stated limit. Never claim a specific health outcome."
    ),
}


def get_pattern_guidance(pattern_key: str | None) -> str | None:
    """Returns the generation-prompt guidance block for a pattern key, or
    None for no pattern selected / an unrecognized key (defensive -- the
    API layer validates against DIETARY_PATTERN_KEYS, but a stale value
    left over from a removed pattern should degrade to "no guidance"
    rather than erroring generation)."""
    if not pattern_key:
        return None
    return _PATTERN_GUIDANCE.get(pattern_key)


# --- Per-member targets (2026-11-30) ------------------------------------------

_PHRASES: dict[str, str] = {p["key"]: p["member_phrase"] for p in DIETARY_PATTERNS if p.get("member_phrase")}


def member_targets_for_prompt(members: list, household_pattern: str | None) -> list[dict]:
    """One dict per member WHO HAS ANYTHING TO SAY: their own pattern (or the
    household's, if they have none of their own), a net-carb limit, notes.
    A member with none of those contributes nothing -- the household-level
    guidance already covers them."""
    out = []
    for m in members:
        own = getattr(m, "dietary_pattern", None)
        limit = getattr(m, "net_carb_limit_g", None)
        notes = (getattr(m, "diet_notes", None) or "").strip() or None
        if not own and limit is None and not notes:
            continue
        out.append(
            {
                "name": m.name,
                "pattern": own or household_pattern,
                "own_pattern": bool(own),
                "net_carb_limit_g": limit,
                "notes": notes,
            }
        )
    return out


def format_member_targets_section(targets: list[dict]) -> str:
    """The prompt block asking for one shared plan with minimal per-person
    adjustments. Empty when nobody has individual targets, so a household
    that does not use the feature sends byte-for-byte the prompt it sent
    before."""
    if not targets:
        return ""
    lines = []
    for t in targets:
        bits = []
        phrase = _PHRASES.get(t["pattern"] or "")
        if phrase and (t["own_pattern"] or t["net_carb_limit_g"] is not None):
            bits.append(phrase)
        elif phrase:
            bits.append("follows the household pattern above")
        if t["net_carb_limit_g"] is not None:
            bits.append(f"keep NET carbs (total carbohydrate minus fiber) under {t['net_carb_limit_g']:g} g per day")
        if t["notes"]:
            bits.append(f"also: {t['notes']}")
        lines.append(f"- {t['name']}: " + "; ".join(bits))
    return (
        "\nPer-person targets (this household eats together but not identically):\n"
        + "\n".join(lines)
        + "\nPlan ONE shared main dish for a slot whenever it can satisfy everyone. Where it cannot, keep the "
        "shared base and give the smallest per-person adjustment (a different side, topping, sauce or portion) "
        "rather than two separate meals. List each adjustment in an optional \"person_variants\" array on that "
        "entry -- objects with \"member\" (the name above) and \"adjustment\" (a short instruction) -- and use "
        "an empty array when no adjustment is needed. Treat a stated carb limit as a daily budget across ALL of "
        "that person's meals and snacks, not per meal.\n"
    )


def fold_person_variants(notes: str | None, variants) -> str | None:
    """Append the model's per-person adjustments to an entry's notes so they
    show up everywhere notes already do (no new column to carry through the
    API, calendar and UI)."""
    if not isinstance(variants, list):
        return notes
    parts = []
    for v in variants:
        if not isinstance(v, dict):
            continue
        member = str(v.get("member") or "").strip()
        adjustment = str(v.get("adjustment") or "").strip()
        if member and adjustment:
            parts.append(f"{member}: {adjustment}")
    if not parts:
        return notes
    text = "Per person -- " + "; ".join(parts)
    return f"{notes} | {text}" if notes else text
