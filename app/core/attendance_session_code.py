"""Canonical group-calendar attendance session identity.

Live attendance requests accept only the virtual GS code issued by the
master calendar. Retired legacy shift identifiers are historical data,
not valid references for a new attendance write.
"""
import json
from datetime import date
from hashlib import sha256

GROUP_SESSION_PREFIX = "GS"
GROUP_SESSION_HASH_LENGTH = 48
GROUP_SESSION_CODE_PATTERN = rf"^{GROUP_SESSION_PREFIX}[0-9a-f]{{{GROUP_SESSION_HASH_LENGTH}}}$"


def make_group_session_code(
    employee_code: str, work_date: date, assignment_code: str, calendar_item_code: str
) -> str:
    # Preserve the existing identity exactly (including JSON serialization).
    identity = json.dumps(
        [employee_code, work_date.isoformat(), assignment_code, calendar_item_code],
        separators=(",", ":"),
    )
    return GROUP_SESSION_PREFIX + sha256(identity.encode()).hexdigest()[:GROUP_SESSION_HASH_LENGTH]
