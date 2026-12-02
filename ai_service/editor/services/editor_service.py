"""
Core Editor AI orchestration service:
- Text refinement, tone shifting, continuation, post polishing, and summarization (sync & SSE)
- Zero-hallucination Quran suggestion and draft enrichment backed strictly by KnowledgeDocument
"""
import json
import logging
from typing import Any, Dict, Iterator, List, Optional
from knowledge.models import KnowledgeDocument
from knowledge.services.quran_parser import parse_quran_references
from knowledge.services.search_service import HybridKnowledgeSearchService
from .llm_client import LLMClient, LLMClientError
from .prompts import (
    ACTION_SYSTEM_SPECS,
    build_ayah_reason_messages,
    build_quran_intent_messages,
    build_refine_messages,
)

logger = logging.getLogger(__name__)


class EditorServiceError(Exception):
    def __init__(self, message: str, status_code: int = 503):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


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
        )

        try:
            output_text = LLMClient.chat_completion(
                messages=messages,
                temperature=float(spec["temperature"]),
                max_tokens=int(spec["max_tokens"]),
                provider_configs=llm_providers,
            )
        except LLMClientError as exc:
            raise EditorServiceError(str(exc), status_code=503) from exc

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
            yield f"data: {json.dumps({'error': str(exc)}, ensure_ascii=False)}\n\n"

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

    @staticmethod
    def _generate_reasons(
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
            # Strip optional markdown code fences if model wraps JSON
            cleaned = raw.strip()
            if cleaned.startswith("```"):
                cleaned = cleaned.strip("`")
                if cleaned.startswith("json"):
                    cleaned = cleaned[4:].strip()
            parsed = json.loads(cleaned)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed]
        except Exception as exc:
            logger.info("Reason generation skipped: %s", exc)
        return []
