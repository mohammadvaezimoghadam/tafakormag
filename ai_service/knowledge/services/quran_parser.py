"""
Deterministic parser for direct Quranic references in Persian, Arabic, and numeric formats.
Examples: '2:255', '۲:۲۵۵', 'سوره بقره آیه ۲۵۵', 'الشرح ۵', 'آیت الکرسی'.
"""
import json
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from django.conf import settings
from .normalizer import normalize_digits, normalize_text

# Common Persian aliases & famous ayah shortcuts
FAMOUS_AYAH_ALIASES: Dict[str, Tuple[int, int]] = {
    "ایت الکرسی": (2, 255),
    "ایه الکرسی": (2, 255),
    "ایه نور": (24, 35),
    "ایت نور": (24, 35),
    "امن یجیب": (27, 62),
    "و ان یکاد": (68, 51),
    "وان یکاد": (68, 51),
}

SURAH_NUMBER_ALIASES: Dict[str, int] = {
    "حمد": 1,
    "فاتحه": 1,
    "توحید": 112,
    "اخلاص": 112,
    "قل هو الله": 112,
    "یاسین": 36,
    "یس": 36,
    "انشراح": 94,
    "الم نشرح": 94,
    "شرح": 94,
    "بنی اسراییل": 17,
    "مبارکه": 48,
}

NUMERIC_REF_RE = re.compile(r"^\s*(\d{1,3})\s*[:/\-]\s*(\d{1,3})\s*$")
INLINE_REF_RE = re.compile(r"\b(\d{1,3})\s*[:/]\s*(\d{1,3})\b")
SURAH_AYAH_WORDS_RE = re.compile(
    r"(?:سوره\s+)?([^\d:]+?)\s+(?:ایه|آیه|شماره)?\s*(\d{1,3})\b"
)

_SURAH_NAME_MAP_CACHE: Optional[Dict[str, int]] = None


def _load_surah_name_map() -> Dict[str, int]:
    global _SURAH_NAME_MAP_CACHE
    if _SURAH_NAME_MAP_CACHE is not None:
        return _SURAH_NAME_MAP_CACHE

    mapping: Dict[str, int] = dict(SURAH_NUMBER_ALIASES)
    surahs_path = Path(settings.QURAN_DATA_DIR) / "surahs.json"

    if surahs_path.exists():
        with open(surahs_path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        items = raw if isinstance(raw, list) else raw.get("surahs", [])
        for item in items:
            num = int(item["number"])
            for raw_name in (item.get("name", ""), item.get("english_name", "")):
                norm = normalize_text(raw_name)
                if not norm:
                    continue
                mapping[norm] = num
                if norm.startswith("ال") and len(norm) > 2:
                    mapping[norm[2:]] = num

    _SURAH_NAME_MAP_CACHE = mapping
    return mapping


def parse_quran_references(query: str) -> List[Tuple[int, int]]:
    """
    Extracts canonical (surah_number, ayah_number) tuples from a user query if present.
    """
    if not query or not query.strip():
        return []

    digit_norm = normalize_digits(query).strip()
    refs: List[Tuple[int, int]] = []

    # 1. Exact numeric "2:255"
    exact_match = NUMERIC_REF_RE.match(digit_norm)
    if exact_match:
        s, a = int(exact_match.group(1)), int(exact_match.group(2))
        if 1 <= s <= 114 and a >= 1:
            return [(s, a)]

    # 2. Inline numeric "2:255" inside a sentence
    for m in INLINE_REF_RE.finditer(digit_norm):
        s, a = int(m.group(1)), int(m.group(2))
        if 1 <= s <= 114 and a >= 1 and (s, a) not in refs:
            refs.append((s, a))

    # 3. Famous ayah aliases ("آیت الکرسی", ...)
    norm_full = normalize_text(query)
    for alias, ref in FAMOUS_AYAH_ALIASES.items():
        if alias in norm_full and ref not in refs:
            refs.append(ref)

    # 4. "<surah name> [آیه] <number>"
    surah_map = _load_surah_name_map()
    for m in SURAH_AYAH_WORDS_RE.finditer(norm_full):
        raw_surah = m.group(1).strip()
        ayah_num = int(m.group(2))
        # Try full candidate and trailing 1-2 words (e.g. "بگو سوره بقره" -> "بقره")
        words = raw_surah.split()
        candidates = [raw_surah]
        if len(words) >= 2:
            candidates.append(" ".join(words[-2:]))
        if words:
            candidates.append(words[-1])

        for cand in candidates:
            cand_no_al = cand[2:] if cand.startswith("ال") and len(cand) > 2 else cand
            surah_num = surah_map.get(cand) or surah_map.get(cand_no_al)
            if surah_num and ayah_num >= 1:
                pair = (surah_num, ayah_num)
                if pair not in refs:
                    refs.append(pair)
                break

    return refs
