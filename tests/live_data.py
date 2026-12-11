import pytest

from fundexpert.config import DATA_ROOT
from fundexpert.data.bundle import BundleValidationError, resolve_active_bundle


def live_bundle_present(universe: str) -> bool:
    """True when the universe has an active versioned bundle or valid legacy flat files."""
    try:
        resolve_active_bundle(universe, DATA_ROOT)
    except BundleValidationError:
        return False
    return True


LIVE_DATA_AVAILABLE = live_bundle_present("tefas") and live_bundle_present("befas")

requires_live_data = pytest.mark.skipif(
    not LIVE_DATA_AVAILABLE,
    reason="No valid TEFAS/BEFAS data bundle (versioned or legacy) in DATA_ROOT",
)
