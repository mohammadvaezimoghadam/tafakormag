import json
from unittest.mock import patch
import requests
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from knowledge.services.ingestion_service import KnowledgeIngestionService
from knowledge.services.search_service import invalidate_vector_cache


@override_settings(
    AI_SERVICE_API_KEY="test-secret-key",
    AI_API_KEY="fake-llm-key",
    AI_EMBEDDING_API_KEY="",
)
class EditorEndpointsTests(TestCase):
    def setUp(self):
        invalidate_vector_cache()
        self.client = APIClient()
        self.headers = {"HTTP_X_SERVICE_KEY": "test-secret-key"}

        KnowledgeIngestionService.upsert_documents(
            [
                {
                    "source": "quran",
                    "external_id": "2:255",
                    "title": "سوره البقرة - آیه 255",
                    "content": "اللَّهُ لَا إِلَٰهَ إِلَّا هُوَ الْحَيُّ الْقَيُّومُ",
                    "secondary_content": "خداوند معبودی جز او نیست که زنده و پاینده است.",
                    "metadata": {"surah_number": 2, "ayah_number": 255, "surah_name": "البقرة"},
                },
                {
                    "source": "quran",
                    "external_id": "94:5",
                    "title": "سوره الشرح - آیه 5",
                    "content": "فَإِنَّ مَعَ الْعُسْرِ يُسْرًا",
                    "secondary_content": "پس بی‌گمان با دشواری آسانی است.",
                    "metadata": {"surah_number": 94, "ayah_number": 5, "surah_name": "الشرح"},
                },
                {
                    "source": "quran",
                    "external_id": "13:28",
                    "title": "سوره الرعد - آیه 28",
                    "content": "أَلَا بِذِكْرِ اللَّهِ تَطْمَئِنُّ الْقُلُوبُ",
                    "secondary_content": "آگاه باشید که با یاد خدا دل‌ها آرامش می‌یابد.",
                    "metadata": {"surah_number": 13, "ayah_number": 28, "surah_name": "الرعد"},
                },
            ],
            generate_embeddings=False,
        )

    def tearDown(self):
        invalidate_vector_cache()

    def test_editor_endpoints_require_service_key(self):
        for url, body in [
            ("/v1/editor/refine/", {"action": "proofread", "text": "سلام"}),
            ("/v1/editor/review/", {"text": "سلام دنیا"}),
            ("/v1/quran/suggest/", {"query": "صبر"}),
            ("/v1/editor/enrich-with-quran/", {"text": "درباره صبر و امید"}),
        ]:
            resp = self.client.post(url, body, format="json")
            self.assertEqual(resp.status_code, 403, f"Expected 403 for {url}")

    @override_settings(AI_API_KEY="")
    def test_refine_returns_503_when_llm_unconfigured(self):
        resp = self.client.post(
            "/v1/editor/refine/",
            {"action": "proofread", "text": "من میخوام بنویسم"},
            format="json",
            **self.headers,
        )
        self.assertEqual(resp.status_code, 503)

    @patch("editor.services.editor_service.LLMClient.chat_completion")
    def test_refine_actions_sync(self, mock_chat):
        mock_chat.return_value = "من می‌خواهم با دقت بیشتری بنویسم."

        resp = self.client.post(
            "/v1/editor/refine/",
            {
                "action": "tone",
                "tone": "literary",
                "topic_title": "تدبر در قرآن",
                "text": "من میخوام دقیقتر بنویسم",
            },
            format="json",
            **self.headers,
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["action"], "tone")
        self.assertEqual(body["tone"], "literary")
        self.assertEqual(body["result"], "من می‌خواهم با دقت بیشتری بنویسم.")

        sent_messages = mock_chat.call_args.kwargs["messages"]
        self.assertIn("تدبر در قرآن", sent_messages[1]["content"])
        self.assertIn("ادبی", sent_messages[1]["content"])

    @patch("editor.services.editor_service.LLMClient.stream_chat_completion")
    def test_refine_streaming_sse(self, mock_stream):
        mock_stream.return_value = iter(["سلام ", "دنیا"])

        resp = self.client.post(
            "/v1/editor/refine/",
            {"action": "proofread", "text": "سلام دنیا", "stream": True},
            format="json",
            HTTP_ACCEPT="text/event-stream",
            **self.headers,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp["Content-Type"].startswith("text/event-stream"))

        raw_chunks = b"".join(resp.streaming_content).decode("utf-8")
        events = [
            json.loads(line[6:])
            for line in raw_chunks.strip().splitlines()
            if line.startswith("data: ")
        ]
        self.assertEqual(events[0], {"delta": "سلام "})
        self.assertEqual(events[1], {"delta": "دنیا"})
        self.assertEqual(events[2], {"done": True, "result": "سلام دنیا"})

    @patch("editor.services.editor_service.LLMClient.chat_completion")
    def test_suggest_quran_direct_ref_and_intent_expansion(self, mock_chat):
        # 1. Direct reference needs zero LLM calls
        direct_resp = self.client.post(
            "/v1/quran/suggest/",
            {"query": "آیت الکرسی", "use_embeddings": False},
            format="json",
            **self.headers,
        )
        self.assertEqual(direct_resp.status_code, 200)
        self.assertEqual(mock_chat.call_count, 0)
        self.assertEqual(direct_resp.json()["suggestions"][0]["external_id"], "2:255")

        # 2. Indirect conceptual query expands via LLM and returns authentic DB ayah
        mock_chat.return_value = "یاد خدا آرامش دل"
        indirect_resp = self.client.post(
            "/v1/quran/suggest/",
            {"query": "وقتی مضطربم چی بخونم", "use_embeddings": False},
            format="json",
            **self.headers,
        )
        self.assertEqual(indirect_resp.status_code, 200)
        data = indirect_resp.json()
        self.assertEqual(data["expanded_query"], "یاد خدا آرامش دل")
        self.assertEqual(data["suggestions"][0]["external_id"], "13:28")
        self.assertEqual(
            data["suggestions"][0]["arabic_text"],
            "أَلَا بِذِكْرِ اللَّهِ تَطْمَئِنُّ الْقُلُوبُ",
        )

    @patch("editor.services.editor_service.LLMClient.chat_completion")
    def test_enrich_with_quran_returns_db_ayah_and_reason(self, mock_chat):
        mock_chat.side_effect = [
            "دشواری آسانی",
            '["این آیه نوید می‌دهد که همراه هر سختی، گشایش و آسانی وجود دارد."]',
        ]

        resp = self.client.post(
            "/v1/editor/enrich-with-quran/",
            {
                "text": "در روزهای سخت زندگی نباید امیدمان را از دست بدهیم و باید صبور باشیم.",
                "limit": 1,
                "use_embeddings": False,
                "explain": True,
            },
            format="json",
            **self.headers,
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["extracted_theme"], "دشواری آسانی")
        self.assertEqual(len(body["suggestions"]), 1)
        self.assertEqual(body["suggestions"][0]["external_id"], "94:5")
        self.assertEqual(body["suggestions"][0]["arabic_text"], "فَإِنَّ مَعَ الْعُسْرِ يُسْرًا")
        self.assertIn("سختی", body["suggestions"][0]["reason"])

    @override_settings(AI_API_KEY="")
    @patch("editor.services.llm_client.requests.post")
    def test_runtime_llm_providers_work_without_env_and_failover(self, mock_post):
        fail_resp = requests.Timeout("Primary timeout")
        ok_resp = type("Resp", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: {"choices": [{"message": {"content": "خروجی از پروایدر دوم"}}]},
        })()
        mock_post.side_effect = [fail_resp, ok_resp]

        resp = self.client.post(
            "/v1/editor/refine/",
            {
                "action": "proofread",
                "text": "متن تست",
                "llm_providers": [
                    {
                        "name": "Primary",
                        "api_key": "key-1",
                        "base_url": "https://primary.example/v1",
                        "model": "model-1",
                    },
                    {
                        "name": "Backup",
                        "api_key": "key-2",
                        "base_url": "https://backup.example/v1",
                        "model": "model-2",
                    },
                ],
            },
            format="json",
            **self.headers,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["result"], "خروجی از پروایدر دوم")
        self.assertEqual(mock_post.call_count, 2)
        self.assertIn("backup.example", mock_post.call_args_list[1].args[0])

    @override_settings(AI_API_KEY="fake-llm-key")
    @patch("editor.services.llm_client.requests.post")
    def test_streaming_decodes_utf8_persian_bytes_when_charset_omitted(self, mock_post):
        class _FakeStreamResp:
            encoding = "ISO-8859-1"

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def raise_for_status(self):
                return None

            def iter_lines(self, decode_unicode=False):
                assert decode_unicode is False
                yield 'data: {"choices":[{"delta":{"content":"سلام "}}]}'.encode("utf-8")
                yield 'data: {"choices":[{"delta":{"content":"تفکر"}}]}'.encode("utf-8")
                yield b"data: [DONE]"

        mock_post.return_value = _FakeStreamResp()
        resp = self.client.post(
            "/v1/editor/refine/",
            {"action": "proofread", "text": "سلام تفکر", "stream": True},
            format="json",
            **self.headers,
        )
        self.assertEqual(resp.status_code, 200)
        raw_chunks = b"".join(resp.streaming_content).decode("utf-8")
        self.assertIn('"result": "سلام تفکر"', raw_chunks)

    @patch("editor.services.editor_service.LLMClient.chat_completion")
    def test_review_returns_grounded_offsets_filters_hallucinations_and_finds_ayahs(self, mock_chat):
        draft = "این متن تستی است که درباره آرامش دل با یاد خدا و آیت الکرسی می‌نویسم و میخوام بهتر شود."
        mock_chat.return_value = """```json
{
  "summary": "متن خوبی است و یک اصلاح نگارشی دارد.",
  "items": [
    {
      "category": "typo",
      "severity": "error",
      "original": "میخوام",
      "replacement": "می‌خواهم",
      "reason": "اصلاح املا و نیم‌فاصله"
    },
    {
      "category": "style",
      "severity": "suggestion",
      "original": "عبارت ناموجود در متن",
      "replacement": "جایگزین",
      "reason": "باید حذف شود چون در متن نیست"
    }
  ]
}
```"""

        resp = self.client.post(
            "/v1/editor/review/",
            {
                "text": draft,
                "check_citations": True,
                "use_embeddings": False,
                "limit": 5,
            },
            format="json",
            **self.headers,
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["summary"], "متن خوبی است و یک اصلاح نگارشی دارد.")
        self.assertEqual(len(body["items"]), 1)

        item = body["items"][0]
        self.assertEqual(item["id"], "rev_1")
        self.assertEqual(item["original"], "میخوام")
        self.assertEqual(item["replacement"], "می‌خواهم")
        self.assertEqual(draft[item["start_offset"] : item["end_offset"]], "میخوام")
        self.assertTrue(any(a["external_id"] == "2:255" for a in body["related_ayahs"]))

    @patch("editor.services.editor_service.LLMClient.chat_completion")
    def test_review_with_selected_text_computes_global_offsets(self, mock_chat):
        full = "پاراگراف اول سالم است.\n\nاین بخش خیلی گنگ است و نیاز به اصلاح دارد."
        selected = "این بخش خیلی گنگ است"
        mock_chat.return_value = json.dumps(
            {
                "summary": "بازبینی بخش انتخاب‌شده",
                "items": [
                    {
                        "category": "clarity",
                        "severity": "suggestion",
                        "original": "خیلی گنگ است",
                        "replacement": "نیاز به توضیح روشن‌تر دارد",
                        "reason": "بیان رسمی‌تر و دقیق‌تر",
                    }
                ],
            },
            ensure_ascii=False,
        )

        resp = self.client.post(
            "/v1/editor/review/",
            {"text": full, "selected_text": selected, "check_citations": False},
            format="json",
            **self.headers,
        )
        self.assertEqual(resp.status_code, 200)
        item = resp.json()["items"][0]
        self.assertEqual(full[item["start_offset"] : item["end_offset"]], "خیلی گنگ است")
