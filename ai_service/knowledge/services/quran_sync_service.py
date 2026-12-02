"""
Shared Quran dataset loader and synchronization service used by both CLI management commands
and the /v1/knowledge/sync-quran/ API endpoint.
"""
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from django.conf import settings
from knowledge.models import KnowledgeDocument
from knowledge.services.embedding_client import EmbeddingClient
from knowledge.services.ingestion_service import KnowledgeIngestionService


def _load_surahs_map(data_dir: Path) -> Dict[int, Dict[str, Any]]:
    surahs_file = data_dir / "surahs.json"
    if not surahs_file.exists():
        return {}
    with open(surahs_file, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    items = raw if isinstance(raw, list) else raw.get("surahs", [])
    return {int(item["number"]): item for item in items}


def _extract_ayahs_from_json(file_path: Path) -> Dict[Tuple[int, int], Dict[str, Any]]:
    with open(file_path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)

    result: Dict[Tuple[int, int], Dict[str, Any]] = {}
    if not isinstance(raw, dict):
        return result

    data_node = raw.get("data")

    # Format A: Flat multi-edition list (e.g. sample_quran.json)
    if isinstance(data_node, list):
        for ayah in data_node:
            surah_num = int(ayah["surah_number"])
            ayah_num = int(ayah.get("number_in_surah") or ayah.get("numberInSurah"))
            editions = ayah.get("editions") or {}
            arabic_text = (
                editions.get("quran-simple")
                or editions.get("quran-uthmani")
                or ayah.get("text")
                or ""
            ).lstrip("\ufeff").strip()
            fa_text = (
                editions.get("fa.makarem")
                or editions.get("fa.ansarian")
                or ""
            ).strip()
            result[(surah_num, ayah_num)] = {
                "surah_number": surah_num,
                "ayah_number": ayah_num,
                "global_number": int(ayah.get("global_number") or ayah.get("number") or 0),
                "surah_name": "",
                "surah_english_name": "",
                "juz": ayah.get("juz"),
                "page": ayah.get("page"),
                "text": arabic_text,
                "translation_text": fa_text,
            }
        return result

    # Format B: Nested surahs list (e.g. full/quran-simple.json, full/fa.makarem.json)
    surahs = data_node.get("surahs") if isinstance(data_node, dict) else raw.get("surahs", [])
    if not surahs:
        return result

    for surah in surahs:
        surah_num = int(surah["number"])
        surah_name = surah.get("name", "")
        english_name = surah.get("englishName") or surah.get("english_name", "")
        for ayah in surah.get("ayahs", []):
            ayah_num = int(ayah.get("numberInSurah") or ayah.get("number_in_surah"))
            result[(surah_num, ayah_num)] = {
                "surah_number": surah_num,
                "ayah_number": ayah_num,
                "global_number": int(ayah.get("number", 0)),
                "surah_name": surah_name,
                "surah_english_name": english_name,
                "juz": ayah.get("juz"),
                "page": ayah.get("page"),
                "text": (ayah.get("text") or "").lstrip("\ufeff").strip(),
                "translation_text": "",
            }
    return result


def sync_quran_dataset(
    arabic_file: Optional[str] = None,
    translation_file: Optional[str] = None,
    sample: bool = False,
    batch_size: int = 100,
    skip_embeddings: bool = False,
    skip_embeddings_if_unconfigured: bool = False,
    force: bool = False,
    embedding_provider: Optional[Dict[str, Any]] = None,
    inter_batch_delay: float = 0.0,
) -> Dict[str, Any]:
    data_dir = Path(settings.QURAN_DATA_DIR)
    if not data_dir.exists():
        raise FileNotFoundError(f"QURAN_DATA_DIR does not exist: {data_dir}")

    if sample:
        arabic_path = data_dir / "sample_quran.json"
        trans_path = None
    else:
        arabic_path = Path(arabic_file) if arabic_file else (data_dir / "full" / "quran-simple.json")
        if not arabic_path.exists():
            arabic_path = data_dir / "sample_quran.json"

        trans_path = (
            Path(translation_file)
            if translation_file
            else (data_dir / "full" / "fa.makarem.json")
        )
        if trans_path and not trans_path.exists():
            trans_path = None

    if not arabic_path.exists():
        raise FileNotFoundError(f"Arabic Quran dataset not found at: {arabic_path}")

    surahs_meta = _load_surahs_map(data_dir)
    arabic_ayahs = _extract_ayahs_from_json(arabic_path)
    trans_ayahs = _extract_ayahs_from_json(trans_path) if trans_path else {}

    documents: List[Dict[str, Any]] = []
    for (surah_num, ayah_num), item in arabic_ayahs.items():
        trans_item = trans_ayahs.get((surah_num, ayah_num), {})
        s_meta = surahs_meta.get(surah_num, {})
        surah_name = s_meta.get("name") or item["surah_name"]
        english_name = s_meta.get("english_name") or item["surah_english_name"]
        translation_text = trans_item.get("text") or item.get("translation_text", "")

        documents.append({
            "source": KnowledgeDocument.SOURCE_QURAN,
            "external_id": f"{surah_num}:{ayah_num}",
            "title": f"سوره {surah_name} - آیه {ayah_num}",
            "content": item["text"],
            "secondary_content": translation_text,
            "metadata": {
                "surah_number": surah_num,
                "ayah_number": ayah_num,
                "global_number": item["global_number"],
                "surah_name": surah_name,
                "surah_english_name": english_name,
                "juz": item["juz"],
                "page": item["page"],
                "arabic_edition": arabic_path.stem,
                "translation_edition": trans_path.stem if trans_path else ("sample" if translation_text else ""),
            },
        })

    if skip_embeddings_if_unconfigured and not EmbeddingClient.is_configured(embedding_provider):
        skip_embeddings = True

    return KnowledgeIngestionService.upsert_documents(
        documents=documents,
        generate_embeddings=not skip_embeddings,
        batch_size=batch_size,
        force_reembed=force,
        embedding_provider=embedding_provider,
        inter_batch_delay=inter_batch_delay,
    )
