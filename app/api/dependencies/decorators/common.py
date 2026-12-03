"""Shared decorator construction helpers."""
from .injection import guard_required, inject_dependency


def _gate(dependency, parameter=None):
    if parameter is None:
        return guard_required(dependency)
    return inject_dependency(dependency, parameter=parameter)


def _optional_decorator(dependency, func=None, *, parameter=None):
    decorate = _gate(dependency, parameter)
    return decorate if func is None else decorate(func)


def _names(values):
    if len(values) == 1 and isinstance(values[0], (list, tuple, set)):
        return tuple(values[0])
    return values
