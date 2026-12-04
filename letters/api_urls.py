from django.urls import path
from rest_framework.routers import DefaultRouter

from . import api_views

router = DefaultRouter()
router.register("snapshots", api_views.SnapshotViewSet, basename="snapshot")
router.register("letters", api_views.LetterViewSet, basename="letter")

urlpatterns = [
    path("symbols/", api_views.SymbolList.as_view(), name="symbols"),
    path("health/", api_views.health, name="health"),
] + router.urls
