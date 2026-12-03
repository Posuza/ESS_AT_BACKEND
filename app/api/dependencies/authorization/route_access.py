"""Named router-wide access rules. Every listed dependency must succeed."""
from types import MappingProxyType

from fastapi import Depends

from .actions import require_registered_action
from .roles import require_admin, require_hr_or_admin
from .scopes import require_hr_scope, require_team_scope

require_governance_read = require_registered_action(
    "policy.read", "policy", "read", organization_wide=True,
)

ROUTE_ACCESS = MappingProxyType({
    "admin": (Depends(require_admin),),
    "team_manager": (Depends(require_team_scope),),
    "hr_reader": (Depends(require_hr_scope),),
    "hr_writer": (Depends(require_hr_or_admin),),
    "hr_governance_read": (Depends(require_hr_scope), Depends(require_governance_read)),
})
