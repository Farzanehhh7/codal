"""Kept free of DRF view imports: DRF loads these classes from settings while it imports its own views."""
import secrets

from django.conf import settings
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import BasePermission


class ApiKeyOrOpen(BasePermission):
    """Requests must send CODAL_API_KEY in the X-API-Key header.

    Open access is a local-development convenience only (CODAL_API_ALLOW_OPEN,
    on by default only with DEBUG): without a key or that flag the API denies
    everything, and production settings refuse to start in that state.
    """

    def has_permission(self, request, view):
        key = getattr(settings, "CODAL_API_KEY", "")
        if not key:
            return bool(getattr(settings, "CODAL_API_ALLOW_OPEN", False))
        return secrets.compare_digest(request.headers.get("X-API-Key", "").encode(), key.encode())


class Pagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 500
