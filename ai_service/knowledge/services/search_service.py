"""
Hybrid Knowledge Retrieval Engine (Direct Reference + Lexical + Vector Cosine).
Caches packed embeddings per source in memory for sub-10ms search across 6,236 ayahs.
"""
import array
import math
import re
import threading
from typing import Any, Dict, List, Optional, Tuple
from django.db.models import Q
from knowledge.models import KnowledgeDocument
from .embedding_client import EmbeddingClient
from .normalizer import normalize_text
from .quran_parser import parse_quran_references, parse_surah_only_reference

try:
    import numpy as np
except Exception:  # pragma: no cover
    np = None

_RAW_PERSIAN_STOP_WORDS = {
    "از", "به", "با", "در", "بر", "تا", "را", "که", "این", "آن", "ها", "های", "هایی",
    "است", "هست", "بود", "شد", "برای", "درباره", "مورد", "یک", "یه",
    "آیه", "سوره", "قرآن", "چی", "چیه", "کدام", "کدوم", "می", "و",
    "یا", "اما", "اگر", "هم", "نیز", "پس", "ولی", "چون", "وقتی",
    "خود", "من", "تو", "او", "ما", "شما", "ایشان", "آنها", "اینها",
    "همه", "هر", "هیچ", "چه", "چرا", "چگونه",
}
PERSIAN_STOP_WORDS = {normalize_text(w) for w in _RAW_PERSIAN_STOP_WORDS if normalize_text(w)}

_VECTOR_INDEX_LOCK = threading.Lock()
_VECTOR_INDEX_CACHE: Dict[str, Dict[str, Any]] = {}


def invalidate_vector_cache(source: Optional[str] = None) -> None:
    with _VECTOR_INDEX_LOCK:
        if source:
            _VECTOR_INDEX_CACHE.pop(source, None)
        else:
            _VECTOR_INDEX_CACHE.clear()


def _build_or_get_vector_index(source: str) -> Dict[str, Any]:
    """Loads active embedded documents for a source into an L2-normalized matrix."""
    with _VECTOR_INDEX_LOCK:
        cached = _VECTOR_INDEX_CACHE.get(source)
        if cached is not None:
            return cached

        rows = list(
            KnowledgeDocument.objects.filter(
                source=source, is_active=True, embedding_dim__gt=0
            )
            .exclude(embedding_blob__isnull=True)
            .values_list("id", "topic_id", "embedding_dim", "embedding_blob")
        )

        if not rows:
            empty = {"ids": [], "topic_ids": [], "dim": 0, "matrix": None}
            _VECTOR_INDEX_CACHE[source] = empty
            return empty

        target_dim = rows[0][2]
        ids: List[int] = []
        topic_ids: List[Optional[int]] = []
        vectors: List[List[float]] = []

        for doc_id, topic_id, dim, blob in rows:
            if dim != target_dim or not blob:
                continue
            arr = array.array("f")
            arr.frombytes(blob)
            ids.append(doc_id)
            topic_ids.append(topic_id)
            vectors.append(list(arr))

        if np is not None and vectors:
            mat = np.asarray(vectors, dtype=np.float32)
            norms = np.linalg.norm(mat, axis=1, keepdims=True)
            norms[norms == 0] = 1.0
            mat = mat / norms
        else:
            mat = vectors

        index_data = {
            "ids": ids,
            "topic_ids": topic_ids,
            "dim": target_dim,
            "matrix": mat,
        }
        _VECTOR_INDEX_CACHE[source] = index_data
        return index_data


def _cosine_top_k(
    source: str,
    query_vec: List[float],
    limit: int,
    topic_id: Optional[int] = None,
) -> Dict[int, float]:
    index_data = _build_or_get_vector_index(source)
    ids = index_data["ids"]
    mat = index_data["matrix"]
    if not ids or mat is None or len(query_vec) != index_data["dim"]:
        return {}

    topic_ids = index_data["topic_ids"]

    if np is not None:
        q = np.asarray(query_vec, dtype=np.float32)
        q_norm = np.linalg.norm(q)
        if q_norm == 0:
            return {}
        q = q / q_norm
        scores = mat @ q
        if topic_id is not None:
            mask = np.asarray([tid == topic_id for tid in topic_ids], dtype=bool)
            scores = np.where(mask, scores, -1.0)
        k = min(limit, len(ids))
        if k <= 0:
            return {}
        top_idx = np.argpartition(scores, -k)[-k:]
        top_idx = top_idx[np.argsort(scores[top_idx])[::-1]]
        return {
            ids[i]: float(scores[i])
            for i in top_idx
            if scores[i] > 0
        }

    # Pure-Python fallback when numpy is unavailable
    q_norm = math.sqrt(sum(x * x for x in query_vec)) or 1.0
    q_unit = [x / q_norm for x in query_vec]
    scored: List[Tuple[int, float]] = []
    for i, vec in enumerate(mat):
        if topic_id is not None and topic_ids[i] != topic_id:
            continue
        v_norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        sim = sum(a * (b / v_norm) for a, b in zip(q_unit, vec))
        if sim > 0:
            scored.append((ids[i], sim))
    scored.sort(key=lambda pair: pair[1], reverse=True)
    return dict(scored[:limit])


