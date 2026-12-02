"""
Document ingestion and incremental embedding service for ai_service.
Skips unchanged documents using content_hash and updates vector caches atomically.
"""
import logging
import time
from typing import Any, Dict, List, Optional
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from knowledge.models import KnowledgeDocument, KnowledgeSyncState
from .embedding_client import EmbeddingClient, EmbeddingClientError
from .normalizer import compute_content_hash, normalize_text
from .search_service import invalidate_vector_cache

logger = logging.getLogger(__name__)


class KnowledgeIngestionService:
    @classmethod
    def upsert_documents(
        cls,
        documents: List[Dict[str, Any]],
        generate_embeddings: bool = True,
        batch_size: int = 100,
        force_reembed: bool = False,
        embedding_provider: Optional[Dict[str, Any]] = None,
        inter_batch_delay: float = 0.0,
        max_retries: int = 4,
    ) -> Dict[str, Any]:
        if not documents:
            return {
                "created": 0,
                "updated": 0,
                "unchanged": 0,
                "embedded": 0,
                "embedding_errors": 0,
            }

        created = 0
        updated = 0
        unchanged = 0
        embedded = 0
        embedding_errors = 0

        resolved_emb = EmbeddingClient.resolve_provider(embedding_provider)
        embedding_model = resolved_emb["model"]
        can_embed = generate_embeddings and EmbeddingClient.is_configured(embedding_provider)

        sources_touched = set()
        docs_needing_embedding: List[KnowledgeDocument] = []

        # Deduplicate input batch by (source, external_id) keeping latest payload
        deduped: Dict[tuple, Dict[str, Any]] = {}
        for item in documents:
            key = (item["source"], item["external_id"])
            deduped[key] = item
            sources_touched.add(item["source"])

        existing_map: Dict[tuple, KnowledgeDocument] = {}
        for src in sources_touched:
            ext_ids = [ext for (s, ext) in deduped.keys() if s == src]
            qs = KnowledgeDocument.objects.filter(source=src)
            if len(ext_ids) <= 500:
                qs = qs.filter(external_id__in=ext_ids)
            for doc in qs:
                existing_map[(doc.source, doc.external_id)] = doc

        to_create: List[KnowledgeDocument] = []
        to_update: List[KnowledgeDocument] = []
        now = timezone.now()

        for (src, ext_id), item in deduped.items():
            content = item.get("content", "")
            secondary = item.get("secondary_content", "")
            title = item.get("title", "")
            topic_id = item.get("topic_id")
            metadata = item.get("metadata") or {}
            is_active = item.get("is_active", True)

            norm_combined = normalize_text(f"{title} {content} {secondary}")
            c_hash = compute_content_hash(title, content, secondary, str(topic_id or ""))

            existing = existing_map.get((src, ext_id))

            if existing is None:
                doc = KnowledgeDocument(
                    source=src,
                    external_id=ext_id,
                    topic_id=topic_id,
                    title=title,
                    content=content,
                    secondary_content=secondary,
                    normalized_content=norm_combined,
                    metadata=metadata,
                    content_hash=c_hash,
                    is_active=is_active,
                )
                to_create.append(doc)
                created += 1
                if is_active:
                    docs_needing_embedding.append(doc)
            else:
                changed = (
                    existing.content_hash != c_hash
                    or existing.metadata != metadata
                    or existing.is_active != is_active
                )
                if changed:
                    existing.topic_id = topic_id
                    existing.title = title
                    existing.content = content
                    existing.secondary_content = secondary
                    existing.normalized_content = norm_combined
                    existing.metadata = metadata
                    existing.content_hash = c_hash
                    existing.is_active = is_active
                    existing.updated_at = now
                    to_update.append(existing)
                    updated += 1
                else:
                    unchanged += 1

                needs_vec = (
                    force_reembed
                    or changed
                    or existing.embedding_dim == 0
                    or not existing.embedding_blob
                    or (embedding_model and existing.embedding_model != embedding_model)
                )
                if needs_vec and existing.is_active:
                    docs_needing_embedding.append(existing)

        with transaction.atomic():
            if to_create:
                KnowledgeDocument.objects.bulk_create(to_create, batch_size=500)
            if to_update:
                KnowledgeDocument.objects.bulk_update(
                    to_update,
                    fields=[
                        "topic_id",
                        "title",
                        "content",
                        "secondary_content",
                        "normalized_content",
                        "metadata",
                        "content_hash",
                        "is_active",
                        "updated_at",
                    ],
                    batch_size=500,
                )

        if can_embed and docs_needing_embedding:
            for idx in range(0, len(docs_needing_embedding), batch_size):
                chunk = docs_needing_embedding[idx : idx + batch_size]
                texts = [cls._build_embedding_input(d) for d in chunk]
                try:
                    vectors = EmbeddingClient.embed_texts(
                        texts,
                        model=embedding_model,
                        provider_config=embedding_provider,
                        max_retries=max_retries,
                    )
                    embed_ts = timezone.now()
                    for doc, vec in zip(chunk, vectors):
                        doc.set_embedding(vec, model_name=embedding_model)
                        doc.updated_at = embed_ts
                    with transaction.atomic():
                        KnowledgeDocument.objects.bulk_update(
                            chunk,
                            fields=[
                                "embedding_blob",
                                "embedding_dim",
                                "embedding_model",
                                "updated_at",
                            ],
                        )
                    embedded += len(chunk)
                    if inter_batch_delay > 0 and idx + batch_size < len(docs_needing_embedding):
                        time.sleep(inter_batch_delay)
                except EmbeddingClientError as exc:
                    logger.warning("Batch embedding failed (%d docs): %s", len(chunk), exc)
                    embedding_errors += len(chunk)

        for src in sources_touched:
            invalidate_vector_cache(src)
            total_cnt = KnowledgeDocument.objects.filter(source=src, is_active=True).count()
            emb_cnt = KnowledgeDocument.objects.filter(
                source=src, is_active=True, embedding_dim__gt=0
            ).count()
            KnowledgeSyncState.objects.update_or_create(
                source=src,
                defaults={
                    "total_documents": total_cnt,
                    "embedded_documents": emb_cnt,
                    "embedding_model": embedding_model if emb_cnt > 0 else "",
                    "status": "ready" if embedding_errors == 0 else "partial_embeddings",
                    "details": {
                        "last_created": created,
                        "last_updated": updated,
                        "last_unchanged": unchanged,
                        "last_embedded": embedded,
                        "last_embedding_errors": embedding_errors,
                    },
                },
            )

        return {
            "created": created,
            "updated": updated,
            "unchanged": unchanged,
            "embedded": embedded,
            "embedding_errors": embedding_errors,
        }

    @staticmethod
    def _build_embedding_input(doc: KnowledgeDocument) -> str:
        parts = []
        if doc.title:
            parts.append(doc.title)
        if doc.secondary_content:
            parts.append(doc.secondary_content)
        if doc.content:
            parts.append(doc.content)
        return "\n".join(parts)
