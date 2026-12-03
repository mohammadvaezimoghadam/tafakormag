"""
OpenAI-compatible Chat Completions client for editor AI features.
Supports dynamic per-request provider lists (from Tafakor Admin DB) with automatic
model/provider failover, bounded 429 retry, and .env fallback when standalone.
"""
import json
import logging
import re
import time
from typing import Any, Dict, Iterator, List, Optional, Tuple
import requests
from django.conf import settings

logger = logging.getLogger(__name__)

_RATE_LIMIT_MAX_SLEEP_SECONDS = 4.0


class LLMClientError(Exception):
    """Raised when all configured LLM providers fail."""

    def __init__(
        self,
        message: str,
        status_code: int = 503,
        code: str = "llm_error",
        technical_detail: str = "",
    ):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.technical_detail = technical_detail


def _normalize_chat_endpoint(base_url: str) -> str:
    base = (base_url or "").rstrip("/") or getattr(
        settings, "AI_API_BASE_URL", ""
    ).rstrip("/") or "https://api.avalai.ir/v1"
    return base if base.endswith("/chat/completions") else f"{base}/chat/completions"


def _parse_reset_seconds(raw_value: Optional[str]) -> Optional[float]:
    if not raw_value:
        return None
    text = str(raw_value).strip().lower()
    if text.endswith("ms"):
        try:
            return max(0.0, float(text[:-2]) / 1000.0)
        except ValueError:
            return None
    if text.endswith("s"):
        text = text[:-1]
    match = re.match(r"^\d+(?:\.\d+)?$", text)
    if not match:
        return None
    return max(0.0, float(text))


def _get_rate_limit_wait_seconds(resp: Optional[requests.Response]) -> Optional[float]:
    """Returns short wait duration (<= _RATE_LIMIT_MAX_SLEEP_SECONDS) or None when window is too long."""
    if resp is None:
        return 1.5
    raw_reset = resp.headers.get("Retry-After") or resp.headers.get("x-ratelimit-reset-requests")
    parsed = _parse_reset_seconds(raw_reset)
    if parsed is None:
        return 1.5
    if parsed > _RATE_LIMIT_MAX_SLEEP_SECONDS:
        return None
    return min(max(parsed + 0.25, 0.8), _RATE_LIMIT_MAX_SLEEP_SECONDS)


def _classify_exception(exc: Exception) -> Tuple[int, str, str]:
    """Maps upstream network/HTTP exceptions to clean, user-safe Persian error specs."""
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        status = exc.response.status_code
        if status == 429:
            return (
                429,
                "rate_limited",
                "ترافیک درخواست‌های سرویس هوش مصنوعی موقتاً بالاست. لطفاً چند ثانیه صبر کرده و دوباره تلاش کنید.",
            )
        if status in (401, 403):
            return (
                503,
                "provider_auth_error",
                "سرویس پردازش هوش مصنوعی موقتاً در دسترس نیست. لطفاً دقایقی دیگر تلاش کنید.",
            )
    if isinstance(exc, (requests.Timeout, requests.ConnectionError)):
        return (
            503,
            "upstream_timeout",
            "پاسخ‌گویی سرویس هوش مصنوعی بیش از حد معمول طول کشید. لطفاً دوباره تلاش کنید.",
        )
    return (
        503,
        "upstream_unavailable",
        "ارتباط با سرویس هوش مصنوعی موقتاً با اختلال روبه‌رو شده است. لطفاً دوباره تلاش کنید.",
    )


def _pick_primary_failure(failures: List[Tuple[int, str, str, str]]) -> Tuple[int, str, str, str]:
    """Prefers actionable 429 rate-limit feedback over downstream/fallback failures."""
    priority = {
        "rate_limited": 0,
        "upstream_timeout": 1,
        "provider_auth_error": 2,
        "upstream_unavailable": 3,
    }
    return min(failures, key=lambda item: priority.get(item[1], 9))