def _extract_meaningful_tokens(norm_query: str) -> List[str]:
    tokens = [t for t in norm_query.split() if len(t) >= 2 and t not in PERSIAN_STOP_WORDS]
    if not tokens:
        tokens = [t for t in norm_query.split() if len(t) >= 2]
    return tokens[:8]


def _word_boundary_regex(phrase: str) -> str:
    return rf"(^|\s){re.escape(phrase)}(\s|$)"


def _lexical_candidates(
    source: str,
    norm_query: str,
    limit: int,
    topic_id: Optional[int] = None,
) -> Dict[int, float]:
    tokens = _extract_meaningful_tokens(norm_query)
    if not tokens:
        return {}

    qs = KnowledgeDocument.objects.filter(source=source, is_active=True)
    if topic_id is not None:
        qs = qs.filter(topic_id=topic_id)

    token_patterns = {token: _word_boundary_regex(token) for token in tokens}
    candidate_rows: Dict[int, str] = {}

    # 1. Prefer documents matching ALL tokens together (whole-word boundaries)
    if len(tokens) > 1:
        and_filter = Q()
        for token in tokens:
            and_filter &= Q(normalized_content__regex=token_patterns[token])
        for doc_id, norm_content in qs.filter(and_filter).values_list("id", "normalized_content")[: max(limit * 5, 50)]:
            candidate_rows[doc_id] = norm_content

    # 2. Backfill per token so common tokens cannot crowd out rarer words or late-index ayahs
    per_token_cap = max(limit * 50, 400)
    for token in tokens:
        sub_qs = qs.filter(normalized_content__regex=token_patterns[token])
        if candidate_rows:
            sub_qs = sub_qs.exclude(id__in=candidate_rows.keys())
        for doc_id, norm_content in sub_qs.values_list("id", "normalized_content")[:per_token_cap]:
            candidate_rows[doc_id] = norm_content

    phrase_regex = re.compile(_word_boundary_regex(norm_query)) if len(tokens) > 1 else None
    scores: Dict[int, float] = {}
    token_count = len(tokens)
    for doc_id, norm_content in candidate_rows.items():
        doc_words = set(norm_content.split())
        matched = sum(1 for tok in tokens if tok in doc_words)
        if matched == 0:
            continue
        score = matched / token_count
        if phrase_regex is not None and phrase_regex.search(norm_content):
            score = min(1.0, score + 0.25)
        scores[doc_id] = round(score, 4)

    sorted_items = sorted(scores.items(), key=lambda x: x[1], reverse=True)[:limit]
    return dict(sorted_items)


def _format_document(doc: KnowledgeDocument, score: float, match_type: str) -> Dict[str, Any]:
    return {
        "id": doc.id,
        "source": doc.source,
        "external_id": doc.external_id,
        "topic_id": doc.topic_id,
        "title": doc.title,
        "content": doc.content,
        "secondary_content": doc.secondary_content,
        "metadata": doc.metadata,
        "score": round(float(score), 4),
        "match_type": match_type,
    }


