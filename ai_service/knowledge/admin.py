from django.contrib import admin
from .models import KnowledgeDocument, KnowledgeSyncState


@admin.register(KnowledgeDocument)
class KnowledgeDocumentAdmin(admin.ModelAdmin):
    list_display = ("id", "source", "external_id", "title", "embedding_dim", "embedding_model", "is_active", "updated_at")
    list_filter = ("source", "is_active", "embedding_model")
    search_fields = ("external_id", "title", "normalized_content")
    readonly_fields = ("content_hash", "embedding_dim", "created_at", "updated_at")


@admin.register(KnowledgeSyncState)
class KnowledgeSyncStateAdmin(admin.ModelAdmin):
    list_display = ("source", "status", "embedded_documents", "total_documents", "embedding_model", "last_synced_at")
    readonly_fields = ("last_synced_at",)
