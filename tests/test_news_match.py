import pytest

from fundexpert.config import DEFAULT_NEWS_CONFIG
from fundexpert.founders import FOUNDER_NAMES
from fundexpert.news.match import extract_company_prefix, mentions_keyword, names_company, news_name


@pytest.mark.parametrize("fon_adi,expected", [
    # Standard PORTFÖY pattern at varying positions.
    ("ATA PORTFÖY ÇOKLU VARLIK DEĞİŞKEN FON", "ATA PORTFÖY"),
    ("AK PORTFÖY EUROBOND BORÇLANMA ARAÇLARI FONU", "AK PORTFÖY"),
    ("İŞ PORTFÖY BIST 30 ENDEKSİ HİSSE SENEDİ FONU", "İŞ PORTFÖY"),
    ("ZİRAAT PORTFÖY KİRA SERTİFİKALARI KATILIM FONU", "ZİRAAT PORTFÖY"),
    # Multi-word company names.
    ("KUVEYT TÜRK PORTFÖY KATILIM FONU", "KUVEYT TÜRK PORTFÖY"),
    # Pension titles: the pension company, not the portfolio company it hired.
    ("HDI FİBA EMEKLİLİK VE HAYAT A.Ş. OYAK PORTFÖY DEĞİŞKEN EMEKLİLİK YATIRIM FONU",
     "HDI FİBA EMEKLİLİK"),
    # Full founder names.
    ("AK PORTFÖY YÖNETİMİ A.Ş.", "AK PORTFÖY"),
    ("AHLATCI PORTFÖY YÖNETİMİ ANONİM ŞİRKETİ", "AHLATCI PORTFÖY"),
    ("TÜRKİYE HAYAT VE EMEKLİLİK A.Ş.", "TÜRKİYE HAYAT VE EMEKLİLİK"),
    # Lowercase Turkish input.
    ("ata portföy çoklu varlık fon", "ATA PORTFÖY"),
    # Lowercase dotted-i: tests the i→İ workaround.
    ("iş portföy bist hisse fonu", "İŞ PORTFÖY"),
    # Missing diacritic on PORTFOY (defensive).
    ("AK PORTFOY EUROBOND FONU", "AK PORTFOY"),
    # No company word at all → first 3 tokens fallback.
    ("OPAQUE FUND NAME WITHOUT COMPANY", "OPAQUE FUND NAME"),
    # Single-word edge (fallback returns whatever there is).
    ("MYSTERY", "MYSTERY"),
    # Empty / None.
    ("", ""),
    (None, ""),
    ("   ", ""),
    (float("nan"), ""),
])
def test_extract_company_prefix(fon_adi, expected):
    assert extract_company_prefix(fon_adi) == expected


def test_extract_handles_trailing_punctuation_after_portfoy():
    """Defensive: titles may add trailing punctuation; the match must still bite."""
    assert extract_company_prefix("ATA PORTFÖY, ÇOKLU VARLIK FON") == "ATA PORTFÖY"


# ---- news_name ----------------------------------------------------------

@pytest.mark.parametrize("founder,expected", [
    ("AK PORTFÖY YÖNETİMİ A.Ş.", "Ak Portföy"),
    ("İŞ PORTFÖY YÖNETİMİ A.Ş.", "İş Portföy"),
    ("FİBA PORTFÖY YÖNETİMİ A.Ş.", "Fiba Portföy"),
    ("YAPI KREDİ PORTFÖY YÖNETİMİ A.Ş.", "Yapı Kredi Portföy"),
    ("A1 CAPİTAL PORTFÖY YÖNETİMİ A.Ş.", "A1 Capital Portföy"),
    # The brand differs from the register.
    ("GARANTİ EMEKLİLİK VE HAYAT A.Ş.", "Garanti BBVA Emeklilik"),
    ("TÜRKİYE HAYAT VE EMEKLİLİK A.Ş.", "Türkiye Hayat Emeklilik"),
    ("QNB SAĞLIK HAYAT SİGORTA VE EMEKLİLİK A.Ş.", "QNB Sigorta"),
    # Acronyms and an undotted foreign I.
    ("HSBC PORTFÖY YÖNETİMİ A.Ş.", "HSBC Portföy"),
    ("TRIVE PORTFÖY YÖNETİMİ A.Ş.", "Trive Portföy"),
    ("ALLIANZ YAŞAM VE EMEKLİLİK A.Ş.", "Allianz Yaşam ve Emeklilik"),
])
def test_news_name_is_the_short_name_in_news_spelling(founder, expected):
    assert news_name(extract_company_prefix(founder)) == expected


def test_every_founder_has_its_own_news_name():
    founders = [name for names in FOUNDER_NAMES.values() for name in names]
    names = {news_name(extract_company_prefix(name)) for name in founders}
    assert len(names) == len(founders)
    assert not [name for name in names if "Yönetimi" in name or "A.Ş" in name]


# ---- names_company ------------------------------------------------------

