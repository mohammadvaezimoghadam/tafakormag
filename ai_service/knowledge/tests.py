from unittest.mock import patch
from django.core.management import call_command
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from knowledge.models import KnowledgeDocument, KnowledgeSyncState
from knowledge.services.embedding_client import EmbeddingClient
from knowledge.services.ingestion_service import KnowledgeIngestionService
from knowledge.services.normalizer import normalize_text
from knowledge.services.quran_parser import parse_quran_references, parse_surah_only_reference
from knowledge.services.search_service import invalidate_vector_cache


class NormalizerAndParserTests(TestCase):
    def test_normalize_text_unifies_arabic_persian_and_digits(self):
        raw = "بِسْمِ اللَّهِ الرَّحْمَٰنِ الرَّحِيمِ ٢٥٥ ي ك ة"
        norm = normalize_text(raw)
        self.assertEqual(norm, "بسم الله الرحمن الرحیم 255 ی ک ه")

    def test_parse_quran_references_formats(self):
        self.assertEqual(parse_quran_references("2:255"), [(2, 255)])
        self.assertEqual(parse_quran_references("۲:۲۵۵"), [(2, 255)])
        self.assertEqual(parse_quran_references("سوره بقره آیه ۲۵۵"), [(2, 255)])
        self.assertEqual(parse_quran_references("بقره 255"), [(2, 255)])
        self.assertEqual(parse_quran_references("آیت الکرسی"), [(2, 255)])
        self.assertEqual(parse_quran_references("الشرح ۵"), [(94, 5)])
        self.assertEqual(parse_quran_references("ایه شیشم فاتحه"), [(1, 6)])
        self.assertEqual(parse_quran_references("آیه ششم سوره حمد"), [(1, 6)])
        self.assertEqual(parse_quran_references("۶ فاتحه"), [(1, 6)])
        self.assertEqual(parse_quran_references("6 فاتحه"), [(1, 6)])
        self.assertEqual(parse_quran_references("ایه بیست و پنجم بقره"), [(2, 25)])
        self.assertEqual(parse_quran_references("آیه آخر فاتحه"), [(1, 7)])
        self.assertEqual(parse_quran_references("آیه سوم آل عمران"), [(3, 3)])
        self.assertEqual(parse_surah_only_reference("فاتحه"), 1)
        self.assertEqual(parse_surah_only_reference("سوره حمد"), 1)
        self.assertIsNone(parse_surah_only_reference("آرامش دل"))


