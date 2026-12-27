"""Pure functions for the news pass: which company to search for, and which words count.

The portfolio-management company is the cleanest signal for a search query: any
negative news about it is a reasonable proxy for fund-level risk.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

from fundexpert.utils.text import turkish_lower, turkish_upper

# The word that ends a company's short name, in TEFAS and BEFAS titles. The
# second spelling guards against missing diacritics.
_COMPANY_WORDS = ("PORTFÖY", "PORTFOY", "EMEKLİLİK")

# How the news writes a company, where plain Turkish title case would be wrong:
# brand names that differ from the register, acronyms, and foreign names with an
# undotted I. The search matches this phrase exactly, so a page that only uses the
# registered name of a company listed here under its brand is not found.
_NEWS_NAMES = {
    "AGESA HAYAT VE EMEKLİLİK": "AgeSA",
    "ALLIANZ YAŞAM VE EMEKLİLİK": "Allianz Yaşam ve Emeklilik",
    "ALLİANZ HAYAT VE EMEKLİLİK": "Allianz Hayat ve Emeklilik",
    "AXA HAYAT VE EMEKLİLİK": "AXA Hayat ve Emeklilik",
    "BNP PARİBAS CARDİF EMEKLİLİK": "BNP Paribas Cardif Emeklilik",
    "BTCTURK PORTFÖY": "BtcTurk Portföy",
    "BV PORTFÖY": "BV Portföy",
    "GARANTİ EMEKLİLİK": "Garanti BBVA Emeklilik",
    "GARANTİ PORTFÖY": "Garanti BBVA Portföy",
    "GLOBAL MD PORTFÖY": "Global MD Portföy",
    "HDI FİBA EMEKLİLİK": "HDI Fiba Emeklilik",
    "HSBC PORTFÖY": "HSBC Portföy",
    "ICBC TURKEY PORTFÖY": "ICBC Turkey Portföy",
    "METLİFE EMEKLİLİK": "MetLife Emeklilik",
    "MT PORTFÖY": "MT Portföy",
    "QNB PORTFÖY": "QNB Portföy",
    "QNB SAĞLIK HAYAT SİGORTA VE EMEKLİLİK": "QNB Sigorta",
    "RE-PIE PORTFÖY": "Re-Pie Portföy",
    "TEB PORTFÖY": "TEB Portföy",
    "TRIVE PORTFÖY": "Trive Portföy",
    "TÜRKİYE HAYAT VE EMEKLİLİK": "Türkiye Hayat Emeklilik",
    "ZURICH YAŞAM VE EMEKLİLİK": "Zurich Yaşam ve Emeklilik",
}

# Stems a suffix changes, so the keyword itself is no longer the start of the word.
_CHANGED_STEMS = {
    "dolandırıcılık": ("dolandırıcılığ",),
    "fesih": ("feshe", "feshi", "fesho", "fesht"),
    "suç duyurusu": ("suç duyurular",),
}

# Unrelated words and phrases that start with a keyword.
_OTHER_WORDS = (
    "cezayir", "cezayır", "cezanne", "cezar",  # Algeria, the painter, a name
    "ceza saha",  # football: the penalty area
    "davar", "davao", "davalumbaz",  # livestock, the city, a paddle box
    "şikayetvar",  # the complaints site, often named in award news
)

# Both "şikayet" and "şikâyet" are in use.
_CIRCUMFLEX = str.maketrans("âîû", "aiu")


def extract_company_prefix(name: object) -> str:
    """Return the short company name that starts a founder or fund title.

    Examples
    --------
    >>> extract_company_prefix("AK PORTFÖY YÖNETİMİ A.Ş.")
    'AK PORTFÖY'
    >>> extract_company_prefix("BEREKET EMEKLİLİK VE HAYAT A.Ş.")
    'BEREKET EMEKLİLİK'
    >>> extract_company_prefix("ata portföy çoklu varlık değişken fon")
    'ATA PORTFÖY'
    >>> extract_company_prefix("OPAQUE FUND NAME WITHOUT COMPANY")
    'OPAQUE FUND NAME'

    Strategy: take everything up to and including the first ``PORTFÖY`` or
    ``EMEKLİLİK`` token. Without one, fall back to the first three
    whitespace-separated words. Blank or not a string (None, NaN) → ``''``.
    """
    if not isinstance(name, str):
        return ""
    # Turkish-i fix: str.upper() is locale-blind, 'i' → 'I' not 'İ'.
    tokens = turkish_upper(name).split()

    for i, token in enumerate(tokens):
        # Strip trailing punctuation so e.g. "PORTFÖY," still matches.
        if token.rstrip(".,;:").endswith(_COMPANY_WORDS):
            return " ".join(tokens[: i + 1]).rstrip(".,;:")

    # Fallback: first 3 words.
    return " ".join(tokens[:3])


def news_name(company_prefix: str) -> str:
    """Spell a short company name the way the news writes it.

    >>> news_name("İŞ PORTFÖY")
    'İş Portföy'
    """
    return _NEWS_NAMES.get(company_prefix) or " ".join(
        word[0] + turkish_lower(word[1:]) for word in company_prefix.split()
    )


@lru_cache
def _keyword_pattern(keywords: tuple[str, ...]) -> re.Pattern[str]:
    stems = [
        re.escape(stem).replace(r"\ ", r"\s+")
        for keyword in map(_fold, keywords)
        for stem in (keyword, *_CHANGED_STEMS.get(keyword, ()))
    ]
    return re.compile(rf"(?<![^\W_])(?!{'|'.join(_OTHER_WORDS)})(?:{'|'.join(stems)})")


def _fold(text: str) -> str:
    return turkish_lower(unicodedata.normalize("NFC", text)).translate(_CIRCUMFLEX)


def mentions_keyword(text: str, keywords: tuple[str, ...]) -> bool:
    """Whether a word in the text starts with one of the keywords.

    Turkish adds suffixes, so anything may follow the keyword: "ceza" matches
    "cezası" and "cezalandırıldı". Only the start is a word boundary, and
    ``_OTHER_WORDS`` lists the words that start the same but mean something else,
    such as "Cezayir".
    """
    return bool(_keyword_pattern(keywords).search(_fold(text)))
