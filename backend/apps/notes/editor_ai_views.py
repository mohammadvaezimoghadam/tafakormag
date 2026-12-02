from django.http import StreamingHttpResponse
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .editor_ai_service import EditorAIGatewayError, EditorAIGatewayService


class GatewayRefineRequestSerializer(serializers.Serializer):
    action = serializers.ChoiceField(
        choices=["proofread", "tone", "continue", "polish_post", "summarize"]
    )
    text = serializers.CharField(required=True, allow_blank=False, max_length=12000)
    tone = serializers.ChoiceField(
        choices=["literary", "educational", "concise", "friendly", "formal"],
        required=False,
        allow_null=True,
        default=None,
    )
    topic_id = serializers.IntegerField(required=False, allow_null=True, default=None)
    stream = serializers.BooleanField(required=False, default=False)


class GatewayQuranSuggestRequestSerializer(serializers.Serializer):
    query = serializers.CharField(required=True, allow_blank=False, max_length=1000)
    limit = serializers.IntegerField(required=False, min_value=1, max_value=20, default=5)
    translation_edition_id = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, max_length=64, default=None
    )


class GatewayEnrichQuranRequestSerializer(serializers.Serializer):
    text = serializers.CharField(required=True, allow_blank=False, max_length=12000)
    limit = serializers.IntegerField(required=False, min_value=1, max_value=10, default=3)
    explain = serializers.BooleanField(required=False, default=True)
    translation_edition_id = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, max_length=64, default=None
    )


def _gateway_error_response(exc: EditorAIGatewayError) -> Response:
    return Response(
        {"detail": exc.message, "code": exc.code},
        status=exc.status_code,
    )


class EditorAIStatusView(APIView):
    """GET /api/notes/editor-ai/status/ - Returns user's AI editor quota & free/VIP status."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(
            EditorAIGatewayService.get_user_access_status(request.user),
            status=status.HTTP_200_OK,
        )


class EditorAIRefineView(APIView):
    """POST /api/notes/editor-ai/refine/ - Authenticated proxy for AI text refinement & SSE."""
    permission_classes = [IsAuthenticated]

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
                )
                response = StreamingHttpResponse(stream_gen, content_type="text/event-stream")
                response["Cache-Control"] = "no-cache"
                response["X-Accel-Buffering"] = "no"
                return response

            result = EditorAIGatewayService.refine(
                user=request.user,
                action=data["action"],
                text=data["text"],
                tone=data.get("tone"),
                topic_id=data.get("topic_id"),
            )
            return Response(result, status=status.HTTP_200_OK)
        except EditorAIGatewayError as exc:
            return _gateway_error_response(exc)


class EditorAIQuranSuggestView(APIView):
    """POST /api/notes/editor-ai/quran-suggest/ - Smart Quran lookup hydrated with local edition."""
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
    """POST /api/notes/editor-ai/enrich-with-quran/ - Suggests relevant ayahs for a draft."""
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
