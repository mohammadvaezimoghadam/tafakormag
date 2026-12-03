from rest_framework import serializers
from editor.services.prompts import ACTION_SYSTEM_SPECS, TONE_INSTRUCTIONS
from knowledge.serializers import RuntimeProviderConfigSerializer


class EditorRefineRequestSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=list(ACTION_SYSTEM_SPECS.keys()))
    text = serializers.CharField(required=True, allow_blank=False, max_length=12000)
    tone = serializers.ChoiceField(
        choices=list(TONE_INSTRUCTIONS.keys()),
        required=False,
        allow_null=True,
        default=None,
    )
    topic_title = serializers.CharField(required=False, allow_blank=True, max_length=255, default="")
    topic_description = serializers.CharField(required=False, allow_blank=True, max_length=1000, default="")
    selected_text = serializers.CharField(required=False, allow_blank=True, max_length=4000, default="")
    stream = serializers.BooleanField(required=False, default=False)
    llm_providers = RuntimeProviderConfigSerializer(many=True, required=False, default=list)


class EditorReviewRequestSerializer(serializers.Serializer):
    text = serializers.CharField(required=True, allow_blank=False, max_length=12000)
    selected_text = serializers.CharField(required=False, allow_blank=True, max_length=4000, default="")
    topic_title = serializers.CharField(required=False, allow_blank=True, max_length=255, default="")
    topic_description = serializers.CharField(required=False, allow_blank=True, max_length=1000, default="")
    check_citations = serializers.BooleanField(required=False, default=True)
    limit = serializers.IntegerField(required=False, min_value=1, max_value=12, default=6)
    use_embeddings = serializers.BooleanField(required=False, default=True)
    llm_providers = RuntimeProviderConfigSerializer(many=True, required=False, default=list)
    embedding_provider = RuntimeProviderConfigSerializer(required=False, allow_null=True, default=None)


class QuranSuggestRequestSerializer(serializers.Serializer):
    query = serializers.CharField(required=True, allow_blank=False, max_length=1000)
    limit = serializers.IntegerField(required=False, min_value=1, max_value=20, default=5)
    use_embeddings = serializers.BooleanField(required=False, default=True)
    llm_providers = RuntimeProviderConfigSerializer(many=True, required=False, default=list)
    embedding_provider = RuntimeProviderConfigSerializer(required=False, allow_null=True, default=None)


class EnrichWithQuranRequestSerializer(serializers.Serializer):
    text = serializers.CharField(required=True, allow_blank=False, max_length=12000)
    limit = serializers.IntegerField(required=False, min_value=1, max_value=10, default=3)
    use_embeddings = serializers.BooleanField(required=False, default=True)
    explain = serializers.BooleanField(required=False, default=True)
    llm_providers = RuntimeProviderConfigSerializer(many=True, required=False, default=list)
    embedding_provider = RuntimeProviderConfigSerializer(required=False, allow_null=True, default=None)
