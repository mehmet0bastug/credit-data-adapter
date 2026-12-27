"""API key authentication. The key decides the tenant; nothing in the request can override it."""

import hashlib

from django.db import connection

from api.ops.http import ApiError

PUBLIC_PATHS = {"/healthz"}


class ApiKeyMiddleware:
    """Default is closed: a new route needs a key unless it is listed in PUBLIC_PATHS."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path not in PUBLIC_PATHS:
            tenant = resolve(request.headers.get("X-API-Key", ""))
            if tenant is None:
                return ApiError(401, "UNAUTHENTICATED", "a valid X-API-Key header is required").response()
            request.tenant = tenant
        return self.get_response(request)


def hash_key(key: str) -> str:
    # Keys are long random strings, so a fast hash is enough; there is nothing to brute-force.
    return hashlib.sha256(key.encode()).hexdigest()


def resolve(key: str) -> str | None:
    if not key:
        return None
    with connection.cursor() as cursor:
        cursor.execute("SELECT ops.resolve_api_key(%s)", [hash_key(key)])
        return cursor.fetchone()[0]
