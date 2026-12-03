"""V5.3 canonical dependency architecture regression tests."""
import importlib
import unittest


class ArchitectureTests(unittest.TestCase):
    def test_canonical_authorization_modules(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        self.assertFalse((root / "app/authorization").exists())
        for name in ("evaluator", "runtime", "context", "management_scope", "roles",
                     "permissions", "actions", "scopes", "management", "route_access"):
            with self.subTest(module=name):
                module = importlib.import_module("app.api.dependencies.authorization." + name)
                self.assertTrue(module.__name__.startswith("app.api.dependencies.authorization."))
        for name in ("access_dependencies", "action_guard", "authorization_dependencies",
                     "injection", "management_dependencies", "permission_guard", "role_guard",
                     "route_access", "scope_guard"):
            self.assertFalse((root / "app/api/dependencies" / (name + ".py")).exists())

    def test_public_exports(self):
        from app.api import dependencies
        from app.api.dependencies.authentication.employee import get_current_employee
        from app.api.dependencies.decorators.authentication import active_employee_required
        from app.api.dependencies.authorization.roles import require_admin
        from app.api.dependencies.resources.database import get_db
        from app.core.db.engine import get_db as original_db
        self.assertIs(dependencies.get_current_employee, get_current_employee)
        self.assertIs(dependencies.active_employee_required, active_employee_required)
        self.assertIs(dependencies.require_admin, require_admin)
        self.assertIs(dependencies.get_db, original_db)
        self.assertIs(get_db, original_db)
        for name in dependencies.__all__:
            self.assertIsNotNone(getattr(dependencies, name))

    def test_authentication_decorator_export(self):
        from app.api.dependencies.authentication.employee import active_employee_required
        from app.api.dependencies import active_employee_required as canonical
        self.assertIs(active_employee_required, canonical)
