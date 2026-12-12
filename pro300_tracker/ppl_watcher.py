"""Canon Professional Print & Layout (PPL) XML PrintHistory watcher (stdlib only)."""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_PRO300_RE = re.compile(r"pro-?300", re.IGNORECASE)
_FILENAME_DATE_RE = re.compile(r"PrintHistory_(\d{4})(\d{2})(\d{2})")


def default_ppl_history_dir() -> Path:
    appdata = os.environ.get("APPDATA", "")
    return (
        Path(appdata)
        / "Canon"
        / "Professional Print & Layout"
        / "UserData"
        / "PrintHistory"
    )


def _approx_dims(
    width_hundredths_mm: int | None,
    height_hundredths_mm: int | None,
    target_w_mm: int,
    target_h_mm: int,
    tol_hundredths: int = 500,
) -> bool:
    if width_hundredths_mm is None or height_hundredths_mm is None:
        return False
    w, h = sorted((width_hundredths_mm, height_hundredths_mm))
    tw, th = sorted((target_w_mm * 100, target_h_mm * 100))
    return abs(w - tw) <= tol_hundredths and abs(h - th) <= tol_hundredths


def normalize_ppl_paper_size(
    raw_size: str,
    width_hundredths_mm: int | None = None,
    height_hundredths_mm: int | None = None,
) -> str:
    """Normalize Canon PPL paper size names and dimensions into standard tracker labels."""
    cleaned = (raw_size or "").strip()
    lowered = cleaned.lower().replace(" ", "")

    if "a3+" in lowered or "13x19" in lowered or '13"x19"' in lowered or "superb" in lowered:
        return "A3+"
    if lowered == "a3" or lowered.startswith("a3("):
        return "A3"
    if lowered == "a4" or lowered.startswith("a4("):
        return "A4"
    if lowered == "a5" or lowered.startswith("a5("):
        return "A5"
    if '4"x6"' in lowered or "4x6" in lowered or "10x15" in lowered or lowered == "kg":
        return "4x6"

    if _approx_dims(width_hundredths_mm, height_hundredths_mm, 329, 483):
        return "A3+"
    if _approx_dims(width_hundredths_mm, height_hundredths_mm, 297, 420):
        return "A3"
    if _approx_dims(width_hundredths_mm, height_hundredths_mm, 210, 297):
        return "A4"
    if _approx_dims(width_hundredths_mm, height_hundredths_mm, 102, 152):
        return "4x6"
    if _approx_dims(width_hundredths_mm, height_hundredths_mm, 148, 210):
        return "A5"

    return cleaned


def _find_text(root: ET.Element, *paths: str) -> str:
    for path in paths:
        elem = root.find(path)
        if elem is not None and elem.text and elem.text.strip():
            return elem.text.strip()
    return ""


def _find_int(root: ET.Element, *paths: str) -> int | None:
    text = _find_text(root, *paths)
    if not text:
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


