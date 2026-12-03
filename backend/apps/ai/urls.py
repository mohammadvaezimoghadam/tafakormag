from django.urls import path
from .views import (
    EditorAIEnrichQuranView,
    EditorAIQuranSuggestView,
    EditorAIRefineView,
    EditorAIReviewView,
    EditorAIStatusView,
)

urlpatterns = [
    path("editor/status/", EditorAIStatusView.as_view(), name="ai-editor-status"),
    path("editor/refine/", EditorAIRefineView.as_view(), name="ai-editor-refine"),
    path("editor/review/", EditorAIReviewView.as_view(), name="ai-editor-review"),
    path("editor/quran-suggest/", EditorAIQuranSuggestView.as_view(), name="ai-editor-quran-suggest"),
    path("editor/enrich-with-quran/", EditorAIEnrichQuranView.as_view(), name="ai-editor-enrich-quran"),
]
