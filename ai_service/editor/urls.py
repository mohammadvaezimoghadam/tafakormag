from django.urls import path
from .views import EditorRefineView, EditorReviewView, EnrichWithQuranView, QuranSuggestView

urlpatterns = [
    path("editor/refine/", EditorRefineView.as_view(), name="editor-refine"),
    path("editor/review/", EditorReviewView.as_view(), name="editor-review"),
    path("editor/enrich-with-quran/", EnrichWithQuranView.as_view(), name="editor-enrich-quran"),
    path("quran/suggest/", QuranSuggestView.as_view(), name="quran-suggest"),
]
