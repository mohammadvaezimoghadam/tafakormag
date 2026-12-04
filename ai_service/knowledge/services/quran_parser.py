"""
Deterministic parser for direct Quranic references in Persian, Arabic, and numeric formats.
Examples:
- '2:255', '۲:۲۵۵'
- 'سوره بقره آیه ۲۵۵', 'بقره 255', 'الشرح ۵'
- 'آیه شیشم فاتحه', 'ایه ششم سوره حمد', '۶ فاتحه', 'آیه ۶ فاتحه'
- 'آیه آخر بقره', 'آیت الکرسی'
"""
import json
import re
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple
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
    "عمران": 3,
    "ال عمران": 3,
    "نسا": 4,
    "مایده": 5,
    "انعام": 6,
    "اعراف": 7,
    "انفال": 8,
    "توبه": 9,
    "بنی اسراییل": 17,
    "اسرا": 17,
    "طاها": 20,
    "طه": 20,
    "انبیا": 21,
    "مومنون": 23,
    "سبا": 34,
    "یاسین": 36,
    "یس": 36,
    "مومن": 40,
    "شورا": 42,
    "مبارکه": 48,
    "رحمان": 55,
    "رحمن": 55,
    "الرحمان": 55,
    "عم": 78,
    "نبا": 78,
    "انشراح": 94,
    "الم نشرح": 94,
    "شرح": 94,
    "تبت": 111,
    "توحید": 112,
    "اخلاص": 112,
    "قل هو الله": 112,
}

# Standard + colloquial Persian cardinals & ordinals (0..300 covers every ayah count <= 286)
_PERSIAN_UNITS: Dict[str, int] = {
    "یک": 1, "یکم": 1, "اول": 1, "نخست": 1, "نخستین": 1, "اولین": 1,
    "دو": 2, "دوم": 2, "دویوم": 2,
    "سه": 3, "سوم": 3,
    "چهار": 4, "چهارم": 4, "چار": 4, "چارم": 4,
    "پنج": 5, "پنجم": 5,
    "شش": 6, "ششم": 6, "شیش": 6, "شیشم": 6,
    "هفت": 7, "هفتم": 7,
    "هشت": 8, "هشتم": 8,
    "نه": 9, "نهم": 9,
    "ده": 10, "دهم": 10,
    "یازده": 11, "یازدهم": 11,
    "دوازده": 12, "دوازدهم": 12,
    "سیزده": 13, "سیزدهم": 13,
    "چهارده": 14, "چهاردهم": 14, "چارده": 14, "چاردهم": 14,
    "پانزده": 15, "پانزدهم": 15, "پونزده": 15, "پونزدهم": 15,
    "شانزده": 16, "شانزدهم": 16, "شونزده": 16, "شونزدهم": 16,
    "هفده": 17, "هفدهم": 17, "هیفده": 17, "هیفدهم": 17,
    "هجده": 18, "هجدهم": 18, "هژده": 18, "هژدهم": 18,
    "نوزده": 19, "نوزدهم": 19,
}

_PERSIAN_TENS: Dict[str, int] = {
    "بیست": 20, "بیستم": 20,
    "سی": 30, "سیم": 30, "سیام": 30,
    "چهل": 40, "چهلم": 40,
    "پنجاه": 50, "پنجاهم": 50,
    "شصت": 60, "شصتم": 60,
    "هفتاد": 70, "هفتادم": 70,
    "هشتاد": 80, "هشتادم": 80,
    "نود": 90, "نودم": 90,
}

_PERSIAN_HUNDREDS: Dict[str, int] = {
    "صد": 100, "صدم": 100, "یکصد": 100, "یکصدم": 100,
    "دویست": 200, "دویستم": 200,
    "سیصد": 300, "سیصدم": 300,
}

_ALL_PERSIAN_NUM_WORDS: Dict[str, int] = {
    **_PERSIAN_UNITS,
    **_PERSIAN_TENS,
    **_PERSIAN_HUNDREDS,
}

_AYAH_MARKERS = {"ایه", "آیه", "شماره", "ش"}
_CONNECTOR_FILLERS = {"سوره", "از", "در", "توی", "تو", "مبارکه"}
_LAST_AYAH_WORDS = {"اخر", "آخری", "اخری", "پایانی"}

