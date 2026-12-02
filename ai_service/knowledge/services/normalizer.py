"""
Deterministic Arabic & Persian text normalization utilities for ai_service.
Keeps lexical matching consistent across Quranic diacritics, Arabic/Persian variants, and numerals.
"""
import hashlib
import re
import unicodedata

DIACRITICS_REGEX = re.compile(
    r"[\u0610-\u061A"
    r"\u064B-\u065F"
    r"\u0670"
    r"\u0674"
    r"\u06D6-\u06DC"
    r"\u06DF-\u06E8"
    r"\u06EA-\u06ED"
    r"\u08D4-\u08E1"
    r"\u08E3-\u08FF"
    r"]"
)

CHAR_TRANSLATION_TABLE = str.maketrans({
    # Zero-width & formatting chars
    "\u200c": " ",
    "\u200d": "",
    "\u200e": "",
    "\u200f": "",
    "\ufeff": "",
    "\u00a0": " ",
    "\u0640": "",  # Tatweel
    # Alef variants
    "أ": "ا",
    "إ": "ا",
    "آ": "ا",
    "ٱ": "ا",
    "ٲ": "ا",
    "ٳ": "ا",
    "ٵ": "ا",
    # Yeh variants
    "ي": "ی",
    "ى": "ی",
    "ئ": "ی",
    "ے": "ی",
    "ۑ": "ی",
    "ې": "ی",
    # Kaf variants
    "ك": "ک",
    "ګ": "ک",
    "ڬ": "ک",
    "ڭ": "ک",
    # Waw variants
    "ؤ": "و",
    # Teh Marbuta / Heh variants
    "ة": "ه",
    "ۀ": "ه",
    "ۃ": "ه",
    "ھ": "ه",
    "ە": "ه",
    # Persian & Arabic numerals -> ASCII
    "۰": "0", "۱": "1", "۲": "2", "۳": "3", "۴": "4",
    "۵": "5", "۶": "6", "۷": "7", "۸": "8", "۹": "9",
    "٠": "0", "١": "1", "٢": "2", "٣": "3", "٤": "4",
    "٥": "5", "٦": "6", "٧": "7", "٨": "8", "٩": "9",
})

PUNCTUATION_REGEX = re.compile(r"[^\w\s:]", re.UNICODE)
WHITESPACE_REGEX = re.compile(r"\s+")


def normalize_digits(text: str) -> str:
    if not text:
        return ""
    return text.translate(CHAR_TRANSLATION_TABLE)


def normalize_text(text: str, strip_punctuation: bool = True) -> str:
    """Normalizes Arabic/Persian text by stripping diacritics, unifying letters, and collapsing spaces."""
    if not text:
        return ""
    cleaned = unicodedata.normalize("NFKC", text)
    cleaned = DIACRITICS_REGEX.sub("", cleaned)
    cleaned = cleaned.translate(CHAR_TRANSLATION_TABLE)
    if strip_punctuation:
        cleaned = PUNCTUATION_REGEX.sub(" ", cleaned)
    cleaned = WHITESPACE_REGEX.sub(" ", cleaned).strip().lower()
    return cleaned


def compute_content_hash(*parts: str) -> str:
    payload = "\n---\n".join(p or "" for p in parts)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
