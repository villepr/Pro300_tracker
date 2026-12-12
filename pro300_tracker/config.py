"""Configuration and hardware/paper defaults for the Canon PRO-300 tracker."""

import os
import sys
from pathlib import Path

IS_FROZEN = bool(getattr(sys, "frozen", False))
if IS_FROZEN:
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    BASE_DIR = Path(sys.executable).resolve().parent
    STATIC_DIR = BUNDLE_DIR / "pro300_tracker" / "static"
else:
    BUNDLE_DIR = Path(__file__).resolve().parent.parent
    BASE_DIR = BUNDLE_DIR
    STATIC_DIR = Path(__file__).resolve().parent / "static"


def _resolve_data_dir() -> Path:
    override = os.environ.get("PRO300_TRACKER_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        return Path(local_app_data) / "PRO300-Tracker"
    return Path.home() / "AppData" / "Local" / "PRO300-Tracker"


RELEASE_DATE_PATH = BUNDLE_DIR / "RELEASE_DATE"
DATA_DIR = _resolve_data_dir()
DB_PATH = DATA_DIR / "pro300_tracker.db"
BASELINE_PATH = DATA_DIR / "baseline_cartridge_changes.json"
LEGACY_DATA_DIR = BASE_DIR / "data"
LEGACY_DB_PATH = BASE_DIR / "pro300_tracker.db"
LEGACY_BASELINE_PATH = BASE_DIR / "baseline_cartridge_changes.json"

DEFAULT_PRINTER_IP = ""
DEFAULT_CURRENCY = "€"
DEFAULT_INK_PRICE = 20.00

ABSORBER_SNMP_INDEX = 11

# Ordered list matching Canon PRO-300 SNMP indices 1..10
CHANNELS: list[dict[str, object]] = [
    {"index": 1, "channel": "MBK", "name": "Matte Black", "color_hex": "#222428"},
    {"index": 2, "channel": "PBK", "name": "Photo Black", "color_hex": "#0d0e11"},
    {"index": 3, "channel": "GY", "name": "Gray", "color_hex": "#7c848e"},
    {"index": 4, "channel": "C", "name": "Cyan", "color_hex": "#009fe3"},
    {"index": 5, "channel": "PC", "name": "Photo Cyan", "color_hex": "#6fd0f5"},
    {"index": 6, "channel": "Y", "name": "Yellow", "color_hex": "#f2c900"},
    {"index": 7, "channel": "PM", "name": "Photo Magenta", "color_hex": "#f08ac0"},
    {"index": 8, "channel": "R", "name": "Red", "color_hex": "#d92b2b"},
    {"index": 9, "channel": "CO", "name": "Chroma Optimizer", "color_hex": "#c7d4e2"},
    {"index": 10, "channel": "M", "name": "Magenta", "color_hex": "#d81b7a"},
]

CHANNEL_BY_INDEX: dict[int, dict[str, object]] = {
    int(ch["index"]): ch for ch in CHANNELS
}

PAPER_SIZE_DIMS: dict[str, tuple[float, float]] = {
    "4x6": (102.0, 152.0),
    "A4": (210.0, 297.0),
    "A3": (297.0, 420.0),
    "A3+": (329.0, 483.0),
}


def _paper_entries(
    paper_type: str,
    paper_class: str,
    prices_by_size: dict[str, float],
) -> list[dict[str, object]]:
    entries: list[dict[str, object]] = []
    for size, price in prices_by_size.items():
        w, h = PAPER_SIZE_DIMS[size]
        entries.append(
            {
                "paper_type": paper_type,
                "paper_size": size,
                "width_mm": w,
                "height_mm": h,
                "paper_class": paper_class,
                "price_per_sheet": price,
            }
        )
    return entries


# Built-in Canon PRO-300 fixed papers + Custom Paper defaults (all editable in Settings)
_CANON_PHOTO_4_SIZES = {"4x6": 0.50, "A4": 2.50, "A3": 3.00, "A3+": 4.00}
_CANON_PHOTO_3_SIZES = {"A4": 2.50, "A3": 3.00, "A3+": 4.00}

DEFAULT_PAPERS: list[dict[str, object]] = [
    *_paper_entries("Custom Paper (Default)", "matte_fine_art", {"4x6": 1.00, "A4": 3.00, "A3": 5.00, "A3+": 6.00}),
    *_paper_entries("Photo Paper Pro Platinum", "glossy_luster", _CANON_PHOTO_4_SIZES),
    *_paper_entries("Photo Paper Pro Luster", "glossy_luster", _CANON_PHOTO_4_SIZES),
    *_paper_entries("Photo Paper Plus Glossy II", "glossy_luster", _CANON_PHOTO_4_SIZES),
    *_paper_entries("Photo Paper Plus Semi-Gloss", "glossy_luster", _CANON_PHOTO_4_SIZES),
    *_paper_entries("Matte Photo Paper", "matte_fine_art", _CANON_PHOTO_4_SIZES),
    *_paper_entries("Pro Premium Matte", "matte_fine_art", _CANON_PHOTO_3_SIZES),
    *_paper_entries('Fine Art "Museum Etching"', "matte_fine_art", _CANON_PHOTO_3_SIZES),
    *_paper_entries("Plain Paper", "plain", {"A4": 0.02, "A3": 0.05}),
]