@override_settings(AI_SERVICE_API_KEY="test-secret-key", AI_EMBEDDING_API_KEY="")
class KnowledgeAPISecurityTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_health_is_public(self):
        resp = self.client.get("/v1/health/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["status"], "healthy")

    def test_search_requires_valid_service_key(self):
        resp_no_key = self.client.post("/v1/knowledge/search/", {"query": "الله"}, format="json")
        self.assertEqual(resp_no_key.status_code, 403)

        resp_wrong_key = self.client.post(
            "/v1/knowledge/search/",
            {"query": "الله"},
            format="json",
            HTTP_X_SERVICE_KEY="wrong",
        )
        self.assertEqual(resp_wrong_key.status_code, 403)

        resp_ok = self.client.post(
            "/v1/knowledge/search/",
            {"query": "الله"},
            format="json",
            HTTP_X_SERVICE_KEY="test-secret-key",
        )
        self.assertEqual(resp_ok.status_code, 200)

    @override_settings(AI_SERVICE_API_KEY="")
    def test_fail_closed_when_service_key_unconfigured(self):
        resp = self.client.get("/v1/knowledge/stats/")
        self.assertEqual(resp.status_code, 403)


@override_settings(
    AI_SERVICE_API_KEY="test-secret-key",
    AI_EMBEDDING_API_KEY="fake-embed-key",
    AI_EMBEDDING_MODEL="test-embed-model",
)
class IngestionAndHybridSearchTests(TestCase):
    def setUp(self):
        invalidate_vector_cache()
        self.client = APIClient()
        self.headers = {"HTTP_X_SERVICE_KEY": "test-secret-key"}

    def tearDown(self):
        invalidate_vector_cache()

    @patch("knowledge.services.ingestion_service.EmbeddingClient.embed_texts")
    def test_incremental_ingestion_skips_unchanged_and_reembeds_on_change(self, mock_embed):
        mock_embed.return_value = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]

        docs = [
            {
                "source": "quran",
                "external_id": "2:255",
                "title": "سوره البقرة - آیه 255",
                "content": "اللَّهُ لَا إِلَٰهَ إِلَّا هُوَ الْحَيُّ الْقَيُّومُ",
                "secondary_content": "خداوند معبودی جز او نیست که زنده و پاینده است.",
                "metadata": {"surah_number": 2, "ayah_number": 255},
            },
            {
                "source": "quran",
                "external_id": "94:5",
                "title": "سوره الشرح - آیه 5",
                "content": "فَإِنَّ مَعَ الْعُسْرِ يُسْرًا",
                "secondary_content": "پس بی‌گمان با دشواری آسانی است.",
                "metadata": {"surah_number": 94, "ayah_number": 5},
            },
        ]

        res1 = KnowledgeIngestionService.upsert_documents(docs, generate_embeddings=True)
        self.assertEqual(res1["created"], 2)
        self.assertEqual(res1["embedded"], 2)
        self.assertEqual(mock_embed.call_count, 1)

        # Second run with identical payload must skip embedding
        res2 = KnowledgeIngestionService.upsert_documents(docs, generate_embeddings=True)
        self.assertEqual(res2["unchanged"], 2)
        self.assertEqual(res2["embedded"], 0)
        self.assertEqual(mock_embed.call_count, 1)

        # Updating secondary content triggers re-embed only for changed doc
        mock_embed.return_value = [[0.0, 0.9, 0.1]]
        docs[1]["secondary_content"] = "پس به یقین همراه سختی، آسانی هست."
        res3 = KnowledgeIngestionService.upsert_documents(docs, generate_embeddings=True)
        self.assertEqual(res3["updated"], 1)
        self.assertEqual(res3["unchanged"], 1)
        self.assertEqual(res3["embedded"], 1)

    @patch("knowledge.services.embedding_client.EmbeddingClient.embed_query")
    @patch("knowledge.services.ingestion_service.EmbeddingClient.embed_texts")
    def test_hybrid_search_direct_lexical_and_semantic(self, mock_embed_texts, mock_embed_query):
        mock_embed_texts.return_value = [
            [1.0, 0.0, 0.0],  # 2:255
            [0.0, 1.0, 0.0],  # 94:5 (ease after hardship)
            [0.0, 0.0, 1.0],  # 13:28 (peace of hearts)
        ]

        payload = {
            "documents": [
                {
                    "source": "quran",
                    "external_id": "2:255",
                    "title": "سوره البقرة - آیه 255",
                    "content": "اللَّهُ لَا إِلَٰهَ إِلَّا هُوَ الْحَيُّ الْقَيُّومُ",
                    "secondary_content": "خدایی جز او نیست زنده و برپادارنده است",
                    "metadata": {"surah_number": 2, "ayah_number": 255},
                },
                {
                    "source": "quran",
                    "external_id": "94:5",
                    "title": "سوره الشرح - آیه 5",
                    "content": "فَإِنَّ مَعَ الْعُسْرِ يُسْرًا",
                    "secondary_content": "پس با دشواری آسانی است",
                    "metadata": {"surah_number": 94, "ayah_number": 5},
                },
                {
                    "source": "quran",
                    "external_id": "13:28",
                    "title": "سوره الرعد - آیه 28",
                    "content": "أَلَا بِذِكْرِ اللَّهِ تَطْمَئِنُّ الْقُلُوبُ",
                    "secondary_content": "آگاه باشید با یاد خدا دل‌ها آرام می‌گیرد",
                    "metadata": {"surah_number": 13, "ayah_number": 28},
                },
            ]
        }
        ingest_resp = self.client.post("/v1/knowledge/ingest/", payload, format="json", **self.headers)
        self.assertEqual(ingest_resp.status_code, 200)
        self.assertEqual(ingest_resp.json()["created"], 3)

        # 1. Direct reference lookup ("آیت الکرسی") returns exact direct match without semantic noise
        mock_embed_query.return_value = [0.02, 0.05, 0.98]
        ref_resp = self.client.post(
            "/v1/knowledge/search/",
            {"query": "آیت الکرسی", "sources": ["quran"], "limit": 3},
            format="json",
            **self.headers,
        )
        self.assertEqual(ref_resp.status_code, 200)
        self.assertEqual(ref_resp.json()["search_mode"], "direct_reference")
        self.assertEqual([r["external_id"] for r in ref_resp.json()["results"]], ["2:255"])
        self.assertEqual(ref_resp.json()["results"][0]["match_type"], "direct_reference")

        # 2. Semantic match even without exact lexical words
        mock_embed_query.return_value = [0.02, 0.05, 0.98]
        sem_resp = self.client.post(
            "/v1/knowledge/search/",
            {"query": "سکون قلبی", "sources": ["quran"], "limit": 2},
            format="json",
            **self.headers,
        )
        self.assertEqual(sem_resp.status_code, 200)
        self.assertEqual(sem_resp.json()["search_mode"], "hybrid")
        self.assertEqual(sem_resp.json()["results"][0]["external_id"], "13:28")

        # 3. Lexical fallback without embeddings (Arabic without diacritics)
        lex_resp = self.client.post(
            "/v1/knowledge/search/",
            {"query": "مع العسر یسرا", "sources": ["quran"], "use_embeddings": False},
            format="json",
            **self.headers,
        )
        self.assertEqual(lex_resp.status_code, 200)
        self.assertEqual(lex_resp.json()["search_mode"], "lexical_only")
        self.assertEqual(lex_resp.json()["results"][0]["external_id"], "94:5")

    @patch("knowledge.services.embedding_client.EmbeddingClient.embed_query")
    @patch("knowledge.services.ingestion_service.EmbeddingClient.embed_texts")
    def test_lexical_word_boundary_ignores_substring_noise_and_respects_semantic_rank(
        self, mock_embed_texts, mock_embed_query
    ):
        mock_embed_texts.return_value = [
            [1.0, 0.0, 0.0],  # 2:60 contains "بیاشامید" (substring "امید")
            [0.0, 1.0, 0.0],  # 94:5 semantically relevant to hope in hardship
        ]
        KnowledgeIngestionService.upsert_documents(
            [
                {
                    "source": "quran",
                    "external_id": "2:60",
                    "title": "سوره البقرة - آیه 60",
                    "content": "كُلُوا وَاشْرَبُوا مِن رِّزْقِ اللَّهِ",
                    "secondary_content": "از روزی خدا بخورید و بیاشامید و چشمه‌ها جاری شد",
                    "metadata": {"surah_number": 2, "ayah_number": 60},
                },
                {
                    "source": "quran",
                    "external_id": "94:5",
                    "title": "سوره الشرح - آیه 5",
                    "content": "فَإِنَّ مَعَ الْعُسْرِ يُسْرًا",
                    "secondary_content": "پس بی‌گمان همراه سختی، آسانی هست",
                    "metadata": {"surah_number": 94, "ayah_number": 5},
                },
            ],
            generate_embeddings=True,
        )

        # Substring-only lexical search must not match "بیاشامید" for "امید" or "چشمه ها" for "ها"
        lex_only = self.client.post(
            "/v1/knowledge/search/",
            {"query": "امید در سختی‌ها", "sources": ["quran"], "use_embeddings": False},
            format="json",
            **self.headers,
        )
        self.assertEqual(lex_only.status_code, 200)
        ids = [r["external_id"] for r in lex_only.json()["results"]]
        self.assertEqual(ids, ["94:5"])

        # Hybrid search ranks semantic hit first over unrelated partial lexical hits
        mock_embed_query.return_value = [0.0, 0.65, 0.0]
        hybrid = self.client.post(
            "/v1/knowledge/search/",
            {"query": "امید در سختی‌ها", "sources": ["quran"]},
            format="json",
            **self.headers,
        )
        self.assertEqual(hybrid.status_code, 200)
        self.assertEqual(hybrid.json()["results"][0]["external_id"], "94:5")

    def test_sync_quran_index_sample_command_is_idempotent(self):
        call_command("sync_quran_index", "--sample", "--skip-embeddings")
        count_first = KnowledgeDocument.objects.filter(source="quran").count()
        self.assertGreater(count_first, 0)

        state = KnowledgeSyncState.objects.get(source="quran")
        self.assertEqual(state.total_documents, count_first)

        # Running again does not duplicate rows
        call_command("sync_quran_index", "--sample", "--skip-embeddings")
        count_second = KnowledgeDocument.objects.filter(source="quran").count()
        self.assertEqual(count_first, count_second)

    def test_sync_quran_index_full_dataset_and_search(self):
        call_command("sync_quran_index", "--skip-embeddings")
        total = KnowledgeDocument.objects.filter(source="quran").count()
        self.assertEqual(total, 6236)

        resp = self.client.post(
            "/v1/knowledge/search/",
            {"query": "آیت الکرسی", "sources": ["quran"], "use_embeddings": False},
            format="json",
            **self.headers,
        )
        self.assertEqual(resp.status_code, 200)
        top = resp.json()["results"][0]
        self.assertEqual(top["external_id"], "2:255")
        self.assertIn("اللَّهُ لَا إِلَٰهَ إِلَّا هُوَ", top["content"])
        self.assertTrue(len(top["secondary_content"]) > 10)

        for q in ("ایه شیشم فاتحه", "۶ فاتحه", "آیه ششم سوره حمد"):
            f6 = self.client.post(
                "/v1/knowledge/search/",
                {"query": q, "sources": ["quran"], "limit": 4},
                format="json",
                **self.headers,
            )
            self.assertEqual(f6.status_code, 200)
            self.assertEqual(f6.json()["search_mode"], "direct_reference")
            self.assertEqual([r["external_id"] for r in f6.json()["results"]], ["1:6"])

        fatiha = self.client.post(
            "/v1/knowledge/search/",
            {"query": "فاتحه", "sources": ["quran"], "limit": 4},
            format="json",
            **self.headers,
        )
        self.assertEqual(fatiha.status_code, 200)
        self.assertEqual(fatiha.json()["search_mode"], "direct_reference")
        self.assertEqual([r["external_id"] for r in fatiha.json()["results"]], ["1:1", "1:2", "1:3", "1:4"])

    @override_settings(AI_EMBEDDING_API_KEY="fake-embed-key", AI_EMBEDDING_MODEL="test-embed-model")
    @patch("knowledge.services.embedding_client.time.sleep")
    @patch("knowledge.services.embedding_client.requests.post")
    def test_embedding_client_retries_on_429_with_retry_after(self, mock_post, mock_sleep):
        rate_resp = type("Resp", (), {
            "status_code": 429,
            "headers": {"Retry-After": "3"},
            "raise_for_status": lambda self: None,
        })()
        ok_resp = type("Resp", (), {
            "status_code": 200,
            "headers": {},
            "raise_for_status": lambda self: None,
            "json": lambda self: {"data": [{"index": 0, "embedding": [0.1, 0.2, 0.3]}]},
        })()
        mock_post.side_effect = [rate_resp, ok_resp]

        vecs = EmbeddingClient.embed_texts(["متن تست"], max_retries=2)
        self.assertEqual(vecs, [[0.1, 0.2, 0.3]])
        self.assertEqual(mock_post.call_count, 2)
        mock_sleep.assert_called_once_with(3.0)
