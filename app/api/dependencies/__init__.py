"""Endpoint checks; import decorators from their owning modules."""

# Transitional module aliases for existing endpoint imports.
import sys as _sys
from types import ModuleType as _ModuleType
from . import admin as _admin, hr as _hr, team as _team
from .common import decorator_support as _decorator_support, workspace_access as _workspace_access, workspace_location as _workspace_location
for _group, _modules in {"authorization": {"admin": _admin, "hr": _hr, "team": _team}, "utils": {"workspace_access": _workspace_access, "workspace_location": _workspace_location}}.items():
    _package = _ModuleType(f"{__name__}.{_group}")
    _package.__path__ = []
    _sys.modules[_package.__name__] = _package
    setattr(_sys.modules[__name__], _group, _package)
    for _name, _module in _modules.items():
        setattr(_package, _name, _module)
        _sys.modules[f"{_package.__name__}.{_name}"] = _module
_sys.modules[f"{__name__}.decorator_support"] = _decorator_support
