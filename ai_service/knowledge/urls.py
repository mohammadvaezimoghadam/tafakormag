from django.urls import path
from .views import (
    HealthView,
    KnowledgeIngestView,
    KnowledgeSearchView,
    KnowledgeStatsView,
    SyncQuranIndexView,
)

urlpatterns = [
    path("health/", HealthView.as_view(), name="ai-health"),
    path("knowledge/search/", KnowledgeSearchView.as_view(), name="knowledge-search"),
    path("knowledge/ingest/", KnowledgeIngestView.as_view(), name="knowledge-ingest"),
    path("knowledge/sync-quran/", SyncQuranIndexView.as_view(), name="knowledge-sync-quran"),
    path("knowledge/stats/", KnowledgeStatsView.as_view(), name="knowledge-stats"),
]
