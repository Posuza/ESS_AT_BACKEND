"""Authorization messages; existing HTTP detail strings remain compatible."""
from typing import Final

ACCESS_DENIED_ROLE: Final[str] = "Required role is missing"
ACCESS_DENIED_PERMISSION: Final[str] = "Required permission is missing"
MANAGEMENT_SCOPE_REQUIRED: Final[str] = "Management scope is required"
HR_SCOPE_REQUIRED: Final[str] = "HR management scope required"
INVALID_ACTOR_SESSION: Final[str] = "Invalid or expired actor session"
MISSING_ACTOR_SESSION: Final[str] = "Missing actor session. Provide a signed Bearer token."
ACTION_INACTIVE: Final[str] = "Action {code} is inactive"
ACTION_INVALID: Final[str] = "Invalid action definition"
ACTION_MISMATCH: Final[str] = "Action definition mismatch"
ACTION_INVALID_APPROVAL: Final[str] = "Invalid approval configuration"
ACTION_APPROVAL_REQUIRED: Final[str] = "Independent approval workflow is required"
ACTION_DENIED: Final[str] = "Action {code} denied: {reason}"

MANAGEMENT_ACTOR_REQUIRED: Final[str] = "Management attendance access required"
