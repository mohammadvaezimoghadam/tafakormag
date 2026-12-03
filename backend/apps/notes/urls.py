from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    PostViewSet, TopicViewSet, ImportTaskViewSet, TopicFAQViewSet,
    PostEditProposalViewSet, PostEditHistoryViewSet
)
from apps.ai.views import (
    EditorAIStatusView,
    EditorAIRefineView,
    EditorAIReviewView,
    EditorAIQuranSuggestView,
    EditorAIEnrichQuranView,
)

router = DefaultRouter()
router.register(r'topics', TopicViewSet, basename='topic')
router.register(r'import-tasks', ImportTaskViewSet, basename='import-task')
router.register(r'faqs', TopicFAQViewSet, basename='faq')
router.register(r'editorial/proposals', PostEditProposalViewSet, basename='editorial-proposal')
router.register(r'editorial/history', PostEditHistoryViewSet, basename='editorial-history')
router.register(r'', PostViewSet, basename='post')

urlpatterns = [
    path('editor-ai/status/', EditorAIStatusView.as_view(), name='editor-ai-status'),
    path('editor-ai/refine/', EditorAIRefineView.as_view(), name='editor-ai-refine'),
    path('editor-ai/review/', EditorAIReviewView.as_view(), name='editor-ai-review'),
    path('editor-ai/quran-suggest/', EditorAIQuranSuggestView.as_view(), name='editor-ai-quran-suggest'),
    path('editor-ai/enrich-with-quran/', EditorAIEnrichQuranView.as_view(), name='editor-ai-enrich-quran'),
    path('', include(router.urls)),
]