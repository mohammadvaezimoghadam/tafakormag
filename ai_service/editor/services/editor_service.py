"""
Core Editor AI orchestration service:
- Text refinement, tone shifting, continuation, post polishing, and summarization (sync & SSE)
- Zero-hallucination Quran suggestion and draft enrichment backed strictly by KnowledgeDocument
"""
import hashlib
import json
import logging
from typing import Any, Dict, Iterator, List, Optional
from django.core.cache import cache
from knowledge.models import KnowledgeDocument
from knowledge.services.quran_parser import parse_quran_references
from knowledge.services.search_service import HybridKnowledgeSearchService
from .llm_client import LLMClient, LLMClientError
from .prompts import (
    ACTION_SYSTEM_SPECS,
    build_ayah_reason_messages,
    build_quran_intent_messages,
    build_refine_messages,
    build_review_messages,
)

logger = logging.getLogger(__name__)


class EditorServiceError(Exception):
    def __init__(self, message: str, status_code: int = 503, code: str = "editor_service_error"):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


def _format_quran_hit(hit: Dict[str, Any], reason: str = "") -> Dict[str, Any]:
    meta = hit.get("metadata") or {}
    surah_num = meta.get("surah_number")
    ayah_num = meta.get("ayah_number")
    surah_name = meta.get("surah_name") or ""
    reference = (
        f"سوره {surah_name} - آیه {ayah_num}"
        if surah_name and ayah_num
        else hit.get("title") or hit.get("external_id")
    )
    payload = {
        "external_id": hit["external_id"],
        "surah_number": surah_num,
        "ayah_number": ayah_num,
        "global_number": meta.get("global_number"),
        "surah_name": surah_name,
        "reference": reference,
        "arabic_text": hit.get("content", ""),
        "translation_text": hit.get("secondary_content", ""),
        "score": hit.get("score", 0.0),
        "match_type": hit.get("match_type", "lexical"),
    }
    if reason:
        payload["reason"] = reason
    return payload


