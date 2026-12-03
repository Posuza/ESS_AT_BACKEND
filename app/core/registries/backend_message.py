"""Existing BACKEND response messages, indexed by stable response code."""
from types import MappingProxyType
from .response_registry import RESPONSE_REGISTRY

MESSAGES = MappingProxyType({key: entry["message"] for key, entry in RESPONSE_REGISTRY["BACKEND"].items() if "message" in entry})
