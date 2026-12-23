"""Native FastAPI dependency binding for endpoint decorators.

Only signature adaptation lives here. Authentication and policy evaluation
remain in the guards. All stacked checks must succeed before HTTP dispatch.
"""
from __future__ import annotations

import inspect
from functools import wraps
from typing import Callable, get_type_hints

from fastapi import Depends
from fastapi.params import Depends as DependsParam


def _resolved_signature(handler: Callable) -> inspect.Signature:
    original = inspect.signature(handler)
    hints = get_type_hints(inspect.unwrap(handler), include_extras=True)
    return original.replace(
        parameters=[
            param.replace(annotation=hints.get(param.name, param.annotation))
            for param in original.parameters.values()
        ],
        return_annotation=hints.get("return", original.return_annotation),
    )


def _combine(previous: DependsParam, dependency: Callable) -> Callable:
    """Preserve the injected value and evaluate both dependency branches."""
    def check(value=previous, guard=Depends(dependency)):
        return value

    return check


def inject_dependency(dependency: Callable, *, parameter: str = "actor"):
    """Bind the named argument; compose any previous explicit dependency."""
    def decorate(handler):
        signature = _resolved_signature(handler)
        if parameter not in signature.parameters:
            raise TypeError(f"{handler.__name__}: missing {parameter}")
        selected = signature.parameters[parameter]
        if selected.kind not in (inspect.Parameter.POSITIONAL_OR_KEYWORD,
                                 inspect.Parameter.KEYWORD_ONLY):
            raise TypeError(f"{parameter} must support keyword injection")
        previous = selected.default
        if isinstance(previous, DependsParam):
            if previous.dependency is None:
                raise TypeError("Implicit dependency cannot be composed")
            bound = _combine(previous, dependency)
        else:
            bound = dependency
        params = [
            param.replace(default=Depends(bound)) if param.name == parameter else param
            for param in signature.parameters.values()
        ]
        # Required arguments may precede other required parameters in source.
        # Move only the injected argument to keyword-only if needed by Python.
        try:
            updated = signature.replace(parameters=params)
        except ValueError:
            params = [param for param in params if param.name != parameter]
            index = next((i for i, p in enumerate(params)
                          if p.kind == inspect.Parameter.VAR_KEYWORD), len(params))
            params.insert(index, selected.replace(kind=inspect.Parameter.KEYWORD_ONLY,
                                                  default=Depends(bound)))
            updated = signature.replace(parameters=params)
        handler.__signature__ = updated
        return handler

    return decorate


def guard_required(dependency: Callable):
    """Attach a guard without exposing its return value to the endpoint."""
    def decorate(handler):
        signature = _resolved_signature(handler)
        name = "_ess_guard"
        while name in signature.parameters:
            name += "_"
        params = list(signature.parameters.values())
        index = next((i for i, p in enumerate(params)
                      if p.kind == inspect.Parameter.VAR_KEYWORD), len(params))
        params.insert(index, inspect.Parameter(
            name, inspect.Parameter.KEYWORD_ONLY, default=Depends(dependency)
        ))
        if inspect.iscoroutinefunction(handler):
            @wraps(handler)
            async def wrapper(*args, **kwargs):
                kwargs.pop(name)
                return await handler(*args, **kwargs)
        else:
            @wraps(handler)
            def wrapper(*args, **kwargs):
                kwargs.pop(name)
                return handler(*args, **kwargs)
        wrapper.__signature__ = signature.replace(parameters=params)
        return wrapper

    return decorate


def optional_decorator(dependency, func=None, *, parameter=None):
    decorate = guard_required(dependency) if parameter is None else inject_dependency(dependency, parameter=parameter)
    return decorate if func is None else decorate(func)