@pytest.mark.parametrize("company,text,expected", [
    ("İŞ PORTFÖY", "İş Portföy'e ceza", True),
    ("İŞ PORTFÖY", "İŞ PORTFÖY YÖNETİMİ A.Ş.", True),
    ("İŞ PORTFÖY", "İş\nPortföy", True),
    ("İŞ PORTFÖY", "_İş Portföy_", True),
    ("İŞ PORTFÖY", "Ünlülerin güzellik uzmanı hakkında gözaltı kararı", False),
    ("İŞ PORTFÖY", "İş Yatırım ve Ak Portföy", False),
    ("V PORTFÖY", "BV Portföy", False),
    # Both the registered and the news spelling count.
    ("GARANTİ PORTFÖY", "Garanti Portföy", True),
    ("GARANTİ PORTFÖY", "Garanti BBVA Portföy", True),
    ("GARANTİ PORTFÖY", "Garanti BBVA'nın yeni finansmanı", False),
    ("TÜRKİYE HAYAT VE EMEKLİLİK", "Türkiye Hayat Emeklilik", True),
    ("TÜRKİYE HAYAT VE EMEKLİLİK", "Türkiye Hayat ve Emeklilik A.Ş.", True),
    ("TÜRKİYE HAYAT VE EMEKLİLİK", "Türkiye, hayat pahalılığı", False),
    ("BNP PARİBAS CARDİF EMEKLİLİK", "BNP Paribas Cardif'e ceza", True),
    ("RE-PIE PORTFÖY", "RE-PIE PORTFÖY", True),
    # Ordinary phrases, and another company's fund title.
    ("İŞ PORTFÖY", "Müteahhidin iş portföyü 5 milyar dolara ulaştı", False),
    ("İŞ PORTFÖY", "İŞ PORTFÖYÜ 5 MİLYAR DOLARA ULAŞTI", False),
    ("AKTİF PORTFÖY", "Aktif portföy yönetimi ile getiri", False),
    ("HEDEF PORTFÖY", "hedef portföy dağılımı", False),
    ("KATILIM EMEKLİLİK", "BNP Paribas Cardif Emeklilik Katılım Emeklilik Yatırım Fonu", False),
    ("KATILIM EMEKLİLİK", "Katılım Emeklilik'e ceza", True),
    # Foreign names with either kind of I.
    ("ALLIANZ YAŞAM VE EMEKLİLİK", "ALLİANZ YAŞAM VE EMEKLİLİK", True),
    ("ALLIANZ YAŞAM VE EMEKLİLİK", "Allianz Yaşam ve Emeklilik", True),
])
def test_names_company(company, text, expected):
    assert names_company(text, company) is expected


def test_every_founder_is_recognised_in_each_spelling_and_never_as_another():
    companies = [extract_company_prefix(name) for names in FOUNDER_NAMES.values() for name in names]
    for company in companies:
        for spelling in (company, news_name(company), f"{news_name(company)}'ün"):
            named = [other for other in companies if names_company(f"SPK, {spelling}", other)]
            assert named == [company]


# ---- mentions_keyword ---------------------------------------------------

KEYWORD_WORDS = {
    "soruşturma": (
        ["soruşturma", "soruşturması", "Soruşturmanın", "SORUŞTURMASI",
         "_soruşturma_", "sorus\u0327turma"],
        ["sorumluluk", "soruşturan"],
    ),
    "dolandırıcılık": (
        ["dolandırıcılık", "dolandırıcılığı", "dolandırıcılıktan", "DOLANDIRICILIĞI"],
        ["dolandı", "dolaylı"],
    ),
    "iflas": (
        ["iflas", "iflası", "iflasını", "İflasın", "İFLASI", "i\u0307flas"],
        ["iflah", "infilak"],
    ),
    "dava": (
        ["dava", "davası", "davalar", "davalı", "davacı", "DAVASI", "dava'nın"],
        ["davar", "Davarı", "Davao", "davalumbaz", "davet", "davranış", "müdavat"],
    ),
    "ceza": (
        ["ceza", "cezası", "cezayı", "cezaya", "cezalandırıldı", "CEZASI", "para-cezası"],
        ["Cezayir", "Cezayir'in", "Cezayirli", "CEZAYİR", "CEZAYIR", "Cezanne", "Cezaroğlu",
         "ceza sahası", "eczacı",
         "mücezzâ", "hececeza"],
    ),
    "fesih": (
        ["fesih", "fesihname", "feshi", "feshini", "feshedildi", "fesholundu", "FESİH", "FESHİ"],
        ["Feshane", "tefsih"],
    ),
    "şikayet": (
        ["şikayet", "şikâyet", "şikayeti", "Şikâyetler", "ŞİKAYETİ", "ŞİKÂYET"],
        ["Şikayetvar", "ŞİKÂYETVAR", "şike"],
    ),
    "suç duyurusu": (
        ["suç duyurusu", "suç duyurusunda", "suç duyuruları", "Suç\nDuyurusu", "SUÇ DUYURULARI"],
        ["suç", "duyurusu", "suçlu duyurusu", "halka arz duyurusu"],
    ),
}


def test_the_table_covers_every_configured_keyword():
    assert set(KEYWORD_WORDS) == set(DEFAULT_NEWS_CONFIG.negative_news_keywords)


@pytest.mark.parametrize("keyword,word,expected", [
    (keyword, word, expected)
    for keyword, (matching, other) in KEYWORD_WORDS.items()
    for words, expected in ((matching, True), (other, False))
    for word in words
])
def test_keyword_matches_inflections_but_not_other_words(keyword, word, expected):
    text = f"Şirket hakkında {word} haberi"
    assert mentions_keyword(text, (keyword,)) is expected
    # No other keyword may turn a non-match into a hit either.
    assert mentions_keyword(text, DEFAULT_NEWS_CONFIG.negative_news_keywords) is expected


def test_an_unrelated_word_does_not_hide_a_real_match():
    assert mentions_keyword("Cezayir'deki şirkete para cezası", ("ceza",))
