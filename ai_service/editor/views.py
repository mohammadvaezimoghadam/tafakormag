import json

from django.http import StreamingHttpResponse
from rest_framework import status
from rest_framework.renderers import BaseRenderer, JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView


class ServerSentEventRenderer(BaseRenderer):
    """Allows DRF content negotiation to accept `Accept: text/event-stream`."""

    media_type = "text/event-stream"
    format = "txt"
    charset = "utf-8"

    def render(self, data, accepted_media_type=None, renderer_context=None):
        if data is None:
            return b""
        if isinstance(data, (dict, list)):
            return json.dumps(data, ensure_ascii=False).encode(self.charset)
        return data

from editor.serializers import (
    EditorRefineRequestSerializer,
    EditorReviewRequestSerializer,
    EnrichWithQuranRequestSerializer,
    QuranSuggestRequestSerializer,
)
from editor.services.editor_service import EditorAIService, EditorServiceError


class EditorRefineView(APIView):
    """
    POST /v1/editor/refine/
    Supports proofread, tone shift, continue writing, post polishing, and summarization.
    Returns SSE stream when stream=True, or JSON response otherwise.
    """

    renderer_classes = [JSONRenderer, ServerSentEventRenderer]

    def post(self, request):
        serializer = EditorRefineRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        llm_providers = data.get("llm_providers") or None

        if data.get("stream"):
            sse_stream = EditorAIService.stream_refine_sse(
                action=data["action"],
                text=data["text"],
                tone=data.get("tone"),
                topic_title=data.get("topic_title", ""),
                topic_description=data.get("topic_description", ""),
                selected_text=data.get("selected_text", ""),
                llm_providers=llm_providers,
            )
            response = StreamingHttpResponse(
                sse_stream, content_type="text/event-stream; charset=utf-8"
            )
            response["Cache-Control"] = "no-cache"
            response["X-Accel-Buffering"] = "no"
            return response

        try:
            result = EditorAIService.refine(
                action=data["action"],
                text=data["text"],
                tone=data.get("tone"),
                topic_title=data.get("topic_title", ""),
                topic_description=data.get("topic_description", ""),
                selected_text=data.get("selected_text", ""),
                llm_providers=llm_providers,
            )
            return Response(result, status=status.HTTP_200_OK)
        except EditorServiceError as exc:
            return Response({"detail": exc.message, "code": exc.code}, status=exc.status_code)


class QuranSuggestView(APIView):
    """
    POST /v1/quran/suggest/
    Smart hybrid Quran lookup for the editor (zero hallucination: text always from DB).
    """

    def post(self, request):
        serializer = QuranSuggestRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        result = EditorAIService.suggest_quran(
            query=data["query"],
            limit=data["limit"],
            use_embeddings=data["use_embeddings"],
            llm_providers=data.get("llm_providers") or None,
            embedding_provider=data.get("embedding_provider"),
        )
        return Response(result, status=status.HTTP_200_OK)


class EnrichWithQuranView(APIView):
    """
    POST /v1/editor/enrich-with-quran/
    Suggests authentic Quran ayahs relevant to a user's draft text.
    """

    def post(self, request):
        serializer = EnrichWithQuranRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        try:
            result = EditorAIService.enrich_with_quran(
                text=data["text"],
                limit=data["limit"],
                use_embeddings=data["use_embeddings"],
                explain=data["explain"],
                llm_providers=data.get("llm_providers") or None,
                embedding_provider=data.get("embedding_provider"),
            )
            return Response(result, status=status.HTTP_200_OK)
        except EditorServiceError as exc:
            return Response({"detail": exc.message, "code": exc.code}, status=exc.status_code)


class EditorReviewView(APIView):
    """
    POST /v1/editor/review/
    Structured M1-style inline critique items + verified Quran citations from RAG.
    """

    def post(self, request):
        serializer = EditorReviewRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        try:
            result = EditorAIService.review(
                text=data["text"],
                selected_text=data.get("selected_text", ""),
                topic_title=data.get("topic_title", ""),
                topic_description=data.get("topic_description", ""),
                check_citations=data["check_citations"],
                limit=data["limit"],
                use_embeddings=data["use_embeddings"],
                llm_providers=data.get("llm_providers") or None,
                embedding_provider=data.get("embedding_provider"),
            )
            return Response(result, status=status.HTTP_200_OK)
        except EditorServiceError as exc:
            return Response({"detail": exc.message, "code": exc.code}, status=exc.status_code)
