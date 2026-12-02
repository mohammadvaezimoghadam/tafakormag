from rest_framework import serializers
from knowledge.models import KnowledgeDocument


class RuntimeProviderConfigSerializer(serializers.Serializer):
    """Write-only internal provider config forwarded from Tafakor Admin DB."""

    name = serializers.CharField(required=False, allow_blank=True, max_length=120, default="")
    api_key = serializers.CharField(required=True, allow_blank=False, max_length=500, write_only=True)
    base_url = serializers.CharField(required=False, allow_blank=True, max_length=300, default="")
    model = serializers.CharField(required=True, allow_blank=False, max_length=200)
    fallback_models = serializers.ListField(
        child=serializers.CharField(max_length=200),
        required=False,
        default=list,
    )
    timeout = serializers.IntegerField(required=False, min_value=3, max_value=120, default=25)


class KnowledgeSearchRequestSerializer(serializers.Serializer):
    query = serializers.CharField(required=True, allow_blank=False, max_length=1000)
    sources = serializers.ListField(
        child=serializers.ChoiceField(choices=[c[0] for c in KnowledgeDocument.SOURCE_CHOICES]),
        required=False,
        default=[KnowledgeDocument.SOURCE_QURAN],
    )
    limit = serializers.IntegerField(required=False, min_value=1, max_value=25, default=5)
    topic_id = serializers.IntegerField(required=False, allow_null=True, default=None)
    use_embeddings = serializers.BooleanField(required=False, default=True)
    embedding_provider = RuntimeProviderConfigSerializer(required=False, allow_null=True, default=None)


class IngestDocumentItemSerializer(serializers.Serializer):
    source = serializers.ChoiceField(choices=[c[0] for c in KnowledgeDocument.SOURCE_CHOICES])
    external_id = serializers.CharField(max_length=128)
    topic_id = serializers.IntegerField(required=False, allow_null=True, default=None)
    title = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    content = serializers.CharField(required=True, allow_blank=False)
    secondary_content = serializers.CharField(required=False, allow_blank=True, default="")
    metadata = serializers.DictField(required=False, default=dict)
    is_active = serializers.BooleanField(required=False, default=True)


class KnowledgeIngestRequestSerializer(serializers.Serializer):
    documents = IngestDocumentItemSerializer(many=True, allow_empty=False)
    generate_embeddings = serializers.BooleanField(required=False, default=True)
    force_reembed = serializers.BooleanField(required=False, default=False)
    embedding_provider = RuntimeProviderConfigSerializer(required=False, allow_null=True, default=None)


class SyncQuranRequestSerializer(serializers.Serializer):
    sample = serializers.BooleanField(required=False, default=False)
    force = serializers.BooleanField(required=False, default=False)
    skip_embeddings = serializers.BooleanField(required=False, default=False)
    batch_size = serializers.IntegerField(required=False, min_value=10, max_value=500, default=100)
    embedding_provider = RuntimeProviderConfigSerializer(required=False, allow_null=True, default=None)
