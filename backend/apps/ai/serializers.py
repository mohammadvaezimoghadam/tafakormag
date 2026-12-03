from rest_framework import serializers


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
    selected_text = serializers.CharField(required=False, allow_blank=True, max_length=4000, default="")
    stream = serializers.BooleanField(required=False, default=False)


class GatewayReviewRequestSerializer(serializers.Serializer):
    text = serializers.CharField(required=True, allow_blank=False, max_length=12000)
    selected_text = serializers.CharField(required=False, allow_blank=True, max_length=4000, default="")
    topic_id = serializers.IntegerField(required=False, allow_null=True, default=None)
    check_citations = serializers.BooleanField(required=False, default=True)
    limit = serializers.IntegerField(required=False, min_value=1, max_value=12, default=6)
    translation_edition_id = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, max_length=64, default=None
    )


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
