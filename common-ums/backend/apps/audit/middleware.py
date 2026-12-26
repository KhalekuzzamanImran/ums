import uuid
from contextvars import ContextVar

request_context = ContextVar("audit_request_context", default=None)


class AuditContextMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        raw = request.headers.get("X-Request-ID")
        try:
            request_id = uuid.UUID(raw) if raw else uuid.uuid4()
        except ValueError:
            request_id = uuid.uuid4()
        request.request_id = request_id
        token = request_context.set(
            {
                "request_id": request_id,
                "source_ip": request.META.get("REMOTE_ADDR"),
                "user_agent": request.META.get("HTTP_USER_AGENT", "")[:1000],
            }
        )
        try:
            response = self.get_response(request)
            response["X-Request-ID"] = str(request_id)
            return response
        finally:
            request_context.reset(token)
