from __future__ import annotations

from app.core.registries import dependencies_message as messages

import re

from fastapi import HTTPException, Request
from jose import JWTError, jwt

from app.core.config import settings

EMPLOYEE_CODE_PATTERN = re.compile(r"^[A-Za-z0-9]{6}$")


def extract_actor_employee_code(request: Request) -> str:
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        token_value = auth[7:].strip()
        try:
            payload = jwt.decode(
                token_value,
                settings.JWT_SECRET_KEY,
                algorithms=[settings.JWT_ALGORITHM],
            )
            employee_code = payload.get("sub")
            if isinstance(employee_code, str) and EMPLOYEE_CODE_PATTERN.fullmatch(employee_code):
                return employee_code
        except JWTError:
            pass
        raise HTTPException(status_code=401, detail=messages.INVALID_ACTOR_SESSION)

    raise HTTPException(
        status_code=401,
        detail=messages.MISSING_ACTOR_SESSION,
    )
