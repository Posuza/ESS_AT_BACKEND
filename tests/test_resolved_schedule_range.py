from datetime import date
from unittest.mock import Mock, patch
import pytest
from fastapi import HTTPException
from app.api.endpoints.scheduling import resolved_schedules as endpoint

def test_range_preserves_missing_and_invalid_days():
    db=Mock()
    with patch.object(endpoint,"resolve_schedule",side_effect=[{"day_type":"WORK"},None,HTTPException(409,"Invalid shift")]):
        result=endpoint.resolve_range(db,"E1",date(2027,1,1),date(2027,1,3))
    assert [row["work_date"] for row in result]==["2027-01-01","2027-01-02","2027-01-03"]
    assert result[0]["schedule"]["day_type"]=="WORK"
    assert result[1]["schedule"] is None and result[1]["error"] is None
    assert result[2]["schedule"] is None and result[2]["error"]=="Invalid shift"

@pytest.mark.parametrize("start,end",[(date(2027,1,2),date(2027,1,1)),(date(2027,1,1),date(2027,2,1))])
def test_range_limits(start,end):
    with pytest.raises(HTTPException) as exc:
        endpoint.resolve_range(Mock(),"E1",start,end)
    assert exc.value.status_code==422

def test_team_scope_denies_other_employee_before_lookup():
    db=Mock()
    with patch.object(endpoint,"access"),patch.object(endpoint,"team_codes",return_value=["E1"]):
        with pytest.raises(HTTPException) as exc:
            endpoint.check_employee_scope(db,Mock(),"team","E2")
    assert exc.value.status_code==403
    db.get.assert_not_called()

def test_range_route_registered():
    from app.api.endpoints.scheduling import router
    for area in ("hr", "team"):
        assert any(r.path==f"/schedule-planning/{area}/resolved-schedules" and "GET" in r.methods for r in router.routes)
