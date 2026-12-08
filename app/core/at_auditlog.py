"""Request audit middleware and public Attendance logger."""
from fastapi import Request
from starlette.concurrency import run_in_threadpool
from app.core.audit_logger import (at_auditlog, audit_event, set_audit_context,
                                   clear_audit_context, flush_audit_entries,
                                   _extract_request_context)
from app.core.registries.service import at_audit_message as messages


def dedicated_history(func):
    """The successful mutation records its own history; do not duplicate it."""
    func.__at_dedicated_history__ = True
    return func


def should_emit_request_audit(endpoint, status):
    # Failure/security events remain useful even for dedicated-history routes.
    return not (200 <= status < 300 and getattr(endpoint, "__at_dedicated_history__", False))


class AuditContextMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request = Request(scope)
        request.state.at_audit_pending = []
        set_audit_context(request=request, user_name="SYSTEM")
        status = 500

        async def capture(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, capture)
        finally:
            try:
                route = scope.get("route")
                # Only route templates, never raw paths, query strings or bodies.
                route_path = getattr(route, "path", "unmatched")
                endpoint = scope.get("endpoint")
                template = getattr(endpoint, "__at_audit_event__", None)
                method = scope.get("method", "UNKNOWN")
                identity = request.state.at_audit_identity
                result = "SUCCESS" if 200 <= status < 300 else "FAILED"
                if template is None:
                    if status == 401:
                        template = messages.AT_AUTH_FAILED
                    elif status == 403:
                        template = messages.AT_ACCESS_DENIED
                    elif status >= 500 and route is not None:
                        template = messages.AT_REQUEST_FAILED
                    elif identity[1] and method in {"POST", "PUT", "PATCH", "DELETE"}:
                        template = messages.AT_MUTATION
                if template and should_emit_request_audit(endpoint, status):
                    at_auditlog.log(action=template.format(method=method, route=route_path, status=status, result=result), request=request)
                await run_in_threadpool(flush_audit_entries, request.state.at_audit_pending)
            finally:
                clear_audit_context()
