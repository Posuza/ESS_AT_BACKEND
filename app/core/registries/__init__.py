"""
app.core.registries
-------------------
Public surface — import from here, not from sub-modules directly.

    from app.core.registries import AUDIT_ACTION_REGISTRY, RESPONSE_REGISTRY
"""

from app.core.registries.audit_action_registry import AUDIT_ACTION_REGISTRY
from app.core.registries.response_registry import RESPONSE_REGISTRY

# Backward-compatible alias — existing code can still do:
#   from app.core.registries import ERROR_REGISTRY
from app.core.registries.response_registry import RESPONSE_REGISTRY as ERROR_REGISTRY

__all__ = ["AUDIT_ACTION_REGISTRY", "RESPONSE_REGISTRY", "ERROR_REGISTRY"]
