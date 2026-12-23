from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from time import sleep
from unittest.mock import patch

from app.core import audit_logger as audit_module
import importlib

logger = importlib.import_module("app.core.audit_logger")


def test_audit_writes_are_serialized():
    active = 0
    peak = 0
    completed = []
    guard = Lock()

    def write(payload):
        nonlocal active, peak
        with guard:
            active += 1
            peak = max(peak, active)
        sleep(0.005)
        with guard:
            completed.append(payload)
            active -= 1

    with patch.object(logger._service, "create", side_effect=write):
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(logger._persist_audit, range(32)))
    assert peak == 1
    assert sorted(completed) == list(range(32))


def test_audit_failure_does_not_block_next_entry():
    with patch.object(logger._service, "create", side_effect=[RuntimeError("test failure"), None]) as write:
        logger.flush_audit_entries(["first", "second"])
    assert write.call_count == 2
