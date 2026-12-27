"""Request parsing and the single error format: {"error": {"code", "message"}}."""

import json
import logging
import uuid
from dataclasses import dataclass

from django.core.exceptions import BadRequest, SuspiciousOperation
from django.http import JsonResponse, UnreadablePostError
from django.http.multipartparser import MultiPartParserError

from adapter.contracts import DATASETS, LOAN_TYPES

log = logging.getLogger(__name__)


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message

    def response(self) -> JsonResponse:
        return JsonResponse({"error": {"code": self.code, "message": self.message}}, status=self.status)


class ErrorMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, error):
        if isinstance(error, ApiError):
            return error.response()
        if isinstance(error, BadRequest | SuspiciousOperation | UnreadablePostError | MultiPartParserError):
            return bad_request(request)
        log.error("unhandled error path=%s type=%s", request.path, type(error).__name__, exc_info=error)
        return ApiError(500, "INTERNAL", "unexpected error").response()


def bad_request(request, exception=None):
    return ApiError(400, "BAD_REQUEST", "the request could not be read").response()


def not_found(request, exception=None):
    return ApiError(404, "NOT_FOUND", "not found").response()


def server_error(request):
    return ApiError(500, "INTERNAL", "unexpected error").response()


def methods(**handlers):
    """Dispatch by HTTP method: methods(GET=list_syncs, POST=start_sync)."""

    def view(request, **kwargs):
        handler = handlers.get(request.method)
        if handler is None:
            raise ApiError(405, "METHOD_NOT_ALLOWED", "this method is not supported here")
        return handler(request, **kwargs)

    return view


@dataclass(frozen=True)
class Scope:
    tenant: str
    loan_type: str


def check_tenant(request, params) -> None:
    if not params.get("tenant_id"):
        raise ApiError(400, "MISSING_PARAMETER", "tenant_id is required")
    if params["tenant_id"] != request.tenant:
        # Same answer for existing and unknown tenants.
        raise ApiError(403, "FORBIDDEN", "this API key has no access to the requested tenant")


def scope(request, params) -> Scope:
    """The tenant always comes from the API key; the parameter may only repeat it."""
    loan_type = params.get("loan_type")
    if not params.get("tenant_id") or not loan_type:
        raise ApiError(400, "MISSING_PARAMETER", "tenant_id and loan_type are required")
    check_tenant(request, params)
    if loan_type not in LOAN_TYPES:
        raise ApiError(400, "INVALID_PARAMETER", "loan_type must be RETAIL or COMMERCIAL")
    return Scope(request.tenant, loan_type)


def choice(params, name: str, allowed, default=None):
    value = params.get(name) or default
    if value is not None and value not in allowed:
        raise ApiError(400, "INVALID_PARAMETER", f"{name} must be one of: {', '.join(allowed)}")
    return value


def dataset(params) -> str:
    return choice(params, "dataset", DATASETS, default="credits")


def limit(params, default: int, maximum: int) -> int:
    value = params.get("limit") or str(default)
    if not value.isascii() or not value.isdigit() or not 1 <= int(value) <= maximum:
        raise ApiError(400, "INVALID_PARAMETER", f"limit must be between 1 and {maximum}")
    return int(value)


def optional_uuid(params, name: str) -> str | None:
    value = params.get(name)
    try:
        return str(uuid.UUID(value)) if value else None
    except ValueError:
        raise ApiError(400, "INVALID_PARAMETER", f"{name} must be a UUID") from None


def json_body(request) -> dict:
    try:
        body = json.loads(request.body)
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise ApiError(400, "INVALID_BODY", "the body must be a JSON object")
    return body
