"""2026-09-13 finding: "quick preparations preferred" -- this household's
own stated top constraint -- had no structured field anywhere. See
HouseholdPreferences.max_prep_time_minutes's model docstring and
meal_plan_service._format_max_prep_time_line for where it actually reaches
generation."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.household import HouseholdPreferencesUpdate


def test_max_prep_time_minutes_accepts_a_positive_value():
    update = HouseholdPreferencesUpdate(max_prep_time_minutes=30)
    assert update.max_prep_time_minutes == 30


def test_max_prep_time_minutes_none_means_unset():
    update = HouseholdPreferencesUpdate()
    assert update.max_prep_time_minutes is None


def test_max_prep_time_minutes_rejects_zero_or_negative():
    with pytest.raises(ValidationError):
        HouseholdPreferencesUpdate(max_prep_time_minutes=0)
    with pytest.raises(ValidationError):
        HouseholdPreferencesUpdate(max_prep_time_minutes=-5)