class EditorAIService:
    @classmethod
    def refine(
        cls,
        action: str,
        text: str,
        tone: Optional[str] = None,
        topic_title: str = "",
        topic_description: str = "",
        selected_text: str = "",
        llm_providers: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        if action not in ACTION_SYSTEM_SPECS:
            raise EditorServiceError(f"Unsupported editor action: {action}", status_code=400)

        spec = ACTION_SYSTEM_SPECS[action]
        messages = build_refine_messages(
            action=action,
            text=text,
            tone=tone,
            topic_title=topic_title,
            topic_description=topic_description,
            selected_text=selected_text,
        )

        try:
            output_text = LLMClient.chat_completion(
                messages=messages,
                temperature=float(spec["temperature"]),
                max_tokens=int(spec["max_tokens"]),
                provider_configs=llm_providers,
            )
        except LLMClientError as exc:
            raise EditorServiceError(
                exc.message,
                status_code=exc.status_code,
                code=exc.code,
            ) from exc

        return {
            "action": action,
            "tone": tone if action == "tone" else None,
            "result": output_text,
        }

    @classmethod
    def stream_refine_sse(
        cls,
        action: str,
        text: str,
        tone: Optional[str] = None,
        topic_title: str = "",
        topic_description: str = "",
        selected_text: str = "",
        llm_providers: Optional[List[Dict[str, Any]]] = None,
    ) -> Iterator[str]:
        if action not in ACTION_SYSTEM_SPECS:
            yield f"data: {json.dumps({'error': f'Unsupported action: {action}'}, ensure_ascii=False)}\n\n"
            return

        spec = ACTION_SYSTEM_SPECS[action]
        messages = build_refine_messages(
            action=action,
            text=text,
            tone=tone,
            topic_title=topic_title,
            topic_description=topic_description,
            selected_text=selected_text,
        )

        chunks: List[str] = []
        try:
            for delta in LLMClient.stream_chat_completion(
                messages=messages,
                temperature=float(spec["temperature"]),
                max_tokens=int(spec["max_tokens"]),
                provider_configs=llm_providers,
            ):
                chunks.append(delta)
                yield f"data: {json.dumps({'delta': delta}, ensure_ascii=False)}\n\n"

            yield f"data: {json.dumps({'done': True, 'result': ''.join(chunks).strip()}, ensure_ascii=False)}\n\n"
        except LLMClientError as exc:
            yield (
                "data: "
                + json.dumps(
                    {
                        "error": exc.message,
                        "code": exc.code,
                        "status_code": exc.status_code,
                    },
                    ensure_ascii=False,
                )
                + "\n\n"
            )

    @classmethod
    def suggest_quran(
        cls,
        query: str,
        limit: int = 5,
        use_embeddings: bool = True,
        llm_providers: Optional[List[Dict[str, Any]]] = None,
        embedding_provider: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        cleaned = (query or "").strip()
        search_res = HybridKnowledgeSearchService.search(
            query=cleaned,
            sources=[KnowledgeDocument.SOURCE_QURAN],
            limit=limit,
            use_embeddings=use_embeddings,
            embedding_provider=embedding_provider,
        )

        # If no direct reference was found and results are empty/weak, distill intent via LLM
        top_score = search_res["results"][0]["score"] if search_res["results"] else 0.0
        has_direct_ref = bool(parse_quran_references(cleaned))
        expanded_query = None

        if not has_direct_ref and top_score < 0.45 and LLMClient.is_configured(llm_providers):
            try:
                distilled = LLMClient.chat_completion(
                    messages=build_quran_intent_messages(cleaned),
                    temperature=0.1,
                    max_tokens=80,
                    timeout=18,
                    provider_configs=llm_providers,
                )
                if distilled and distilled != cleaned:
                    expanded_query = distilled
                    second_res = HybridKnowledgeSearchService.search(
                        query=distilled,
                        sources=[KnowledgeDocument.SOURCE_QURAN],
                        limit=limit,
                        use_embeddings=use_embeddings,
                        embedding_provider=embedding_provider,
                    )
                    if second_res["results"]:
                        search_res = cls._merge_search_results(search_res, second_res, limit)
            except LLMClientError as exc:
                logger.info("Query intent expansion skipped: %s", exc)

        return {
            "query": cleaned,
            "expanded_query": expanded_query,
            "search_mode": search_res["search_mode"],
            "suggestions": [_format_quran_hit(item) for item in search_res["results"]],
        }

    @classmethod
    def enrich_with_quran(
        cls,
        text: str,
        limit: int = 3,
        use_embeddings: bool = True,
        explain: bool = True,
        llm_providers: Optional[List[Dict[str, Any]]] = None,
        embedding_provider: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        cleaned = (text or "").strip()
        extracted_theme = cleaned

        if LLMClient.is_configured(llm_providers):
            try:
                distilled = LLMClient.chat_completion(
                    messages=build_quran_intent_messages(cleaned),
                    temperature=0.15,
                    max_tokens=80,
                    timeout=18,
                    provider_configs=llm_providers,
                )
                if distilled:
                    extracted_theme = distilled
            except LLMClientError as exc:
                logger.info("Theme extraction fallback to raw text: %s", exc)

        search_res = HybridKnowledgeSearchService.search(
            query=extracted_theme,
            sources=[KnowledgeDocument.SOURCE_QURAN],
            limit=limit,
            use_embeddings=use_embeddings,
            embedding_provider=embedding_provider,
        )

        # Fallback to raw draft search if theme-only search missed exact keywords
        if not search_res["results"] and extracted_theme != cleaned:
            search_res = HybridKnowledgeSearchService.search(
                query=cleaned,
                sources=[KnowledgeDocument.SOURCE_QURAN],
                limit=limit,
                use_embeddings=use_embeddings,
                embedding_provider=embedding_provider,
            )

        hits = search_res["results"]
        reasons: List[str] = []
        if explain and hits and LLMClient.is_configured(llm_providers):
            reasons = cls._generate_reasons(cleaned, hits, llm_providers=llm_providers)

        suggestions = []
        for idx, hit in enumerate(hits):
            reason = reasons[idx] if idx < len(reasons) else ""
            suggestions.append(_format_quran_hit(hit, reason=reason))

        return {
            "extracted_theme": extracted_theme,
            "search_mode": search_res["search_mode"],
            "suggestions": suggestions,
        }

    @staticmethod
    def _merge_search_results(
        primary: Dict[str, Any],
        secondary: Dict[str, Any],
        limit: int,
    ) -> Dict[str, Any]:
        by_id: Dict[str, Dict[str, Any]] = {
            item["external_id"]: item for item in primary.get("results", [])
        }
        for item in secondary.get("results", []):
            ext_id = item["external_id"]
            if ext_id not in by_id or item["score"] > by_id[ext_id]["score"]:
                by_id[ext_id] = item
        merged = sorted(by_id.values(), key=lambda x: x["score"], reverse=True)[:limit]
        return {
            "query": primary.get("query", ""),
            "search_mode": secondary.get("search_mode") or primary.get("search_mode"),
            "results": merged,
        }

    @classmethod
    def review(
        cls,
        text: str,
        selected_text: str = "",
        topic_title: str = "",
        topic_description: str = "",
        check_citations: bool = True,
        limit: int = 8,
        use_embeddings: bool = True,
        llm_providers: Optional[List[Dict[str, Any]]] = None,
        embedding_provider: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        full_text = text or ""
        clean_selected = (selected_text or "").strip()
        target_text = clean_selected if clean_selected else full_text
        effective_limit = min(limit, 6) if len(target_text.strip()) < 450 else limit

        review_seed = (
            f"{full_text}|{clean_selected}|{topic_title}|{check_citations}|{effective_limit}|{use_embeddings}"
        ).encode("utf-8")
        review_cache_key = f"editor_review:{hashlib.sha256(review_seed).hexdigest()}"
        cached_review = cache.get(review_cache_key)
        if isinstance(cached_review, dict):
            return cached_review

        related_hits: List[Dict[str, Any]] = []
        search_mode = "disabled"
        quran_context = ""

        if check_citations and len(target_text.strip()) >= 8:
            try:
                search_res = HybridKnowledgeSearchService.search(
                    query=target_text.strip()[:500],
                    sources=[KnowledgeDocument.SOURCE_QURAN],
                    limit=3,
                    use_embeddings=use_embeddings,
                    embedding_provider=embedding_provider,
                )
                related_hits = search_res.get("results", [])
                search_mode = search_res.get("search_mode", "lexical_only")
                if related_hits:
                    quran_context = "\n".join(
                        f"- ({h['external_id']}) {h.get('content', '')} | {h.get('secondary_content', '')[:160]}"
                        for h in related_hits
                    )
            except Exception as exc:
                logger.info("Review citation search skipped: %s", exc)

        messages = build_review_messages(
            text=full_text,
            selected_text=clean_selected,
            topic_title=topic_title,
            topic_description=topic_description,
            quran_context=quran_context,
            max_items=effective_limit,
        )

        try:
            raw_output = LLMClient.chat_completion(
                messages=messages,
                temperature=0.15,
                max_tokens=1100,
                provider_configs=llm_providers,
            )
        except LLMClientError as exc:
            raise EditorServiceError(
                exc.message,
                status_code=exc.status_code,
                code=exc.code,
            ) from exc

        parsed = cls._parse_review_payload(raw_output)
        scope_base_offset = full_text.find(clean_selected) if clean_selected else 0
        if scope_base_offset < 0:
            scope_base_offset = 0

        items = cls._normalize_review_items(
            raw_items=parsed.get("items") or [],
            target_text=target_text,
            full_text=full_text,
            scope_base_offset=scope_base_offset,
            max_items=effective_limit,
        )

        payload_result = {
            "summary": str(parsed.get("summary") or "").strip(),
            "items": items,
            "related_ayahs": [_format_quran_hit(h) for h in related_hits],
            "search_mode": search_mode,
        }
        cache.set(review_cache_key, payload_result, timeout=60)
        return payload_result

    @staticmethod
    def _strip_json_fences(raw: str) -> str:
        cleaned = (raw or "").strip()
        if cleaned.startswith("```"):
            lines = cleaned.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            cleaned = "\n".join(lines).strip()
        return cleaned

    @classmethod
    def _parse_review_payload(cls, raw: str) -> Dict[str, Any]:
        cleaned = cls._strip_json_fences(raw)
        try:
            data = json.loads(cleaned)
            if isinstance(data, dict):
                return data
        except Exception:
            start_idx = cleaned.find("{")
            end_idx = cleaned.rfind("}")
            if start_idx != -1 and end_idx > start_idx:
                try:
                    data = json.loads(cleaned[start_idx : end_idx + 1])
                    if isinstance(data, dict):
                        return data
                except Exception:
                    pass
        raise EditorServiceError(
            "پاسخ ساختاریافته از سرویس بررسی متن دریافت نشد.",
            status_code=502,
        )

    @staticmethod
    def _normalize_review_items(
        raw_items: List[Any],
        target_text: str,
        full_text: str,
        scope_base_offset: int,
        max_items: int,
    ) -> List[Dict[str, Any]]:
        valid_categories = {"typo", "grammar", "clarity", "style", "structure", "citation"}
        valid_severities = {"error", "warning", "suggestion"}
        normalized: List[Dict[str, Any]] = []
        used_spans: List[tuple[int, int]] = []

        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            original = str(entry.get("original") or "")
            replacement = str(entry.get("replacement") or "")
            reason = str(entry.get("reason") or "").strip()
            if not original.strip() or original == replacement:
                continue

            local_idx = target_text.find(original)
            if local_idx < 0:
                continue

            start_offset = scope_base_offset + local_idx
            end_offset = start_offset + len(original)
            if full_text[start_offset:end_offset] != original:
                global_idx = full_text.find(original)
                if global_idx < 0:
                    continue
                start_offset = global_idx
                end_offset = global_idx + len(original)

            # Avoid duplicate/overlapping highlights on the exact same range
            if any(not (end_offset <= s or start_offset >= e) for s, e in used_spans):
                continue
            used_spans.append((start_offset, end_offset))

            category = str(entry.get("category") or "style").strip().lower()
            if category not in valid_categories:
                category = "style"
            severity = str(entry.get("severity") or "suggestion").strip().lower()
            if severity not in valid_severities:
                severity = "suggestion"

            normalized.append(
                {
                    "id": f"rev_{len(normalized) + 1}",
                    "category": category,
                    "severity": severity,
                    "original": original,
                    "replacement": replacement,
                    "reason": reason,
                    "start_offset": start_offset,
                    "end_offset": end_offset,
                }
            )
            if len(normalized) >= max_items:
                break

        return normalized

    @classmethod
    def _generate_reasons(
        cls,
        draft_text: str,
        hits: List[Dict[str, Any]],
        llm_providers: Optional[List[Dict[str, Any]]] = None,
    ) -> List[str]:
        summaries = [
            f"{i + 1}. ({h['external_id']}) {h.get('secondary_content') or h.get('content', '')[:160]}"
            for i, h in enumerate(hits)
        ]
        try:
            raw = LLMClient.chat_completion(
                messages=build_ayah_reason_messages(draft_text, summaries),
                temperature=0.25,
                max_tokens=260,
                timeout=12,
                provider_configs=llm_providers,
            )
            cleaned = cls._strip_json_fences(raw)
            parsed = json.loads(cleaned)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed]
        except Exception as exc:
            logger.info("Reason generation skipped: %s", exc)
        return []
