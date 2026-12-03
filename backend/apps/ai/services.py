"""
Gateway service in main Tafakor backend connecting authenticated users (Web & Quran App)
to the decoupled ai_service microservice with quota, VIP/free-for-all controls,
Admin-managed AIProviderConfig, and QuranAyah hydration.
"""
import hashlib
import logging
from typing import Any, Dict, Iterator, List, Optional
import requests
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.ai.models import AIProviderConfig, EditorAIConfig, EditorAIDailyUsage
from apps.notes.models import Topic
from apps.subscriptions.utils import has_active_subscription

logger = logging.getLogger(__name__)

ALL_EDITOR_ACTIONS = [
    "proofread",
    "tone",
    "continue",
    "polish_post",
    "summarize",
    "review",
    "quran_suggest",
    "enrich_with_quran",
]


class EditorAIGatewayError(Exception):
    def __init__(self, message: str, status_code: int = 503, code: str = "editor_ai_error"):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


class EditorAIGatewayService:
    @staticmethod
    def _get_service_base_url() -> str:
        url = (getattr(settings, "AI_SERVICE_URL", "") or "").rstrip("/")
        if not url:
            raise EditorAIGatewayError(
                "سرویس هوش مصنوعی پیکربندی نشده است.",
                status_code=503,
                code="service_not_configured",
            )
        return url

    @staticmethod
    def _get_service_headers() -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        api_key = getattr(settings, "AI_SERVICE_API_KEY", "") or ""
        if api_key:
            headers["X-Service-Key"] = api_key
        return headers

    @classmethod
    def get_user_access_status(cls, user) -> Dict[str, Any]:
        config = EditorAIConfig.get_solo()
        has_vip = has_active_subscription(user, config.plugin_identifier)
        today = timezone.localdate()
        used_today = (
            EditorAIDailyUsage.objects.filter(user=user, date=today)
            .values_list("count", flat=True)
            .first()
            or 0
        )

        if has_vip:
            daily_limit = config.vip_daily_limit
            allowed_actions = list(ALL_EDITOR_ACTIONS)
        elif config.is_free_for_all:
            daily_limit = config.free_for_all_daily_limit
            allowed_actions = list(ALL_EDITOR_ACTIONS)
        else:
            daily_limit = config.free_daily_limit
            vip_only = set(config.vip_only_actions or [])
            allowed_actions = (
                [a for a in ALL_EDITOR_ACTIONS if a not in vip_only]
                if daily_limit > 0
                else []
            )

        remaining = None if daily_limit == 0 else max(0, daily_limit - used_today)
        return {
            "is_enabled": config.is_enabled,
            "is_free_for_all": config.is_free_for_all,
            "has_vip": has_vip,
            "plugin_identifier": config.plugin_identifier,
            "used_today": used_today,
            "daily_limit": daily_limit,
            "remaining": remaining,
            "unlimited": daily_limit == 0 and (has_vip or config.is_free_for_all),
            "allowed_actions": allowed_actions if config.is_enabled else [],
            "vip_only_actions": [] if (has_vip or config.is_free_for_all) else list(config.vip_only_actions or []),
        }

    @classmethod
    def ensure_access_and_quota(cls, user, action_key: str) -> Dict[str, Any]:
        status_info = cls.get_user_access_status(user)
        if not status_info["is_enabled"]:
            raise EditorAIGatewayError(
                "دستیار هوشمند ادیتور در حال حاضر غیرفعال است.",
                status_code=503,
                code="service_disabled",
            )

        if not status_info["has_vip"] and not status_info["is_free_for_all"]:
            if action_key in set(status_info["vip_only_actions"]):
                raise EditorAIGatewayError(
                    "این قابلیت ویژه کاربران دارای اشتراک VIP است.",
                    status_code=403,
                    code="subscription_required",
                )
            if status_info["daily_limit"] == 0:
                raise EditorAIGatewayError(
                    "برای استفاده از دستیار هوشمند ادیتور نیاز به اشتراک فعال دارید.",
                    status_code=403,
                    code="subscription_required",
                )

        daily_limit = status_info["daily_limit"]
        if daily_limit > 0 and status_info["used_today"] >= daily_limit:
            raise EditorAIGatewayError(
                "سقف استفادهٔ روزانه شما به پایان رسیده است.",
                status_code=429,
                code="quota_exceeded",
            )
        return status_info

    @staticmethod
    def record_usage(user) -> int:
        today = timezone.localdate()
        with transaction.atomic():
            obj, created = EditorAIDailyUsage.objects.get_or_create(
                user=user,
                date=today,
                defaults={"count": 1},
            )
            if not created:
                EditorAIDailyUsage.objects.filter(pk=obj.pk).update(
                    count=F("count") + 1,
                    updated_at=timezone.now(),
                )
                obj.refresh_from_db(fields=["count"])
            return obj.count

    @classmethod
    def _post_json(cls, path: str, payload: Dict[str, Any], timeout: Optional[int] = None) -> Dict[str, Any]:
        base_url = cls._get_service_base_url()
        req_timeout = timeout or getattr(settings, "AI_SERVICE_TIMEOUT", 15)
        try:
            resp = requests.post(
                f"{base_url}{path}",
                json=payload,
                headers=cls._get_service_headers(),
                timeout=req_timeout,
            )
        except requests.RequestException as exc:
            logger.warning("ai_service connection failed (%s): %s", path, exc)
            raise EditorAIGatewayError(
                "ارتباط با سرویس هوش مصنوعی برقرار نشد.",
                status_code=503,
                code="upstream_unavailable",
            ) from exc

        if resp.status_code >= 400:
            detail = "خطا در پردازش درخواست هوش مصنوعی."
            code = "upstream_error"
            try:
                err_body = resp.json()
                raw_detail = str(err_body.get("detail") or "").strip()
                raw_code = str(err_body.get("code") or "").strip()
                if raw_code:
                    code = raw_code
                if raw_detail and "http" not in raw_detail.lower() and "client error" not in raw_detail.lower():
                    detail = raw_detail
            except ValueError:
                pass
            if resp.status_code == 429 and code == "upstream_error":
                code = "rate_limited"
            raise EditorAIGatewayError(
                detail,
                status_code=503 if resp.status_code >= 500 else resp.status_code,
                code=code,
            )

        try:
            return resp.json()
        except ValueError as exc:
            raise EditorAIGatewayError(
                "پاسخ نامعتبر از سرویس هوش مصنوعی دریافت شد.",
                status_code=502,
                code="invalid_upstream_response",
            ) from exc

    @classmethod
    def _get_topic_context(cls, topic_id: Optional[int]) -> Dict[str, str]:
        if not topic_id:
            return {"topic_title": "", "topic_description": ""}
        topic = Topic.objects.filter(id=topic_id).only("id", "name", "description").first()
        if not topic:
            return {"topic_title": "", "topic_description": ""}
        return {
            "topic_title": topic.name or "",
            "topic_description": topic.description or "",
        }

    @classmethod
    def _collect_provider_configs(cls, pinned_provider: Optional[AIProviderConfig], purpose: str) -> List[Dict[str, Any]]:
        configs: List[Dict[str, Any]] = []
        seen = set()

        if pinned_provider and pinned_provider.is_active and (pinned_provider.api_key or "").strip():
            item = pinned_provider.to_runtime_dict()
            key = (item["base_url"], item["model"], item["api_key"])
            seen.add(key)
            configs.append(item)

        for item in AIProviderConfig.get_active_runtime_configs(purpose):
            key = (item["base_url"], item["model"], item["api_key"])
            if key not in seen:
                seen.add(key)
                configs.append(item)
        return configs

    @classmethod
    def get_llm_provider_configs(cls) -> List[Dict[str, Any]]:
        config = EditorAIConfig.get_solo()
        return cls._collect_provider_configs(config.llm_provider, AIProviderConfig.PURPOSE_LLM)

    @classmethod
    def get_embedding_provider_configs(cls) -> List[Dict[str, Any]]:
        config = EditorAIConfig.get_solo()
        return cls._collect_provider_configs(config.embedding_provider, AIProviderConfig.PURPOSE_EMBEDDING)

    @classmethod
    def refine(
        cls,
        user,
        action: str,
        text: str,
        tone: Optional[str] = None,
        topic_id: Optional[int] = None,
        selected_text: str = "",
    ) -> Dict[str, Any]:
        cls.ensure_access_and_quota(user, action)
        topic_ctx = cls._get_topic_context(topic_id)
        llm_providers = cls.get_llm_provider_configs()
        payload: Dict[str, Any] = {
            "action": action,
            "text": text,
            "tone": tone,
            "topic_title": topic_ctx["topic_title"],
            "topic_description": topic_ctx["topic_description"],
            "selected_text": selected_text,
            "stream": False,
        }
        if llm_providers:
            payload["llm_providers"] = llm_providers
        result = cls._post_json("/v1/editor/refine/", payload, timeout=30)
        cls.record_usage(user)
        result["quota"] = cls.get_user_access_status(user)
        return result

    @classmethod
    def stream_refine(
        cls,
        user,
        action: str,
        text: str,
        tone: Optional[str] = None,
        topic_id: Optional[int] = None,
        selected_text: str = "",
    ) -> Iterator[bytes]:
        cls.ensure_access_and_quota(user, action)
        base_url = cls._get_service_base_url()
        topic_ctx = cls._get_topic_context(topic_id)
        llm_providers = cls.get_llm_provider_configs()
        payload: Dict[str, Any] = {
            "action": action,
            "text": text,
            "tone": tone,
            "topic_title": topic_ctx["topic_title"],
            "topic_description": topic_ctx["topic_description"],
            "selected_text": selected_text,
            "stream": True,
        }
        if llm_providers:
            payload["llm_providers"] = llm_providers

        try:
            resp = requests.post(
                f"{base_url}/v1/editor/refine/",
                json=payload,
                headers=cls._get_service_headers(),
                timeout=45,
                stream=True,
            )
            resp.raise_for_status()
        except requests.RequestException as exc:
            logger.warning("ai_service streaming failed: %s", exc)
            raise EditorAIGatewayError(
                "ارتباط استریم با سرویس هوش مصنوعی برقرار نشد.",
                status_code=503,
                code="upstream_unavailable",
            ) from exc

        def _generator() -> Iterator[bytes]:
            charged = False
            try:
                for chunk in resp.iter_content(chunk_size=None):
                    if chunk:
                        if not charged:
                            text_chunk = chunk.decode("utf-8", errors="ignore")
                            if '"delta"' in text_chunk or '"done"' in text_chunk:
                                cls.record_usage(user)
                                charged = True
                        yield chunk
            finally:
                resp.close()

        return _generator()

    @classmethod
    def suggest_quran(
        cls,
        user,
        query: str,
        limit: int = 5,
        translation_edition_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        cls.ensure_access_and_quota(user, "quran_suggest")

        raw_key = f"{query.strip()}|{limit}".encode("utf-8")
        cache_key = f"editor_ai:quran_suggest:{hashlib.sha256(raw_key).hexdigest()}"
        result = cache.get(cache_key)

        if result is None:
            payload: Dict[str, Any] = {
                "query": query,
                "limit": limit,
                "use_embeddings": True,
            }
            llm_providers = cls.get_llm_provider_configs()
            emb_providers = cls.get_embedding_provider_configs()
            if llm_providers:
                payload["llm_providers"] = llm_providers
            if emb_providers:
                payload["embedding_provider"] = emb_providers[0]
            result = cls._post_json("/v1/quran/suggest/", payload)
            cache.set(cache_key, result, timeout=600)
        else:
            result = {
                **result,
                "suggestions": [dict(item) for item in result.get("suggestions", [])],
            }

        cls._hydrate_quran_translations(
            result.get("suggestions", []),
            translation_edition_id=translation_edition_id,
        )
        cls.record_usage(user)
        result["quota"] = cls.get_user_access_status(user)
        return result

    @classmethod
    def enrich_with_quran(
        cls,
        user,
        text: str,
        limit: int = 3,
        explain: bool = True,
        translation_edition_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        cls.ensure_access_and_quota(user, "enrich_with_quran")
        payload: Dict[str, Any] = {
            "text": text,
            "limit": limit,
            "use_embeddings": True,
            "explain": explain,
        }
        llm_providers = cls.get_llm_provider_configs()
        emb_providers = cls.get_embedding_provider_configs()
        if llm_providers:
            payload["llm_providers"] = llm_providers
        if emb_providers:
            payload["embedding_provider"] = emb_providers[0]

        result = cls._post_json(
            "/v1/editor/enrich-with-quran/",
            payload,
            timeout=25,
        )
        cls._hydrate_quran_translations(
            result.get("suggestions", []),
            translation_edition_id=translation_edition_id,
        )
        cls.record_usage(user)
        result["quota"] = cls.get_user_access_status(user)
        return result

    @classmethod
    def review(
        cls,
        user,
        text: str,
        selected_text: str = "",
        topic_id: Optional[int] = None,
        check_citations: bool = True,
        limit: int = 6,
        translation_edition_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        cls.ensure_access_and_quota(user, "review")
        topic_ctx = cls._get_topic_context(topic_id)
        llm_providers = cls.get_llm_provider_configs()
        provider_sig = "|".join(f"{p['base_url']}:{p['model']}" for p in llm_providers)
        raw_key = (
            f"{text}|{selected_text}|{topic_id or 0}|{check_citations}|{limit}|{provider_sig}"
        ).encode("utf-8")
        cache_key = f"editor_ai:review:{hashlib.sha256(raw_key).hexdigest()}"
        result = cache.get(cache_key)

        if result is None:
            payload: Dict[str, Any] = {
                "text": text,
                "selected_text": selected_text,
                "topic_title": topic_ctx["topic_title"],
                "topic_description": topic_ctx["topic_description"],
                "check_citations": check_citations,
                "limit": limit,
                # Keep review fast & preserve RPM quota: citation lookup uses sub-15ms
                # direct reference + normalized lexical matching (semantic stays on quran-suggest/enrich).
                "use_embeddings": False,
            }
            if llm_providers:
                payload["llm_providers"] = llm_providers

            result = cls._post_json("/v1/editor/review/", payload, timeout=48)
            cache.set(cache_key, result, timeout=90)
        else:
            result = {
                **result,
                "items": [dict(item) for item in result.get("items", [])],
                "related_ayahs": [dict(a) for a in result.get("related_ayahs", [])],
            }

        cls._hydrate_quran_translations(
            result.get("related_ayahs", []),
            translation_edition_id=translation_edition_id,
        )
        cls.record_usage(user)
        result["quota"] = cls.get_user_access_status(user)
        return result

    @staticmethod
    def _hydrate_quran_translations(
        suggestions: List[Dict[str, Any]],
        translation_edition_id: Optional[str] = None,
    ) -> None:
        """
        Replaces translation_text with the user's selected QuranEdition from local QuranAyah
        using a single bulk query (zero N+1 queries).
        """
        if not suggestions or not translation_edition_id:
            return

        pairs = [
            (item["surah_number"], item["ayah_number"])
            for item in suggestions
            if item.get("surah_number") and item.get("ayah_number")
        ]
        if not pairs:
            return

        try:
            from plugins.quran.models import QuranAyah
        except ImportError:
            return

        q_filter = Q()
        for surah_num, ayah_num in pairs:
            q_filter |= Q(surah_id=surah_num, number_in_surah=ayah_num)

        rows = (
            QuranAyah.objects.filter(edition_id=translation_edition_id)
            .filter(q_filter)
            .values_list("surah_id", "number_in_surah", "text")
        )
        trans_map = {(s, a): txt for s, a, txt in rows}
        if not trans_map:
            return

        for item in suggestions:
            key = (item.get("surah_number"), item.get("ayah_number"))
            if key in trans_map:
                item["translation_text"] = trans_map[key]
                item["translation_edition_id"] = translation_edition_id
