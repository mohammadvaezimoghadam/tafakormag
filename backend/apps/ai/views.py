import json

from django.http import StreamingHttpResponse
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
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

from .serializers import (
    GatewayEnrichQuranRequestSerializer,
    GatewayQuranSuggestRequestSerializer,
    GatewayRefineRequestSerializer,
    GatewayReviewRequestSerializer,
)
from .services import EditorAIGatewayError, EditorAIGatewayService


def _gateway_error_response(exc: EditorAIGatewayError) -> Response:
    return Response(
        {"detail": exc.message, "code": exc.code},
        status=exc.status_code,
    )


class EditorAIStatusView(APIView):
    """GET /api/ai/editor/status/ - Returns user's AI editor quota & free/VIP status."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(
            EditorAIGatewayService.get_user_access_status(request.user),
            status=status.HTTP_200_OK,
        )


class EditorAIRefineView(APIView):
    """POST /api/ai/editor/refine/ - Authenticated proxy for AI text refinement & SSE."""
    permission_classes = [IsAuthenticated]
    renderer_classes = [JSONRenderer, ServerSentEventRenderer]

    def post(self, request):
        serializer = GatewayRefineRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        try:
            if data.get("stream"):
                stream_gen = EditorAIGatewayService.stream_refine(
                    user=request.user,
                    action=data["action"],
                    text=data["text"],
                    tone=data.get("tone"),
                    topic_id=data.get("topic_id"),
                    selected_text=data.get("selected_text", ""),
                )
                response = StreamingHttpResponse(
                    stream_gen, content_type="text/event-stream; charset=utf-8"
                )
                response["Cache-Control"] = "no-cache"
                response["X-Accel-Buffering"] = "no"
                return response

            result = EditorAIGatewayService.refine(
                user=request.user,
                action=data["action"],
                text=data["text"],
                tone=data.get("tone"),
                topic_id=data.get("topic_id"),
                selected_text=data.get("selected_text", ""),
            )
            return Response(result, status=status.HTTP_200_OK)
        except EditorAIGatewayError as exc:
            return _gateway_error_response(exc)


class EditorAIQuranSuggestView(APIView):
    """POST /api/ai/editor/quran-suggest/ - Smart Quran lookup hydrated with local edition."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = GatewayQuranSuggestRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        try:
            result = EditorAIGatewayService.suggest_quran(
                user=request.user,
                query=data["query"],
                limit=data["limit"],
                translation_edition_id=data.get("translation_edition_id") or None,
            )
            return Response(result, status=status.HTTP_200_OK)
        except EditorAIGatewayError as exc:
            return _gateway_error_response(exc)


class EditorAIEnrichQuranView(APIView):
    """POST /api/ai/editor/enrich-with-quran/ - Suggests relevant ayahs for a draft."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = GatewayEnrichQuranRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        try:
            result = EditorAIGatewayService.enrich_with_quran(
                user=request.user,
                text=data["text"],
                limit=data["limit"],
                explain=data["explain"],
                translation_edition_id=data.get("translation_edition_id") or None,
            )
            return Response(result, status=status.HTTP_200_OK)
        except EditorAIGatewayError as exc:
            return _gateway_error_response(exc)


class EditorAIReviewView(APIView):
    """POST /api/ai/editor/review/ - Structured M1-style review items & Quran citations."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = GatewayReviewRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        try:
            result = EditorAIGatewayService.review(
                user=request.user,
                text=data["text"],
                selected_text=data.get("selected_text", ""),
                topic_id=data.get("topic_id"),
                check_citations=data["check_citations"],
                limit=data["limit"],
                translation_edition_id=data.get("translation_edition_id") or None,
            )
            return Response(result, status=status.HTTP_200_OK)
        except EditorAIGatewayError as exc:
            return _gateway_error_response(exc)