def _parse_ppl_timestamp(raw_time: str, file_name: str) -> str:
    """Parse Canon PPL <PrintTime> (stored in UTC) and convert to local ISO timestamp."""
    cleaned = (raw_time or "").strip()
    if cleaned:
        for fmt in ("%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                utc_dt = datetime.strptime(cleaned, fmt).replace(tzinfo=timezone.utc)
                return utc_dt.astimezone().replace(tzinfo=None).isoformat(timespec="seconds")
            except ValueError:
                continue
    match = _FILENAME_DATE_RE.search(file_name)
    if match:
        y, m, d = match.groups()
        return f"{y}-{m}-{d}T12:00:00"
    return datetime.now().isoformat(timespec="seconds")


def parse_ppl_xml(xml_path: Path) -> dict[str, Any] | None:
    """Parse a Canon PPL PrintHistory XML file, returning None if invalid or non-PRO-300."""
    try:
        raw_text = xml_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return None

    try:
        root = ET.fromstring(raw_text)
    except ET.ParseError:
        return None

    printer_name = _find_text(root, "./Printer/Name", ".//Printer/Name")
    if not printer_name or not _PRO300_RE.search(printer_name):
        return None

    serial_no = _find_text(root, "./Printer/SerialNo", ".//Printer/SerialNo", ".//SerialNo")
    media_type = _find_text(
        root,
        "./PrintSetting/CurrentMediaType/Name",
        ".//CurrentMediaType/Name",
    )
    raw_size = _find_text(
        root,
        "./PrintSetting/CurrentPaperSize/Name",
        ".//CurrentPaperSize/Name",
    )
    width_mm100 = _find_int(
        root,
        "./PrintSetting/CurrentPaperSize/Width",
        "./PrintSetting/PaperWidth",
        ".//CurrentPaperSize/Width",
    )
    height_mm100 = _find_int(
        root,
        "./PrintSetting/CurrentPaperSize/Height",
        "./PrintSetting/PaperHeight",
        ".//CurrentPaperSize/Height",
    )
    paper_size = normalize_ppl_paper_size(raw_size, width_mm100, height_mm100)

    quality = _find_text(
        root,
        "./PrintSetting/CurrentPrintQuality/Name",
        ".//CurrentPrintQuality/Name",
    )
    borderless_print_raw = _find_text(
        root,
        "./PrintSetting/IsBorderlessPrint",
        ".//IsBorderlessPrint",
    ).lower()
    borderless_layout_raw = _find_text(
        root,
        ".//IsBorderlessLayout",
    ).lower()
    if borderless_layout_raw:
        borderless = (
            borderless_print_raw in ("true", "1", "yes")
            and borderless_layout_raw in ("true", "1", "yes")
        )
    else:
        borderless = borderless_print_raw in ("true", "1", "yes")

    pages = root.findall("./Pages/Page")
    if not pages:
        pages = root.findall(".//Pages/Page")
    sheets = max(1, len(pages))

    raw_print_time = _find_text(root, "./PrintTime", ".//PrintTime")
    timestamp = _parse_ppl_timestamp(raw_print_time, xml_path.name)

    return {
        "file_name": xml_path.name,
        "printer_name": printer_name,
        "serial_no": serial_no,
        "media_type": media_type,
        "paper_size": paper_size,
        "quality": quality,
        "borderless": borderless,
        "sheets": sheets,
        "timestamp": timestamp,
    }


def _matches_since(job_timestamp: str, since_iso: str) -> bool:
    clean_since = since_iso.strip()
    if not clean_since:
        return True
    if "T" in clean_since or " " in clean_since:
        return job_timestamp >= clean_since.replace(" ", "T")
    return job_timestamp[:10] >= clean_since[:10]


def scan_ppl_history(
    history_dir: Path | str | None = None,
    since_iso: str | None = None,
    serial_no: str | None = None,
) -> list[dict[str, Any]]:
    """Scan Canon PPL PrintHistory XML files for PRO-300 jobs sorted oldest-first."""
    target_dir = Path(history_dir) if history_dir is not None else default_ppl_history_dir()
    try:
        if not target_dir.is_dir():
            return []
        xml_files = sorted(p for p in target_dir.glob("*.xml") if p.is_file())
    except OSError:
        return []

    clean_serial = serial_no.strip().lower() if serial_no and serial_no.strip() else None
    jobs: list[dict[str, Any]] = []
    for xml_path in xml_files:
        job = parse_ppl_xml(xml_path)
        if job is None:
            continue
        if since_iso and not _matches_since(str(job["timestamp"]), since_iso):
            continue
        if clean_serial and str(job["serial_no"]).lower() != clean_serial:
            continue
        jobs.append(job)

    jobs.sort(key=lambda j: (str(j["timestamp"]), str(j["file_name"])))
    return jobs


def sync_new_ppl_prints(
    history_dir: Path | str | None = None,
    since_iso: str | None = None,
    serial_no: str | None = None,
    db_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Import unseen Canon PPL print history entries into the tracker database."""
    from .config import DB_PATH
    from .database import log_ppl_print

    target_db = db_path if db_path is not None else DB_PATH
    jobs = scan_ppl_history(
        history_dir=history_dir,
        since_iso=since_iso,
        serial_no=serial_no,
    )
    created: list[dict[str, Any]] = []
    for job in jobs:
        event = log_ppl_print(job, db_path=target_db)
        if event is not None:
            created.append(event)
    return created
