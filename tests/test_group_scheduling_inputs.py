import pytest
from pydantic import ValidationError
from app.schemas.group_scheduling import GroupShiftCreate

def sample(**updates):
    values = dict(group_shift_code="A-P1/1-FULL-V2", version="V2",
                  work_period="FULL", duration_type=24, shift_name="Office",
                  plan_check_in="08:00:00", plan_check_out="17:00:00",
                  ot_type="NONE", effective_at="2027-01-01T00:00:00")
    values.update(updates)
    return GroupShiftCreate(**values)

def test_version_code():
    assert sample().version == "V2"
    with pytest.raises(ValidationError):
        sample(version="V3")

def test_fixed_ot_requires_duration():
    with pytest.raises(ValidationError):
        sample(ot_type="FIXED")
    assert sample(ot_type="FIXED", ot_duration=180).ot_duration == 180

def test_reject_ambiguous_clock():
    with pytest.raises(ValidationError):
        sample(plan_check_out="08:00:00")
    with pytest.raises(ValidationError):
        sample(plan_check_out="03:00:00")
