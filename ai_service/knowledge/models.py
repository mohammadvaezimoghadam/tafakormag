import array
from typing import List, Optional
from django.db import models


class KnowledgeDocument(models.Model):
    """
    Source-agnostic indexed knowledge unit for RAG and hybrid retrieval.
    Supports Quran ayahs today and Ganjoor poems / Tafakor topic posts in future phases.
    """

    SOURCE_QURAN = "quran"
    SOURCE_GANJOOR = "ganjoor"
    SOURCE_TOPIC_POST = "topic_post"
    SOURCE_CHOICES = [
        (SOURCE_QURAN, "Quran Ayah"),
        (SOURCE_GANJOOR, "Ganjoor Poem"),
        (SOURCE_TOPIC_POST, "Tafakor Topic Post"),
    ]

    id = models.BigAutoField(primary_key=True)
    source = models.CharField(max_length=32, choices=SOURCE_CHOICES, db_index=True)
    external_id = models.CharField(
        max_length=128,
        help_text="Canonical unique ID within source, e.g. '2:255' for Quran or 'post:42'",
    )
    topic_id = models.BigIntegerField(
        null=True,
        blank=True,
        db_index=True,
        help_text="Optional Tafakor Topic ID for topic-scoped retrieval",
    )
    title = models.CharField(max_length=255, blank=True, default="")
    content = models.TextField(help_text="Primary canonical text (e.g. Arabic Quran ayah)")
    secondary_content = models.TextField(
        blank=True,
        default="",
        help_text="Supporting text for search/display (e.g. Persian translation)",
    )
    normalized_content = models.TextField(
        blank=True,
        default="",
        db_index=True,
        help_text="Diacritic-stripped normalized text combining primary & secondary text",
    )
    metadata = models.JSONField(
        default=dict,
        blank=True,
        help_text="Structured source metadata (surah, ayah, global_number, juz, page, edition)",
    )
    content_hash = models.CharField(
        max_length=64,
        db_index=True,
        help_text="SHA-256 hash to skip re-embedding unchanged documents",
    )

    # Compact packed float32 vector storage (cross-DB compatible: SQLite & PostgreSQL)
    embedding_blob = models.BinaryField(null=True, blank=True)
    embedding_dim = models.PositiveIntegerField(default=0)
    embedding_model = models.CharField(max_length=128, blank=True, default="")

    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "ai_knowledge_documents"
        ordering = ["source", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["source", "external_id"],
                name="unique_knowledge_source_external_id",
            )
        ]
        indexes = [
            models.Index(fields=["source", "is_active"]),
            models.Index(fields=["source", "topic_id", "is_active"]),
            models.Index(fields=["source", "external_id"]),
        ]

    def __str__(self):
        return f"[{self.source}] {self.external_id} - {self.title[:40]}"

    def set_embedding(self, vector: List[float], model_name: str = "") -> None:
        arr = array.array("f", vector)
        self.embedding_blob = arr.tobytes()
        self.embedding_dim = len(vector)
        if model_name:
            self.embedding_model = model_name

    def get_embedding(self) -> Optional[List[float]]:
        if not self.embedding_blob:
            return None
        arr = array.array("f")
        arr.frombytes(self.embedding_blob)
        return list(arr)


class KnowledgeSyncState(models.Model):
    """Tracks synchronization and embedding progress per knowledge source."""

    source = models.CharField(max_length=32, unique=True)
    total_documents = models.PositiveIntegerField(default=0)
    embedded_documents = models.PositiveIntegerField(default=0)
    embedding_model = models.CharField(max_length=128, blank=True, default="")
    status = models.CharField(max_length=32, default="idle")
    details = models.JSONField(default=dict, blank=True)
    last_synced_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "ai_knowledge_sync_states"

    def __str__(self):
        return f"{self.source} ({self.embedded_documents}/{self.total_documents})"
