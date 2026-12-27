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
# undotted I. The search uses this spelling; a result may use the registered one too.
_NEWS_NAMES = {
    "AGESA HAYAT VE EMEKLİLİK": "AgeSA",
    "ALLIANZ YAŞAM VE EMEKLİLİK": "Allianz Yaşam ve Emeklilik",
    "ALLİANZ HAYAT VE EMEKLİLİK": "Allianz Hayat ve Emeklilik",
    "AXA HAYAT VE EMEKLİLİK": "AXA Hayat ve Emeklilik",
    "BNP PARİBAS CARDİF EMEKLİLİK": "BNP Paribas Cardif Emeklilik",
    "BTCTURK PORTFÖY": "BtcTurk Portföy",
    "BV PORTFÖY": "BV Portföy",
    "GARANTİ EMEKLİLİK": "Garanti BBVA Emeklilik",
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

# Further names that identify a company in a result, but are not searched for:
# "Garanti BBVA Portföy" returns only news about the bank.
_OTHER_NAMES = {
    "BNP PARİBAS CARDİF EMEKLİLİK": "BNP Paribas Cardif",
    "GARANTİ PORTFÖY": "Garanti BBVA Portföy",
    "VİENNALİFE EMEKLİLİK": "Viennalife",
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

# Both "şikayet" and "şikâyet" are in use. Lowercasing "İ" without Turkish rules
# leaves a combining dot (U+0307) after the i.
_SPELLING_VARIANTS = str.maketrans("âîû", "aiu", "\u0307")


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
def _company_pattern(company_prefix: str) -> re.Pattern[str]:
    names = {company_prefix, news_name(company_prefix), _OTHER_NAMES.get(company_prefix)}
    alternatives = "|".join(_phrase(_fold_name(name)) for name in names if name)
    # "X Katılım Emeklilik Yatırım Fonu" is a type of fund, whoever X is.
    return re.compile(rf"(?<![^\W_])(?:{alternatives})(?![^\W_])(?!\s+Yatirim\s+Fon)")


def names_company(text: str, company_prefix: str) -> bool:
    """Whether the text names the company, in the register's or the news spelling.

    Several names are also ordinary phrases: "iş portföyü" is an order book and
    "aktif portföy yönetimi" is active management. So every word of the name must
    be capitalised and complete; a suffix on a name follows an apostrophe.
    """
    return bool(_company_pattern(company_prefix).search(_fold_name(text)))


def _phrase(text: str) -> str:
    return r"\s+".join(map(re.escape, text.split()))


@lru_cache
def _keyword_pattern(keywords: tuple[str, ...]) -> re.Pattern[str]:
    stems = [
        _phrase(stem)
        for keyword in map(_fold, keywords)
        for stem in (keyword, *_CHANGED_STEMS.get(keyword, ()))
    ]
    return re.compile(rf"(?<![^\W_])(?!{'|'.join(_OTHER_WORDS)})(?:{'|'.join(stems)})")


def _fold(text: str) -> str:
    return turkish_lower(unicodedata.normalize("NFC", text)).translate(_SPELLING_VARIANTS)


def _fold_name(text: str) -> str:
    """Lowercase all but the first letter of each word, and treat every I alike.

    Company names mix Turkish and foreign words, so "ALLIANZ" must equal "Allianz".
    """
    def fold_word(match: re.Match[str]) -> str:
        word = match[0]
        folded = word[0].replace("İ", "I") + _fold(word[1:]).replace("ı", "i")
        return "ve" if folded == "Ve" else folded

    return re.sub(r"[^\W_]+", fold_word, unicodedata.normalize("NFC", text))


def mentions_keyword(text: str, keywords: tuple[str, ...]) -> bool:
    """Whether a word in the text starts with one of the keywords.

    Turkish adds suffixes, so anything may follow the keyword: "ceza" matches
    "cezası" and "cezalandırıldı". Only the start is a word boundary, and
    ``_OTHER_WORDS`` lists the words that start the same but mean something else,
    such as "Cezayir".
    """
    return bool(_keyword_pattern(keywords).search(_fold(text)))
