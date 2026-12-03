# Dependencies (V5.3)

One parent package owns endpoint authentication, authorization, decorators and resource integration. Public API: `from app.api.dependencies import active_employee_required, action_required, get_db`.

- `authentication/employee.py`: authenticated active employee and audit identity.
- `authentication/token.py`: adapter to the existing core JWT verifier.
- `authorization/`: role, permission, scope, management, registered-action and route guards; policy evaluator, context, attendance action runtime and management visibility rules.
- `decorators/`: authentication and authorization declarations, FastAPI injection machinery, shared helpers and old decorator-name adapters.
- `resources/`: shared database and request context adapters; actual session lifecycle and audit storage stay in core.

The obsolete flat dependency modules and old authorization package are removed. Use canonical subpackages or the public namespace exports. Identical legacy evaluators and attendance-action runtimes were consolidated. Prefer canonical imports for new code.

Keep the router decorator outermost; guards must all succeed before HTTP dispatch. Keep target-specific authorization in service/endpoint operations. Do not invoke protected endpoints as services. Do not bypass policy actions with role checks. Do not use raw JWT claims without existing verification.

No schema or policy changes are intended. The existing audit table is `at_auditlog`; complete the V3 migration if it has not yet been applied. Use the same `get_db` callable to share a request session.

Run `python -m unittest discover -s tests -p 'test_dependency_*.py' -v` with the installed Starlette test client dependency. Verify the full backend startup, authorized attendance and scheduling operations, and audit writes locally before deploying.

## Optional short decorator namespaces (V5.1)

```python
from app.api.dependencies import authen, authorize, get_db

@router.get("/workspace")
@authen.employee
@authorize.admin
@authorize.permissions("attendance.write")
def workspace(current_employee: Employees = None, db: Session = Depends(get_db)):
    ...
```

These are direct aliases, not a second authentication or authorization engine.
Use `authen.employee` (or `authen.active_employee`); `authorize.admin`, `hr`,
`roles`, `permissions`, `action`, `management_scope`, `management_actor`,
`hr_scope`, or `route_access`. The original decorators remain supported and
can be mixed with these aliases. The router decorator must be outermost.
Action guards remain self-targeted: enforce actual target access in services.
Existing endpoint declarations use the namespace style after the V5.2 migration.
