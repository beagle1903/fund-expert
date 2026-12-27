"""Read TEFAS/BEFAS CSV exports and rename columns to internal snake_case names."""

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from fundexpert.config import MAX_CSV_SIZE_BYTES

GETIRI_RENAME: dict[str, str] = {
    "Fon Kodu": "fon_kodu",
    "Fon Adı": "fon_adi",
    "Şemsiye Fon Türü": "umbrella_type",
    "Fonun Risk Değeri": "risk",
    "1 Ay (%)": "ret_1m",
    "3 Ay (%)": "ret_3m",
    "6 Ay (%)": "ret_6m",
    "Yılbaşından İtibaren (%)": "ret_ytd",
    "1 Yıl (%)": "ret_1y",
    "3 Yıl (%)": "ret_3y",
    "5 Yıl (%)": "ret_5y",
}

BUYUKLUK_RENAME: dict[str, str] = {
    "Fon Kodu": "fon_kodu",
    "Fon Adı": "fon_adi",
    "Şemsiye Fon Türü": "umbrella_type",
    "İlk Portföy Büyüklüğü": "aum_first",
    "Son Portföy Büyüklüğü": "aum_last",
    "Portföy Büyüklüğü Değişimi (%)": "aum_change_pct",
    "Tedavüldeki İlk Pay Adedi": "units_first",
    "Tedavüldeki Son Pay Adedi": "units_last",
    "Pay Adedi Değişimi (%)": "units_change_pct",
    # "Getiri Oranı (%)" intentionally dropped — redundant with getiri.csv
}

YONETIM_RENAME: dict[str, str] = {
    "Fon Kodu": "fon_kodu",
    "Fon Adı": "fon_adi",
    "Şemsiye Fon Türü": "umbrella_type",
    "Uygulanan Yönetim Ücreti Yıllık (%)": "applied_management_fee_pct",
    "Fon İç Tüzüğünde Yer Alan Yönetim Ücreti Yıllık (%)": "bylaw_management_fee_pct",
    # "Yıllık Getiri Oranı (%)" intentionally dropped — redundant with getiri.csv
}

# Optional bundle file: the codes of funds open to the platform (işlem gören);
# for TEFAS only those that could be bought at export time.
OPEN_CODES_FILENAME = "islem_goren.csv"
OPEN_CODES_RENAME: dict[str, str] = {"Fon Kodu": "fon_kodu"}


@dataclass
class UniverseData:
    getiri: pd.DataFrame
    buyukluk: pd.DataFrame
    yonetim_ucreti: pd.DataFrame
    open_codes: frozenset[str] | None = None


def _read_one(path: Path, rename: dict[str, str]) -> pd.DataFrame:
    if not path.is_file():
        raise FileNotFoundError(f"Required CSV file is missing: {path.name}")
    if path.stat().st_size > MAX_CSV_SIZE_BYTES:
        raise ValueError(f"File {path.name} exceeds size limit of {MAX_CSV_SIZE_BYTES} bytes.")
    df = pd.read_csv(
        path,
        skiprows=3,        # rows 0-2: export metadata; row 3: header
        encoding="utf-8-sig",
        decimal=",",
        usecols=list(rename.keys()),
        dtype={"Fon Kodu": "string[pyarrow]", "Fon Adı": "string[pyarrow]", "Şemsiye Fon Türü": "category"},
    )
    return df.rename(columns=rename)


def load_universe(
    getiri_path: Path,
    buyukluk_path: Path,
    yonetim_path: Path,
) -> UniverseData:
    """Load the three CSVs for a single universe (tefas or befas)."""
    return UniverseData(
        getiri=_read_one(getiri_path,  GETIRI_RENAME),
        buyukluk=_read_one(buyukluk_path, BUYUKLUK_RENAME),
        yonetim_ucreti=_read_one(yonetim_path,  YONETIM_RENAME),
    )

def read_open_codes(path: Path) -> pd.DataFrame:
    """Load the open-to-platform fund codes for a single universe."""
    return _read_one(path, OPEN_CODES_RENAME)


def load_candidates_for_universe(universe: str, data_root: Path) -> pd.DataFrame:
    """Resolve, validate, load, and merge one universe's active data bundle."""
    from fundexpert.data.bundle import load_bundle_frames, resolve_active_bundle
    from fundexpert.data.merge import merge_universe
    bundle = resolve_active_bundle(universe, data_root)
    frames = load_bundle_frames(bundle)
    return merge_universe(frames, universe=universe)
