"""
Management command to index canonical Quran text and Persian translation into ai_service.
Reads directly from QURAN_DATA_DIR (no direct database coupling to main Tafakor backend).
"""
from django.core.management.base import BaseCommand, CommandError
from knowledge.services.quran_sync_service import sync_quran_dataset


class Command(BaseCommand):
    help = "Syncs canonical Quran text & translation into KnowledgeDocument and builds embeddings."

    def add_arguments(self, parser):
        parser.add_argument("--arabic-file", type=str, help="Path to Arabic Quran JSON file")
        parser.add_argument("--translation-file", type=str, help="Path to Persian translation JSON file")
        parser.add_argument("--sample", action="store_true", help="Use sample_quran.json for lightweight testing")
        parser.add_argument("--batch-size", type=int, default=100, help="Embedding batch size (default: 100)")
        parser.add_argument("--delay", type=float, default=1.5, help="Seconds to pause between embedding batches (default: 1.5)")
        parser.add_argument("--skip-embeddings", action="store_true", help="Index text only without calling embedding API")
        parser.add_argument(
            "--skip-embeddings-if-unconfigured",
            action="store_true",
            help="Skip embeddings gracefully when AI_EMBEDDING_API_KEY is unset",
        )
        parser.add_argument("--force", action="store_true", help="Force re-embedding even if content_hash is unchanged")

    def handle(self, *args, **options):
        try:
            stats = sync_quran_dataset(
                arabic_file=options.get("arabic_file"),
                translation_file=options.get("translation_file"),
                sample=bool(options.get("sample")),
                batch_size=options.get("batch_size", 100),
                skip_embeddings=bool(options.get("skip_embeddings")),
                skip_embeddings_if_unconfigured=bool(options.get("skip_embeddings_if_unconfigured")),
                force=bool(options.get("force")),
                inter_batch_delay=float(options.get("delay", 1.5)),
            )
        except FileNotFoundError as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(
            self.style.SUCCESS(
                f"Quran sync complete: created={stats['created']}, updated={stats['updated']}, "
                f"unchanged={stats['unchanged']}, embedded={stats['embedded']}, "
                f"embedding_errors={stats['embedding_errors']}"
            )
        )
