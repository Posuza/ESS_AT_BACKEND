"""Attendance audit messages. Never include credentials or request bodies."""
from typing import Final

AT_CHECKIN: Final[str] = "[AT_CHECKIN] Check-in | result={result} | HTTP {status} | route={route}"
AT_CHECKOUT: Final[str] = "[AT_CHECKOUT] Check-out | result={result} | HTTP {status} | route={route}"
AT_READINESS: Final[str] = "[AT_READINESS] Readiness submission | result={result} | HTTP {status} | route={route}"
AT_MUTATION: Final[str] = "[AT_MUTATION] {method} {route} | result={result} | HTTP {status}"
AT_ACCESS_DENIED: Final[str] = "[AT_ACCESS_DENIED] {method} {route} | HTTP {status}"
AT_AUTH_FAILED: Final[str] = "[AT_AUTH_FAILED] {method} {route} | HTTP {status}"
AT_REQUEST_FAILED: Final[str] = "[AT_REQUEST_FAILED] {method} {route} | HTTP {status}"
AT_EMPLOYEE_REGISTERED: Final[str] = "[AT_EMPLOYEE_REGISTERED] Employee registered: {employee_code}"
