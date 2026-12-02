import hmac
from django.conf import settings
from rest_framework.permissions import BasePermission


class HasServiceAPIKey(BasePermission):
    """
    Validates internal service-to-service requests using the X-Service-Key header
    (or Authorization: Bearer <key>). Fail-closed if AI_SERVICE_API_KEY is unset.
    """

    message = "Invalid or missing service API key."

    def has_permission(self, request, view):
        expected = getattr(settings, "AI_SERVICE_API_KEY", "") or ""
        if not expected:
            return False

        provided = request.headers.get("X-Service-Key", "")
        if not provided:
            auth_header = request.headers.get("Authorization", "")
            if auth_header.lower().startswith("bearer "):
                provided = auth_header[7:].strip()

        if not provided:
            return False

        return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))
