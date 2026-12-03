"""Stable, readable identifiers for scheduling rows with numeric primary keys.

The database ID remains the foreign key. A code is derived from that ID so
existing rows receive a unique code without a migration or second sequence.
"""


def membership_code(membership_id: int) -> str:
    return f"MEM-{membership_id:06d}"


def item_code(schedule_item_id: int) -> str:
    return f"DAY-{schedule_item_id:06d}"


def session_code(session_id: int) -> str:
    return f"SES-{session_id:06d}"
