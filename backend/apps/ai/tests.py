from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from apps.ai.models import AIProviderConfig, EditorAIConfig, EditorAIDailyUsage
from apps.notes.models import Topic
from apps.subscriptions.models import SubscriptionPlan, UserSubscription
from apps.subscriptions.utils import invalidate_user_subscription_cache
from plugins.quran.models import QuranAyah, QuranEdition, QuranSurah

User = get_user_model()


@override_settings(
    AI_SERVICE_URL="http://ai-service-mock:8010",
    AI_SERVICE_API_KEY="gateway-secret",
    AI_SERVICE_TIMEOUT=10,
)
class EditorAIGatewayTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(phone="09120001111", password="pass12345")
        self.vip_user = User.objects.create_user(phone="09120002222", password="pass12345")
        invalidate_user_subscription_cache(self.user.id)
        invalidate_user_subscription_cache(self.vip_user.id)

        self.topic = Topic.objects.create(
            name="تدبر در قرآن",
            description="یادداشت‌های قرآنی و معنوی",
            created_by=self.user,
        )

        self.plan = SubscriptionPlan.objects.create(
            plugin_identifier="quran",
            sku="quran_vip_test",
            title="اشتراک تست قرآن",
            duration_days=30,
            price=100000,
            is_active=True,
        )
        UserSubscription.objects.create(
            user=self.vip_user,
            plugin_identifier="quran",
            plan=self.plan,
            status="active",
            starts_at=timezone.now() - timedelta(days=1),
            expires_at=timezone.now() + timedelta(days=29),
            source="gift",
        )

        EditorAIConfig.objects.update_or_create(
            pk=1,
            defaults={
                "is_enabled": True,
                "is_free_for_all": False,
                "plugin_identifier": "quran",
                "free_daily_limit": 2,
                "free_for_all_daily_limit": 0,
                "vip_daily_limit": 0,
                "vip_only_actions": ["tone", "polish_post", "enrich_with_quran"],
            },
        )
        cache.clear()

    def tearDown(self):
        cache.clear()

    def test_unauthenticated_user_is_rejected(self):
        endpoints = [
            ("get", "/api/ai/editor/status/", None),
            ("post", "/api/ai/editor/refine/", {"action": "proofread", "text": "سلام"}),
            ("post", "/api/ai/editor/review/", {"text": "سلام دنیا"}),
            ("post", "/api/ai/editor/quran-suggest/", {"query": "صبر"}),
            ("post", "/api/ai/editor/enrich-with-quran/", {"text": "متن تستی"}),
            ("get", "/api/notes/editor-ai/status/", None),
            ("post", "/api/notes/editor-ai/review/", {"text": "سلام دنیا"}),
        ]
        for method, url, payload in endpoints:
            resp = getattr(self.client, method)(url, payload, format="json")
            self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED, f"Expected 401 on {url}")

    def test_status_endpoint_reflects_free_vs_vip_and_free_for_all(self):
        self.client.force_authenticate(user=self.user)
        res_free = self.client.get("/api/ai/editor/status/")
        self.assertEqual(res_free.status_code, status.HTTP_200_OK)
        self.assertFalse(res_free.json()["has_vip"])
        self.assertFalse(res_free.json()["is_free_for_all"])
        self.assertEqual(res_free.json()["daily_limit"], 2)
        self.assertNotIn("tone", res_free.json()["allowed_actions"])
        self.assertIn("proofread", res_free.json()["allowed_actions"])

        cfg = EditorAIConfig.get_solo()
        cfg.is_free_for_all = True
        cfg.save()

        res_open = self.client.get("/api/ai/editor/status/")
        self.assertTrue(res_open.json()["is_free_for_all"])
        self.assertTrue(res_open.json()["unlimited"])
        self.assertIn("tone", res_open.json()["allowed_actions"])
        self.assertIn("enrich_with_quran", res_open.json()["allowed_actions"])

    @patch("apps.ai.services.requests.post")
    def test_vip_only_action_blocked_when_not_free_for_all_and_unlocked_when_free_for_all(self, mock_post):
        mock_resp = MagicMock(status_code=200)
        mock_resp.json.return_value = {"action": "tone", "tone": "literary", "result": "متن ادبی‌شده"}
        mock_post.return_value = mock_resp

        self.client.force_authenticate(user=self.user)

        blocked = self.client.post(
            "/api/ai/editor/refine/",
            {"action": "tone", "tone": "literary", "text": "سلام", "topic_id": self.topic.id},
            format="json",
        )
        self.assertEqual(blocked.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(blocked.json()["code"], "subscription_required")
        self.assertEqual(mock_post.call_count, 0)

        cfg = EditorAIConfig.get_solo()
        cfg.is_free_for_all = True
        cfg.save()

        allowed = self.client.post(
            "/api/ai/editor/refine/",
            {"action": "tone", "tone": "literary", "text": "سلام", "topic_id": self.topic.id},
            format="json",
        )
        self.assertEqual(allowed.status_code, status.HTTP_200_OK)
        self.assertEqual(allowed.json()["result"], "متن ادبی‌شده")
        sent_payload = mock_post.call_args.kwargs["json"]
        self.assertEqual(sent_payload["topic_title"], "تدبر در قرآن")
        self.assertEqual(mock_post.call_args.kwargs["headers"]["X-Service-Key"], "gateway-secret")

    @patch("apps.ai.services.requests.post")
    def test_daily_quota_enforced_for_non_vip_and_bypassed_for_vip(self, mock_post):
        mock_resp = MagicMock(status_code=200)
        mock_resp.json.return_value = {"action": "proofread", "tone": None, "result": "متن اصلاح‌شده"}
        mock_post.return_value = mock_resp

        self.client.force_authenticate(user=self.user)
        for _ in range(2):
            ok_resp = self.client.post(
                "/api/ai/editor/refine/",
                {"action": "proofread", "text": "متن"},
                format="json",
            )
            self.assertEqual(ok_resp.status_code, status.HTTP_200_OK)

        limit_resp = self.client.post(
            "/api/ai/editor/refine/",
            {"action": "proofread", "text": "متن"},
            format="json",
        )
        self.assertEqual(limit_resp.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(limit_resp.json()["code"], "quota_exceeded")

        self.client.force_authenticate(user=self.vip_user)
        vip_resp = self.client.post(
            "/api/ai/editor/refine/",
            {"action": "tone", "tone": "literary", "text": "درباره صبر"},
            format="json",
        )
        self.assertEqual(vip_resp.status_code, status.HTTP_200_OK)

        vip_enrich = self.client.post(
            "/api/ai/editor/enrich-with-quran/",
            {"text": "درباره صبر"},
            format="json",
        )
        self.assertEqual(vip_enrich.status_code, status.HTTP_200_OK)

    @patch("apps.ai.services.requests.post")
    def test_service_disabled_blocks_all_requests(self, mock_post):
        cfg = EditorAIConfig.get_solo()
        cfg.is_enabled = False
        cfg.save()

        self.client.force_authenticate(user=self.vip_user)
        resp = self.client.post(
            "/api/ai/editor/refine/",
            {"action": "proofread", "text": "متن"},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(resp.json()["code"], "service_disabled")
        self.assertEqual(mock_post.call_count, 0)

    @patch("apps.ai.services.requests.post")
    def test_quran_suggest_hydrates_selected_translation_edition(self, mock_post):
        surah = QuranSurah.objects.create(
            number=94,
            name="الشرح",
            english_name="Ash-Sharh",
            english_name_translation="The Relief",
            revelation_type="Meccan",
            ayah_count=8,
        )
        edition = QuranEdition.objects.create(
            identifier="fa.ansarian",
            name="ترجمه انصاریان",
            english_name="Ansarian",
            language="fa",
            type="translation",
        )
        QuranAyah.objects.create(
            edition=edition,
            surah=surah,
            number=6095,
            number_in_surah=5,
            juz=30,
            text="پس بی‌تردید با دشواری آسانی است (ترجمه انصاریان)",
            normalized_text="پس بیتردید با دشواری اسانی است",
        )

        mock_resp = MagicMock(status_code=200)
        mock_resp.json.return_value = {
            "query": "آسانی بعد از سختی",
            "search_mode": "hybrid",
            "suggestions": [
                {
                    "external_id": "94:5",
                    "surah_number": 94,
                    "ayah_number": 5,
                    "surah_name": "الشرح",
                    "reference": "سوره الشرح - آیه 5",
                    "arabic_text": "فَإِنَّ مَعَ الْعُسْرِ يُسْرًا",
                    "translation_text": "ترجمه پیش‌فرض سرویس",
                    "score": 0.95,
                    "match_type": "hybrid",
                }
            ],
        }
        mock_post.return_value = mock_resp

        self.client.force_authenticate(user=self.user)
        resp = self.client.post(
            "/api/ai/editor/quran-suggest/",
            {"query": "آسانی بعد از سختی", "translation_edition_id": "fa.ansarian"},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        sug = resp.json()["suggestions"][0]
        self.assertEqual(sug["translation_text"], "پس بی‌تردید با دشواری آسانی است (ترجمه انصاریان)")
        self.assertEqual(sug["translation_edition_id"], "fa.ansarian")

        resp2 = self.client.post(
            "/api/ai/editor/quran-suggest/",
            {"query": "آسانی بعد از سختی", "translation_edition_id": "fa.ansarian"},
            format="json",
        )
        self.assertEqual(resp2.status_code, status.HTTP_200_OK)
        self.assertEqual(mock_post.call_count, 1)
        usage = EditorAIDailyUsage.objects.get(user=self.user)
        self.assertEqual(usage.count, 2)

    @patch("apps.ai.services.requests.post")
    def test_streaming_refine_proxies_sse_and_records_usage(self, mock_post):
        mock_resp = MagicMock(status_code=200)
        mock_resp.iter_content.return_value = iter([
            b'data: {"delta": "\\u0633\\u0644\\u0627\\u0645"}\n\n',
            b'data: {"done": true, "result": "\\u0633\\u0644\\u0627\\u0645"}\n\n',
        ])
        mock_post.return_value = mock_resp

        self.client.force_authenticate(user=self.user)
        resp = self.client.post(
            "/api/ai/editor/refine/",
            {"action": "proofread", "text": "سلام", "stream": True},
            format="json",
            HTTP_ACCEPT="text/event-stream",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp["Content-Type"].startswith("text/event-stream"))
        content = b"".join(resp.streaming_content)
        self.assertIn(b'"done": true', content)
        self.assertEqual(EditorAIDailyUsage.objects.get(user=self.user).count, 1)

    @override_settings(AI_API_KEY="", AI_MODEL="")
    @patch("apps.ai.services.requests.post")
    def test_db_ai_provider_config_forwarded_without_env_and_key_masked(self, mock_post):
        backup = AIProviderConfig.objects.create(
            name="Backup LLM",
            purpose=AIProviderConfig.PURPOSE_LLM,
            base_url="https://backup.example/v1",
            api_key="sk-backup-9999",
            model_name="backup-model",
            priority=20,
            is_default=False,
            is_active=True,
        )
        primary = AIProviderConfig.objects.create(
            name="Primary LLM",
            purpose=AIProviderConfig.PURPOSE_LLM,
            base_url="https://openrouter.ai/api/v1",
            api_key="sk-primary-1234",
            model_name="google/gemma-4-31b-it:free",
            priority=10,
            is_default=True,
            is_active=True,
        )
        emb = AIProviderConfig.objects.create(
            name="Embedder",
            purpose=AIProviderConfig.PURPOSE_EMBEDDING,
            base_url="https://openrouter.ai/api/v1",
            api_key="sk-emb-5678",
            model_name="openai/text-embedding-3-small",
            is_default=True,
            is_active=True,
        )
        self.assertEqual(primary.masked_api_key(), "sk-p••••1234")
        self.assertNotIn("sk-primary-1234", primary.masked_api_key())

        mock_resp = MagicMock(status_code=200)
        mock_resp.json.return_value = {"action": "proofread", "tone": None, "result": "اصلاح‌شده"}
        mock_post.return_value = mock_resp

        self.client.force_authenticate(user=self.user)
        resp = self.client.post(
            "/api/ai/editor/refine/",
            {"action": "proofread", "text": "متن تست"},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        sent_providers = mock_post.call_args.kwargs["json"]["llm_providers"]
        self.assertEqual([p["name"] for p in sent_providers], [primary.name, backup.name])
        self.assertEqual(sent_providers[0]["api_key"], "sk-primary-1234")
        self.assertNotIn("sk-primary-1234", str(resp.json()))

        mock_resp.json.return_value = {"query": "صبر", "search_mode": "hybrid", "suggestions": []}
        self.client.post("/api/ai/editor/quran-suggest/", {"query": "صبر"}, format="json")
        self.assertEqual(mock_post.call_args.kwargs["json"]["embedding_provider"]["model"], emb.model_name)

    @patch("apps.ai.services.requests.post")
    def test_review_gateway_hydrates_related_ayahs_and_records_quota(self, mock_post):
        surah = QuranSurah.objects.create(
            number=94,
            name="الشرح",
            english_name="Ash-Sharh",
            english_name_translation="The Relief",
            revelation_type="Meccan",
            ayah_count=8,
        )
        edition = QuranEdition.objects.create(
            identifier="fa.ansarian",
            name="انصاریان",
            english_name="Ansarian",
            language="fa",
            type="translation",
        )
        QuranAyah.objects.create(
            edition=edition,
            surah=surah,
            number=6095,
            number_in_surah=5,
            juz=30,
            text="ترجمه انصاریان: پس بی‌تردید با دشواری آسانی هست.",
            normalized_text="ترجمه انصاریان پس بیتردید با دشواری اسانی هست",
        )

        mock_resp = MagicMock(status_code=200)
        mock_resp.json.return_value = {
            "summary": "متن خوب",
            "items": [
                {
                    "id": "rev_1",
                    "category": "typo",
                    "severity": "error",
                    "original": "میخوام",
                    "replacement": "می‌خواهم",
                    "reason": "نیم‌فاصله",
                    "start_offset": 0,
                    "end_offset": 6,
                }
            ],
            "related_ayahs": [
                {
                    "external_id": "94:5",
                    "surah_number": 94,
                    "ayah_number": 5,
                    "arabic_text": "فَإِنَّ مَعَ الْعُسْرِ يُسْرًا",
                    "translation_text": "ترجمه پیش‌فرض",
                }
            ],
            "search_mode": "lexical_only",
        }
        mock_post.return_value = mock_resp

        self.client.force_authenticate(user=self.user)
        resp = self.client.post(
            "/api/ai/editor/review/",
            {"text": "میخوام بنویسم", "translation_edition_id": "fa.ansarian"},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.json()
        self.assertEqual(data["items"][0]["replacement"], "می‌خواهم")
        self.assertEqual(data["related_ayahs"], [])
        self.assertFalse(mock_post.call_args.kwargs["json"]["check_citations"])
        self.assertEqual(data["quota"]["used_today"], 1)

    @patch("apps.ai.services.requests.post")
    def test_stream_refine_error_event_does_not_charge_daily_quota(self, mock_post):
        mock_stream_resp = MagicMock(status_code=200)
        mock_stream_resp.raise_for_status.return_value = None
        mock_stream_resp.iter_content.return_value = [
            b'data: {"error": "\xd8\xaa\xd8\xb1\xd8\xa7\xd9\x81\xdb\x8c\xda\xa9 \xd8\xa8\xd8\xa7\xd9\x84\xd8\xa7\xd8\xb3\xd8\xaa", "code": "rate_limited", "status_code": 429}\n\n'
        ]
        mock_post.return_value = mock_stream_resp

        self.client.force_authenticate(user=self.user)
        resp = self.client.post(
            "/api/ai/editor/refine/",
            {"action": "proofread", "text": "متن تست", "stream": True},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        _ = b"".join(resp.streaming_content)
        self.assertEqual(EditorAIDailyUsage.objects.filter(user=self.user).count(), 0)

    @patch("apps.ai.services.requests.post")
    def test_upstream_429_preserves_rate_limited_code_and_status(self, mock_post):
        mock_resp = MagicMock(status_code=429)
        mock_resp.json.return_value = {
            "detail": "ترافیک درخواست‌های سرویس هوش مصنوعی موقتاً بالاست.",
            "code": "rate_limited",
        }
        mock_post.return_value = mock_resp

        self.client.force_authenticate(user=self.user)
        resp = self.client.post(
            "/api/ai/editor/review/",
            {"text": "متن تست برای بررسی"},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(resp.json()["code"], "rate_limited")
