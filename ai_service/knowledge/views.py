from django.db import connection
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import KnowledgeDocument, KnowledgeSyncState
from .serializers import (
    KnowledgeIngestRequestSerializer,
    KnowledgeSearchRequestSerializer,
    SyncQuranRequestSerializer,
)
from .services.embedding_client import EmbeddingClient
from .services.ingestion_service import KnowledgeIngestionService
from .services.quran_sync_service import sync_quran_dataset
from .services.search_service import HybridKnowledgeSearchService


class HealthView(APIView):
    """Public liveness/readiness endpoint for Docker healthchecks & monitoring."""

    permission_classes = [AllowAny]

    def get(self, request):
        db_ok = False
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                db_ok = True
        except Exception:
            db_ok = False

        states = list(
            KnowledgeSyncState.objects.values(
                "source", "total_documents", "embedded_documents", "status", "last_synced_at"
            )
        )
        return Response(
            {
                "service": "tafakor-ai-service",
                "status": "healthy" if db_ok else "degraded",
                "database": db_ok,
                "embedding_configured": EmbeddingClient.is_configured(),
                "sources": states,
            },
            status=status.HTTP_200_OK if db_ok else status.HTTP_503_SERVICE_UNAVAILABLE,
        )


class KnowledgeSearchView(APIView):
    """Hybrid search endpoint (Direct Reference + Normalized Lexical + Semantic Vector)."""

    def post(self, request):
        serializer = KnowledgeSearchRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        result = HybridKnowledgeSearchService.search(
            query=data["query"],
            sources=data["sources"],
            limit=data["limit"],
            topic_id=data["topic_id"],
            use_embeddings=data["use_embeddings"],
            embedding_provider=data.get("embedding_provider"),
        )
        return Response(result, status=status.HTTP_200_OK)


class KnowledgeIngestView(APIView):
    """Batch upsert endpoint for syncing documents from backend or external pipelines."""

    def post(self, request):
        serializer = KnowledgeIngestRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        stats = KnowledgeIngestionService.upsert_documents(
            documents=data["documents"],
            generate_embeddings=data["generate_embeddings"],
            force_reembed=data["force_reembed"],
            embedding_provider=data.get("embedding_provider"),
        )
        return Response(stats, status=status.HTTP_200_OK)


class SyncQuranIndexView(APIView):
    """Triggers Quran dataset indexing & embedding using Admin-configured or .env provider."""

    def post(self, request):
        serializer = SyncQuranRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        try:
            stats = sync_quran_dataset(
                sample=data["sample"],
                force=data["force"],
                skip_embeddings=data["skip_embeddings"],
                skip_embeddings_if_unconfigured=not data.get("embedding_provider"),
                batch_size=data["batch_size"],
                embedding_provider=data.get("embedding_provider"),
            )
            return Response(stats, status=status.HTTP_200_OK)
        except FileNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


class KnowledgeStatsView(APIView):
    """Returns indexed document counts and sync status across knowledge sources."""

    def get(self, request):
        states = list(KnowledgeSyncState.objects.values())
        active_quran_count = KnowledgeDocument.objects.filter(
            source=KnowledgeDocument.SOURCE_QURAN, is_active=True
        ).count()
        return Response(
            {
                "active_quran_documents": active_quran_count,
                "embedding_configured": EmbeddingClient.is_configured(),
                "sync_states": states,
            },
            status=status.HTTP_200_OK,
        )
