from datetime import time, timedelta
import pytest
from app.services.scheduling.schedule_resolver import shift_catalog_row
from app.schemas.admin_catalog import ShiftCatalogItem

@pytest.mark.parametrize("clock", [time(8,30), timedelta(hours=8,minutes=30), "08:30:00"])
def test_shift_catalog_normalizes_driver_clocks(clock):
    row=shift_catalog_row(dict(plan_check_in=clock,plan_check_out=timedelta(hours=17)))
    assert row==dict(plan_check_in="08:30:00",plan_check_out="17:00:00")
    result=ShiftCatalogItem.model_validate(dict(**row,group_shift_code="A-FULL-V1",version="V1",work_period="FULL",duration_type=24,shift_name="Office",ot_type="NONE",ot_duration=None,effective_at="2027-01-01",terminated_at=None,is_used=False,is_active=True,created_by="ADM001",created_at="2026-12-16",updated_by=None,updated_at=None))
    assert result.plan_check_in==time(8,30)