NUMERIC_REF_RE = re.compile(r"^\s*(\d{1,3})\s*[:/\-]\s*(\d{1,3})\s*$")
INLINE_REF_RE = re.compile(r"\b(\d{1,3})\s*[:/]\s*(\d{1,3})\b")
SURAH_NUM_AYAH_NUM_RE = re.compile(r"\bسوره\s+(\d{1,3})\s+(?:ایه|آیه|شماره)\s+(\d{1,3})\b")

_SURAH_META_CACHE: Optional[Tuple[Dict[str, int], Dict[int, int]]] = None


def _load_surah_meta() -> Tuple[Dict[str, int], Dict[int, int]]:
    global _SURAH_META_CACHE
    if _SURAH_META_CACHE is not None:
        return _SURAH_META_CACHE

    mapping: Dict[str, int] = dict(SURAH_NUMBER_ALIASES)
    ayah_counts: Dict[int, int] = {}
    surahs_path = Path(settings.QURAN_DATA_DIR) / "surahs.json"

    if surahs_path.exists():
        with open(surahs_path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        items = raw if isinstance(raw, list) else raw.get("surahs", [])
        for item in items:
            num = int(item["number"])
            if item.get("ayah_count"):
                ayah_counts[num] = int(item["ayah_count"])
            for raw_name in (item.get("name", ""), item.get("english_name", "")):
                norm = normalize_text(raw_name)
                if not norm:
                    continue
                variants = [norm]
                if norm.startswith("ال") and len(norm) > 2:
                    variants.append(norm[2:])
                for v in list(variants):
                    if v.endswith("ء") and len(v) > 2:
                        variants.append(v[:-1])
                for v in variants:
                    mapping[v] = num

    _SURAH_META_CACHE = (mapping, ayah_counts)
    return _SURAH_META_CACHE


def _convert_persian_number_tokens(tokens: Sequence[str]) -> List[str]:
    """Converts sequences of Persian cardinal/ordinal words into decimal integer strings."""
    out: List[str] = []
    i = 0
    n = len(tokens)

    while i < n:
        tok = tokens[i]
        if tok not in _ALL_PERSIAN_NUM_WORDS:
            out.append(tok)
            i += 1
            continue

        total = 0
        consumed_any = False
        j = i
        while j < n:
            cur = tokens[j]
            if cur in _ALL_PERSIAN_NUM_WORDS:
                total += _ALL_PERSIAN_NUM_WORDS[cur]
                consumed_any = True
                j += 1
                # Handle "سی ام" (after ZWNJ -> space normalization)
                if j < n and tokens[j] == "ام" and cur in ("سی", "چهل", "پنجاه", "شصت", "هفتاد", "هشتاد", "نود"):
                    j += 1
                continue
            # Allow "و" ONLY between number words (e.g. "بیست و پنجم")
            if cur == "و" and consumed_any and j + 1 < n and tokens[j + 1] in _ALL_PERSIAN_NUM_WORDS:
                j += 1
                continue
            break

        out.append(str(total) if consumed_any and total > 0 else tok)
        i = j if consumed_any else i + 1

    return out


def _lookup_surah_from_slice(
    phrase_tokens: Sequence[str],
    surah_map: Dict[str, int],
    from_end: bool,
) -> Optional[int]:
    """Matches 1..3-word surah name candidates from the left or right boundary of a token slice."""
    cleaned = [t for t in phrase_tokens if t and t not in _CONNECTOR_FILLERS and t not in _AYAH_MARKERS]
    if not cleaned:
        return None

    candidates: List[str] = []
    max_len = min(3, len(cleaned))
    for k in range(max_len, 0, -1):
        sub = cleaned[-k:] if from_end else cleaned[:k]
        candidates.append(" ".join(sub))

    for cand in candidates:
        cand_no_al = cand[2:] if cand.startswith("ال") and len(cand) > 2 else cand
        surah_num = surah_map.get(cand) or surah_map.get(cand_no_al)
        if surah_num:
            return surah_num
    return None


def _is_valid_ref(surah_num: int, ayah_num: int, ayah_counts: Dict[int, int]) -> bool:
    if not (1 <= surah_num <= 114 and ayah_num >= 1):
        return False
    max_ayah = ayah_counts.get(surah_num)
    if max_ayah and ayah_num > max_ayah:
        return False
    return True


def parse_surah_only_reference(query: str) -> Optional[int]:
    """
    Returns surah_number if the query is solely a Surah name (e.g. 'فاتحه', 'سوره بقره'),
    without an explicit ayah number, so callers can show the opening ayahs of that surah.
    """
    if not query or not query.strip():
        return None

    surah_map, _ = _load_surah_meta()
    norm = normalize_text(query)
    if not norm or any(ch.isdigit() for ch in norm):
        return None

    tokens = [t for t in norm.split() if t not in {"سوره", "مبارکه"}]
    if not tokens or len(tokens) > 3:
        return None

    cand = " ".join(tokens)
    cand_no_al = cand[2:] if cand.startswith("ال") and len(cand) > 2 else cand
    return surah_map.get(cand) or surah_map.get(cand_no_al)


def parse_quran_references(query: str) -> List[Tuple[int, int]]:
    """
    Extracts canonical (surah_number, ayah_number) tuples from a user query if present.
    """
    if not query or not query.strip():
        return []

    surah_map, ayah_counts = _load_surah_meta()
    digit_norm = normalize_digits(query).strip()
    refs: List[Tuple[int, int]] = []

    def _add_ref(s: int, a: int) -> None:
        if _is_valid_ref(s, a, ayah_counts) and (s, a) not in refs:
            refs.append((s, a))

    # 1. Exact numeric "2:255"
    exact_match = NUMERIC_REF_RE.match(digit_norm)
    if exact_match:
        s, a = int(exact_match.group(1)), int(exact_match.group(2))
        if _is_valid_ref(s, a, ayah_counts):
            return [(s, a)]
        return []

    # 2. Inline numeric "2:255" inside a sentence
    for m in INLINE_REF_RE.finditer(digit_norm):
        _add_ref(int(m.group(1)), int(m.group(2)))

    # 3. Famous ayah aliases ("آیت الکرسی", ...)
    norm_full = normalize_text(query)
    for alias, (s, a) in FAMOUS_AYAH_ALIASES.items():
        if alias in norm_full:
            _add_ref(s, a)

    # 4. Numeric surah + ayah ("سوره 1 آیه 6")
    for m in SURAH_NUM_AYAH_NUM_RE.finditer(norm_full):
        _add_ref(int(m.group(1)), int(m.group(2)))

    # 5. Symmetric token-based lookup supporting Persian cardinals/ordinals and both word orders:
    #    - "<surah> [آیه] <num|آخر>"  (e.g. "بقره ۲۵۵", "فاتحه شیشم", "بقره آیه آخر")
    #    - "[آیه] <num|آخر> [از/سوره] <surah>" (e.g. "ایه شیشم فاتحه", "۶ فاتحه", "آیه آخر بقره")
    tokens = _convert_persian_number_tokens(norm_full.split())
    for idx, tok in enumerate(tokens):
        is_num = tok.isdigit()
        is_last = tok in _LAST_AYAH_WORDS
        if not is_num and not is_last:
            continue

        left_slice = tokens[max(0, idx - 5):idx]
        right_slice = tokens[idx + 1:min(len(tokens), idx + 6)]

        # Decide precedence: if an ayah marker immediately precedes this token (e.g. "... بقره آیه 6"),
        # check left side if there is a surah name before the marker; otherwise check right side ("آیه 6 فاتحه").
        has_marker_left = bool(left_slice and left_slice[-1] in _AYAH_MARKERS)

        left_surah = _lookup_surah_from_slice(left_slice, surah_map, from_end=True)
        right_surah = _lookup_surah_from_slice(right_slice, surah_map, from_end=False)

        ordered_surahs: List[int] = []
        if has_marker_left and left_surah:
            ordered_surahs.append(left_surah)
        if right_surah and right_surah not in ordered_surahs:
            ordered_surahs.append(right_surah)
        if left_surah and left_surah not in ordered_surahs:
            ordered_surahs.append(left_surah)

        if not ordered_surahs:
            continue

        chosen_surah = ordered_surahs[0]
        if is_last:
            ayah_num = ayah_counts.get(chosen_surah)
            if ayah_num:
                _add_ref(chosen_surah, ayah_num)
        else:
            ayah_num = int(tok)
            _add_ref(chosen_surah, ayah_num)

    return refs
