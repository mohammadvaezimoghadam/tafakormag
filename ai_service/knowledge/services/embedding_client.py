"""
OpenAI-compatible Embedding API client for ai_service.
Supports dynamic per-request provider configs (from Tafakor Admin) with .env fallback.
"""
import hashlib
import logging
import time
from typing import Any, Dict, List, Optional
import requests
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)


class EmbeddingClientError(Exception):
    """Raised when batch embedding generation fails."""


def _normalize_embedding_endpoint(base_url: str) -> str:
    base = (base_url or "").rstrip("/") or getattr(
        settings, "AI_EMBEDDING_API_BASE_URL", ""
    ).rstrip("/") or "https://api.avalai.ir/v1"
    return base if base.endswith("/embeddings") else f"{base}/embeddings"


class EmbeddingClient:
    @staticmethod
    def resolve_provider(provider_config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        default_base = (getattr(settings, "AI_EMBEDDING_API_BASE_URL", "") or "https://api.avalai.ir/v1").rstrip("/")
        if provider_config and (provider_config.get("api_key") or "").strip():
            return {
                "api_key": provider_config["api_key"].strip(),
                "base_url": (provider_config.get("base_url") or default_base).rstrip("/"),
                "model": (provider_config.get("model") or getattr(settings, "AI_EMBEDDING_MODEL", "")).strip(),
                "timeout": int(provider_config.get("timeout") or getattr(settings, "AI_EMBEDDING_TIMEOUT", 20)),
            }
        return {
            "api_key": (getattr(settings, "AI_EMBEDDING_API_KEY", "") or "").strip(),
            "base_url": default_base,
            "model": (getattr(settings, "AI_EMBEDDING_MODEL", "") or "").strip(),
            "timeout": int(getattr(settings, "AI_EMBEDDING_TIMEOUT", 20)),
        }

    @classmethod
    def is_configured(cls, provider_config: Optional[Dict[str, Any]] = None) -> bool:
        resolved = cls.resolve_provider(provider_config)
        return bool(resolved["api_key"] and resolved["model"])

    @staticmethod
    def get_endpoint_url(base_url: Optional[str] = None) -> str:
        raw = base_url if base_url is not None else getattr(settings, "AI_EMBEDDING_API_BASE_URL", "")
        return _normalize_embedding_endpoint(raw)

    @classmethod
    def embed_texts(
        cls,
        texts: List[str],
        model: Optional[str] = None,
        provider_config: Optional[Dict[str, Any]] = None,
        max_retries: int = 0,
        timeout_override: Optional[int] = None,
    ) -> List[List[float]]:
        if not texts:
            return []

        resolved = cls.resolve_provider(provider_config)
        chosen_model = (model or resolved["model"] or "").strip()
        if not resolved["api_key"] or not chosen_model:
            raise EmbeddingClientError("Embedding API key or model is not configured.")

        url = _normalize_embedding_endpoint(resolved["base_url"])
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {resolved['api_key']}",
            "User-Agent": "Tafakor-AI-Service/1.0",
        }

        payload = {
            "model": chosen_model,
            "input": texts,
        }

        req_timeout = timeout_override or resolved["timeout"]
        last_exc: Optional[Exception] = None
        for attempt in range(max_retries + 1):
            try:
                resp = requests.post(url, json=payload, headers=headers, timeout=req_timeout)
                if resp.status_code == 429 and attempt < max_retries:
                    retry_after_raw = resp.headers.get("Retry-After", "")
                    try:
                        wait_sec = min(float(retry_after_raw), 60.0) if retry_after_raw else 0.0
                    except ValueError:
                        wait_sec = 0.0
                    if wait_sec <= 0:
                        wait_sec = min(10.0 * (2 ** attempt), 60.0)
                    logger.warning(
                        "Embedding HTTP 429 rate-limited; retrying in %.1fs (attempt %d/%d)",
                        wait_sec,
                        attempt + 1,
                        max_retries,
                    )
                    time.sleep(wait_sec)
                    continue
                resp.raise_for_status()
                body = resp.json()
                break
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < max_retries:
                    wait_sec = min(5.0 * (attempt + 1), 30.0)
                    time.sleep(wait_sec)
                    continue
                raise EmbeddingClientError(f"Embedding HTTP request failed: {exc}") from exc
            except ValueError as exc:
                raise EmbeddingClientError(f"Invalid JSON from embedding provider: {exc}") from exc
        else:
            raise EmbeddingClientError(f"Embedding HTTP request failed: {last_exc}")

        items = sorted(body.get("data", []), key=lambda item: item.get("index", 0))
        if len(items) != len(texts):
            raise EmbeddingClientError(
                f"Expected {len(texts)} embeddings, received {len(items)}."
            )

        return [item["embedding"] for item in items]

    @classmethod
    def embed_query(
        cls,
        text: str,
        provider_config: Optional[Dict[str, Any]] = None,
    ) -> Optional[List[float]]:
        cleaned = (text or "").strip()
        if not cleaned or not cls.is_configured(provider_config):
            return None
        resolved = cls.resolve_provider(provider_config)
        cache_seed = f"{resolved['model']}|{cleaned[:500]}".encode("utf-8")
        cache_key = f"rag_q_emb:{hashlib.sha256(cache_seed).hexdigest()}"
        cached = cache.get(cache_key)
        if isinstance(cached, list) and cached:
            return cached
        try:
            vectors = cls.embed_texts(
                [cleaned],
                provider_config=provider_config,
                max_retries=0,
                timeout_override=8,
            )
            vec = vectors[0] if vectors else None
            if vec:
                cache.set(cache_key, vec, timeout=1800)
            return vec
        except EmbeddingClientError as exc:
            logger.warning("Query embedding failed, falling back to lexical search: %s", exc)
            return None
