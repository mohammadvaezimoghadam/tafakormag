"""
OpenAI-compatible Chat Completions client for editor AI features.
Supports dynamic per-request provider lists (from Tafakor Admin DB) with automatic
failover and .env fallback, for both standard and SSE streaming responses.
"""
import json
import logging
from typing import Any, Dict, Iterator, List, Optional
import requests
from django.conf import settings

logger = logging.getLogger(__name__)


class LLMClientError(Exception):
    """Raised when all configured LLM providers fail."""


def _normalize_chat_endpoint(base_url: str) -> str:
    base = (base_url or "").rstrip("/") or "https://openrouter.ai/api/v1"
    if "openrouter.ai" in base and not base.endswith("/api/v1"):
        base = "https://openrouter.ai/api/v1"
    return base if base.endswith("/chat/completions") else f"{base}/chat/completions"


class LLMClient:
    @classmethod
    def resolve_providers(
        cls,
        provider_configs: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        resolved: List[Dict[str, Any]] = []
        for cfg in provider_configs or []:
            api_key = (cfg.get("api_key") or "").strip()
            model = (cfg.get("model") or "").strip()
            if not api_key or not model:
                continue
            resolved.append({
                "name": cfg.get("name") or model,
                "api_key": api_key,
                "base_url": (cfg.get("base_url") or "https://openrouter.ai/api/v1").rstrip("/"),
                "model": model,
                "fallback_models": list(cfg.get("fallback_models") or []),
                "timeout": int(cfg.get("timeout") or 25),
            })

        env_key = (getattr(settings, "AI_API_KEY", "") or "").strip()
        if env_key:
            env_model = (getattr(settings, "AI_MODEL", "google/gemma-4-31b-it:free") or "").strip()
            env_base = (getattr(settings, "AI_API_BASE_URL", "https://openrouter.ai/api/v1") or "").rstrip("/")
            resolved.append({
                "name": "env-default",
                "api_key": env_key,
                "base_url": env_base,
                "model": env_model,
                "fallback_models": (
                    ["nvidia/nemotron-3.5-lightning:free", "google/gemma-4-26b-a4b-it:free"]
                    if "openrouter.ai" in env_base and ":free" in env_model
                    else []
                ),
                "timeout": 25,
            })
        return resolved

    @classmethod
    def is_configured(
        cls,
        provider_configs: Optional[List[Dict[str, Any]]] = None,
    ) -> bool:
        return len(cls.resolve_providers(provider_configs)) > 0

    @staticmethod
    def _build_headers(url: str, api_key: str) -> Dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "Tafakor-AI-Service/1.0",
        }
        if "openrouter.ai" in url:
            headers["HTTP-Referer"] = "https://tafakormag.ir"
            headers["X-Title"] = "Tafakor AI Editor"
        return headers

    @staticmethod
    def _build_payload(
        messages: List[Dict[str, str]],
        url: str,
        provider: Dict[str, Any],
        model_override: Optional[str] = None,
        temperature: float = 0.35,
        max_tokens: int = 1200,
        stream: bool = False,
    ) -> Dict[str, Any]:
        chosen_model = model_override or provider["model"]
        fallbacks = [m for m in provider.get("fallback_models", []) if m and m != chosen_model]

        payload: Dict[str, Any] = {
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": stream,
        }
        if "openrouter.ai" in url and fallbacks:
            payload["models"] = [chosen_model, *fallbacks][:3]
        else:
            payload["model"] = chosen_model
        return payload

    @classmethod
    def chat_completion(
        cls,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        temperature: float = 0.35,
        max_tokens: int = 1200,
        timeout: Optional[int] = None,
        provider_configs: Optional[List[Dict[str, Any]]] = None,
    ) -> str:
        providers = cls.resolve_providers(provider_configs)
        if not providers:
            raise LLMClientError("No active AI LLM provider is configured.")

        last_exc: Optional[Exception] = None
        for provider in providers:
            url = _normalize_chat_endpoint(provider["base_url"])
            headers = cls._build_headers(url, provider["api_key"])
            payload = cls._build_payload(
                messages=messages,
                url=url,
                provider=provider,
                model_override=model,
                temperature=temperature,
                max_tokens=max_tokens,
                stream=False,
            )
            req_timeout = timeout or provider["timeout"]
            try:
                resp = requests.post(url, json=payload, headers=headers, timeout=req_timeout)
                resp.raise_for_status()
                body = resp.json()
                content = body["choices"][0]["message"]["content"]
                return (content or "").strip()
            except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
                logger.warning("LLM provider '%s' failed, trying next if any: %s", provider["name"], exc)
                last_exc = exc
                continue

        raise LLMClientError(f"LLM completion failed across {len(providers)} provider(s): {last_exc}")

    @classmethod
    def stream_chat_completion(
        cls,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        temperature: float = 0.35,
        max_tokens: int = 1200,
        timeout: Optional[int] = None,
        provider_configs: Optional[List[Dict[str, Any]]] = None,
    ) -> Iterator[str]:
        providers = cls.resolve_providers(provider_configs)
        if not providers:
            raise LLMClientError("No active AI LLM provider is configured.")

        last_exc: Optional[Exception] = None
        for provider in providers:
            url = _normalize_chat_endpoint(provider["base_url"])
            headers = cls._build_headers(url, provider["api_key"])
            payload = cls._build_payload(
                messages=messages,
                url=url,
                provider=provider,
                model_override=model,
                temperature=temperature,
                max_tokens=max_tokens,
                stream=True,
            )
            req_timeout = max(timeout or provider["timeout"], 35)
            try:
                with requests.post(
                    url, json=payload, headers=headers, timeout=req_timeout, stream=True
                ) as resp:
                    resp.raise_for_status()
                    resp.encoding = "utf-8"
                    for raw_line in resp.iter_lines(decode_unicode=False):
                        if not raw_line:
                            continue
                        line = raw_line.decode("utf-8", errors="replace").strip()
                        if line.startswith(":") or not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                            delta = chunk["choices"][0].get("delta", {}).get("content")
                            if delta:
                                yield delta
                        except (ValueError, KeyError, IndexError, TypeError):
                            continue
                return
            except requests.RequestException as exc:
                logger.warning("LLM streaming provider '%s' failed: %s", provider["name"], exc)
                last_exc = exc
                continue

        raise LLMClientError(f"LLM streaming failed across {len(providers)} provider(s): {last_exc}")
