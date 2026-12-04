"""Kept free of DRF view imports: DRF loads these classes from settings while it imports its own views."""
import secrets

from django.conf import settings
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import BasePermission


class ApiKeyOrOpen(BasePermission):
    """If CODAL_API_KEY is set, requests must send it in the X-API-Key header."""

    def has_permission(self, request, view):
        key = getattr(settings, "CODAL_API_KEY", "")
        if not key:
            return True
        return secrets.compare_digest(request.headers.get("X-API-Key", "").encode(), key.encode())


class Pagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 500