class HybridKnowledgeSearchService:
    """
    Combines deterministic reference lookup, normalized lexical matching,
    and semantic vector cosine similarity across indexed knowledge sources.
    """

    @classmethod
    def search(
        cls,
        query: str,
        sources: Optional[List[str]] = None,
        limit: int = 5,
        topic_id: Optional[int] = None,
        use_embeddings: bool = True,
        embedding_provider: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        cleaned_query = (query or "").strip()
        target_sources = sources or [KnowledgeDocument.SOURCE_QURAN]
        limit = max(1, min(int(limit), 25))

        if not cleaned_query:
            return {
                "query": "",
                "search_mode": "empty",
                "results": [],
            }

        norm_query = normalize_text(cleaned_query)
        results_by_key: Dict[Tuple[str, str], Dict[str, Any]] = {}
        used_semantic = False
        used_direct_ref = False

        # 1. Direct Quran reference matching (e.g. "2:255", "بقره ۲۵۵", "آیه شیشم فاتحه", "۶ فاتحه", "آیت الکرسی")
        if KnowledgeDocument.SOURCE_QURAN in target_sources:
            refs = parse_quran_references(cleaned_query)
            if refs:
                ref_ids = [f"{s}:{a}" for s, a in refs]
                direct_docs = KnowledgeDocument.objects.filter(
                    source=KnowledgeDocument.SOURCE_QURAN,
                    external_id__in=ref_ids,
                    is_active=True,
                )
                doc_by_ext = {doc.external_id: doc for doc in direct_docs}
                for ext_id in ref_ids:
                    doc = doc_by_ext.get(ext_id)
                    if doc is None:
                        continue
                    used_direct_ref = True
                    results_by_key[(doc.source, doc.external_id)] = _format_document(
                        doc, score=1.0, match_type="direct_reference"
                    )
                if used_direct_ref and target_sources == [KnowledgeDocument.SOURCE_QURAN]:
                    ranked = list(results_by_key.values())[:limit]
                    return {
                        "query": cleaned_query,
                        "search_mode": "direct_reference",
                        "results": ranked,
                    }

            # 1b. Surah-only lookup (e.g. "فاتحه" or "سوره حمد") -> return opening ayahs of that surah
            if not used_direct_ref and target_sources == [KnowledgeDocument.SOURCE_QURAN]:
                surah_num = parse_surah_only_reference(cleaned_query)
                if surah_num:
                    surah_docs = list(
                        KnowledgeDocument.objects.filter(
                            source=KnowledgeDocument.SOURCE_QURAN,
                            external_id__startswith=f"{surah_num}:",
                            is_active=True,
                        )
                    )
                    surah_docs.sort(
                        key=lambda d: int(d.external_id.split(":")[1])
                        if ":" in d.external_id and d.external_id.split(":")[1].isdigit()
                        else 0
                    )
                    if surah_docs:
                        ranked = [
                            _format_document(doc, score=0.98, match_type="direct_reference")
                            for doc in surah_docs[:limit]
                        ]
                        return {
                            "query": cleaned_query,
                            "search_mode": "direct_reference",
                            "results": ranked,
                        }

        # 2. Vector embedding for query (only if at least one target source actually has stored vectors)
        query_vec: Optional[List[float]] = None
        if use_embeddings and any(_build_or_get_vector_index(s)["dim"] > 0 for s in target_sources):
            query_vec = EmbeddingClient.embed_query(
                cleaned_query,
                provider_config=embedding_provider,
            )

        # 3. Per-source semantic + lexical fusion
        vector_pool_limit = max(limit * 15, 50)
        lexical_pool_limit = max(limit * 10, 30)
        for src in target_sources:
            vector_scores: Dict[int, float] = {}
            if query_vec is not None:
                vector_scores = _cosine_top_k(
                    source=src,
                    query_vec=query_vec,
                    limit=vector_pool_limit,
                    topic_id=topic_id,
                )
                if vector_scores:
                    used_semantic = True

            lexical_scores = _lexical_candidates(
                source=src,
                norm_query=norm_query,
                limit=lexical_pool_limit,
                topic_id=topic_id,
            )

            candidate_ids = set(vector_scores.keys()) | set(lexical_scores.keys())
            if not candidate_ids:
                continue

            docs_map = {
                d.id: d
                for d in KnowledgeDocument.objects.filter(id__in=candidate_ids, is_active=True)
            }
            for doc_id, doc in docs_map.items():
                key = (doc.source, doc.external_id)
                if key in results_by_key:
                    continue

                v_score = vector_scores.get(doc_id, 0.0)
                l_score = lexical_scores.get(doc_id, 0.0)
                if v_score > 0 and l_score > 0:
                    fused = min(0.99, v_score + 0.20 * l_score)
                    match_type = "hybrid"
                elif v_score > 0:
                    fused = v_score
                    match_type = "semantic"
                elif vector_scores:
                    fused = (0.42 * l_score) if l_score >= 0.99 else (0.25 * l_score)
                    match_type = "lexical"
                else:
                    fused = l_score
                    match_type = "lexical"

                results_by_key[key] = _format_document(doc, score=fused, match_type=match_type)

        ranked = sorted(results_by_key.values(), key=lambda r: r["score"], reverse=True)[:limit]

        if used_semantic:
            mode = "hybrid"
        elif used_direct_ref and not ranked:
            mode = "direct_reference"
        elif used_direct_ref:
            mode = "direct_and_lexical"
        else:
            mode = "lexical_only"

        return {
            "query": cleaned_query,
            "search_mode": mode,
            "results": ranked,
        }