class LLMClient:
    @classmethod
    def resolve_providers(
        cls,
        provider_configs: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        resolved: List[Dict[str, Any]] = []
        default_base = (getattr(settings, "AI_API_BASE_URL", "") or "https://api.avalai.ir/v1").rstrip("/")
        for cfg in provider_configs or []:
            api_key = (cfg.get("api_key") or "").strip()
            model = (cfg.get("model") or "").strip()
            if not api_key or not model:
                continue
            resolved.append({
                "name": cfg.get("name") or model,
                "api_key": api_key,
                "base_url": (cfg.get("base_url") or default_base).rstrip("/"),
                "model": model,
                "fallback_models": list(cfg.get("fallback_models") or []),
                "timeout": int(cfg.get("timeout") or 25),
            })

        # Strictly honor Admin DB provider_configs when present; only fall back to .env standalone.
        if resolved:
            return resolved

        env_key = (getattr(settings, "AI_API_KEY", "") or "").strip()
        if env_key:
            env_model = (getattr(settings, "AI_MODEL", "gpt-4o-mini") or "gpt-4o-mini").strip()
            resolved.append({
                "name": "env-default",
                "api_key": env_key,
                "base_url": default_base,
                "model": env_model,
                "fallback_models": [],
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
        return {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "Tafakor-AI-Service/1.0",
        }

    @staticmethod
    def _models_for_provider(provider: Dict[str, Any], model_override: Optional[str]) -> List[str]:
        if model_override:
            return [model_override]
        primary = provider["model"]
        fallbacks = [m for m in provider.get("fallback_models", []) if m and m != primary]
        return [primary, *fallbacks]

    @staticmethod
    def _build_payload(
        messages: List[Dict[str, str]],
        chosen_model: str,
        temperature: float = 0.35,
        max_tokens: int = 1200,
        stream: bool = False,
    ) -> Dict[str, Any]:
        return {
            "model": chosen_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": stream,
        }

    @classmethod
    def _post_with_rate_limit_retry(
        cls,
        url: str,
        headers: Dict[str, str],
        payload: Dict[str, Any],
        timeout: int,
        stream: bool = False,
    ) -> requests.Response:
        resp = requests.post(url, json=payload, headers=headers, timeout=timeout, stream=stream)
        if getattr(resp, "status_code", None) == 429:
            wait_sec = _get_rate_limit_wait_seconds(resp)
            if wait_sec is not None:
                resp.close()
                logger.info("LLM 429 received; waiting %.2fs before single retry", wait_sec)
                time.sleep(wait_sec)
                resp = requests.post(url, json=payload, headers=headers, timeout=timeout, stream=stream)
        resp.raise_for_status()
        return resp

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
            raise LLMClientError(
                "هیچ پروایدر فعالی برای سرویس هوش مصنوعی تنظیم نشده است.",
                status_code=503,
                code="service_not_configured",
            )

        failures: List[Tuple[int, str, str, str]] = []
        for provider in providers:
            url = _normalize_chat_endpoint(provider["base_url"])
            headers = cls._build_headers(url, provider["api_key"])
            req_timeout = timeout or provider["timeout"]
            for chosen_model in cls._models_for_provider(provider, model):
                payload = cls._build_payload(
                    messages=messages,
                    chosen_model=chosen_model,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    stream=False,
                )
                try:
                    resp = cls._post_with_rate_limit_retry(
                        url, headers, payload, req_timeout, stream=False
                    )
                    body = resp.json()
                    content = body["choices"][0]["message"]["content"]
                    return (content or "").strip()
                except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
                    logger.warning(
                        "LLM provider '%s' (model=%s) failed: %s",
                        provider["name"],
                        chosen_model,
                        exc,
                    )
                    status_code, code, user_msg = _classify_exception(exc)
                    failures.append((status_code, code, user_msg, str(exc)))

        status_code, code, user_msg, tech = _pick_primary_failure(failures)
        raise LLMClientError(
            user_msg,
            status_code=status_code,
            code=code,
            technical_detail=tech,
        )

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
            raise LLMClientError(
                "هیچ پروایدر فعالی برای سرویس هوش مصنوعی تنظیم نشده است.",
                status_code=503,
                code="service_not_configured",
            )

        failures: List[Tuple[int, str, str, str]] = []
        for provider in providers:
            url = _normalize_chat_endpoint(provider["base_url"])
            headers = cls._build_headers(url, provider["api_key"])
            req_timeout = max(timeout or provider["timeout"], 35)
            for chosen_model in cls._models_for_provider(provider, model):
                payload = cls._build_payload(
                    messages=messages,
                    chosen_model=chosen_model,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    stream=True,
                )
                try:
                    with cls._post_with_rate_limit_retry(
                        url, headers, payload, req_timeout, stream=True
                    ) as resp:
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
                    logger.warning(
                        "LLM streaming provider '%s' (model=%s) failed: %s",
                        provider["name"],
                        chosen_model,
                        exc,
                    )
                    status_code, code, user_msg = _classify_exception(exc)
                    failures.append((status_code, code, user_msg, str(exc)))

        status_code, code, user_msg, tech = _pick_primary_failure(failures)
        raise LLMClientError(
            user_msg,
            status_code=status_code,
            code=code,
            technical_detail=tech,
        )
