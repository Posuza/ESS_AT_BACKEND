# Endpoint dependencies

Live authorization uses three checks:

- `@employee_required` in `employee.py` verifies the token and loads an active employee for each request.
- `@team_required` in `authorization/team.py` resolves the current PRMS position mapping to FIELD, DEPARTMENT, or DIVISION visibility. The target employee must be inside that scope.
- `@hr_required` in `authorization/hr.py` allows active employees in the verified HR department and division. HR write endpoints also protect privileged targets and record audit changes.

`@admin_required` in `authorization/admin.py` checks the system administrator role. It does not grant HR membership or Team scope.

Each endpoint imports the decorators it uses directly. For example, an HR route stacks `@employee_required` and `@hr_required`. `app/services/authorization/team_scope.py` owns Team position mapping and employee visibility; `hr_scope.py` owns HR membership and protected target checks; `admin_scope.py` owns administrator role checks; `workspace_scope.py` combines scope rules for report visibility. Existing dependency imports are retained for compatibility. `utils/workspace_location.py` handles the request-local location management mode. Routers attach the Team or Admin guard directly. `decorator_support.py` only handles FastAPI signature binding. The self attendance action check lives in `app/services/attendance_access.py`.

The Action Registry, Policy, Authority, and assignment tables remain available as historical data. No live endpoint uses them to grant access. Their evaluator, context loader, and runtime helpers live in `app/services/policy_runtime` because attendance presentation and simulation code still import them. Do not add action grant decorators to new endpoints.

Removed forwarding modules and legacy action, permission, and role decorator adapters have no live endpoint callers.

Keep the FastAPI router decorator outermost. Check target employee access in the endpoint or service before returning or changing data.


### Current ownership

Employee, Admin, HR and Team rules live in `employee.py`, `admin.py`, `hr.py` and `team.py`. Shared workspace rules live in `common/workspace_access.py`; location mode and decorator helpers live in `common/`. Import directly from these owners. Old service and dependency paths are transitional compatibility aliases only.
