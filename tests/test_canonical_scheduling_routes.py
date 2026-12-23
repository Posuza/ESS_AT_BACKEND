from app.api.endpoints.scheduling import router

def test_canonical_write_routes_are_registered():
    routes={(r.path,method) for r in router.routes for method in (r.methods or [])}
    for resource in ("employee-groups","group-shifts","calendar-items","employee-group-assignments"):
        assert ("/schedule-planning/hr/catalog/"+resource,"POST") in routes
    for area in ('hr', 'team'):
        assert (f'/schedule-planning/{area}/catalog/emp-shift-adjustments','POST') in routes
        assert (f'/schedule-planning/{area}/catalog/emp-shift-adjustments/{{code}}','PUT') in routes
        assert (f'/schedule-planning/{area}/catalog/emp-shift-adjustments/{{code}}/cancel','POST') in routes
