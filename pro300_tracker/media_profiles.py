"""Automatic Canon Media Configuration Tool profile discovery (stdlib only)."""

from __future__ import annotations

import os
import tarfile
import xml.etree.ElementTree as ET
from pathlib import Path

_SKIP_KEYWORDS = ("printable disc", "nail sticker")


def _default_media_tool_root() -> Path:
    program_data = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
    return Path(program_data) / "Canon" / "Media Configuration Tool"


def _inspect_profile_dir(directory: Path) -> tuple[bool, int, float, list[Path]]:
    """Return (has_pro300_icc, tar_count, latest_mtime, tar_paths) for a directory."""
    try:
        tar_paths = sorted(p for p in directory.glob("miniPOP_*.tar") if p.is_file())
    except OSError:
        return False, 0, 0.0, []

    if not tar_paths:
        return False, 0, 0.0, []

    has_pro300_icc = False
    latest_mtime = 0.0

    for tar_path in tar_paths:
        try:
            mtime = tar_path.stat().st_mtime
            if mtime > latest_mtime:
                latest_mtime = mtime
        except OSError:
            pass

        if has_pro300_icc:
            continue

        try:
            with tarfile.open(tar_path, "r:*") as tf:
                for member in tf.getmembers():
                    lowered = member.name.lower()
                    if ("pro-300" in lowered or "pro300" in lowered) and (
                        lowered.endswith(".icc") or lowered.endswith(".icm") or "icc" in lowered
                    ):
                        has_pro300_icc = True
                        break
                    if "pro-300" in lowered or "pro300" in lowered:
                        has_pro300_icc = True
                        break
        except (OSError, tarfile.TarError):
            continue

    return has_pro300_icc, len(tar_paths), latest_mtime, tar_paths


def _find_tar_member(tf: tarfile.TarFile, filename: str) -> tarfile.TarInfo | None:
    target = filename.lower()
    for member in tf.getmembers():
        if member.isfile() and Path(member.name).name.lower() == target:
            return member
    return None


def _parse_hmn_paper_type(xml_bytes: bytes) -> str | None:
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return None

    for elem in root.iter("medianame_item"):
        lang = (elem.attrib.get("language") or "").strip().upper()
        if lang == "EN" and elem.text and elem.text.strip():
            return elem.text.strip()
    return None


def _parse_hmi2_paper_class(xml_bytes: bytes, paper_type: str) -> str:
    lower_name = paper_type.lower()
    if "plain paper" in lower_name:
        return "plain"

    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return "matte_fine_art" if "matte" in lower_name else "glossy_luster"

    for elem in root.iter("bk_ink_type"):
        ink_type = (elem.text or "").strip().upper()
        if ink_type == "MBK":
            return "matte_fine_art"
        if ink_type:
            return "glossy_luster"

    return "matte_fine_art" if "matte" in lower_name else "glossy_luster"


def _parse_minipop_tar(tar_path: Path) -> dict[str, object] | None:
    is_custom = "00000000-0000-0000-0000-" not in tar_path.name
    try:
        with tarfile.open(tar_path, "r:*") as tf:
            hmn_member = _find_tar_member(tf, "HMN.xml")
            if hmn_member is None:
                return None
            hmn_file = tf.extractfile(hmn_member)
            if hmn_file is None:
                return None
            paper_type = _parse_hmn_paper_type(hmn_file.read())
            if not paper_type:
                return None

            lower_name = paper_type.lower()
            if any(skip in lower_name for skip in _SKIP_KEYWORDS):
                return None

            hmi2_member = _find_tar_member(tf, "HMI2.xml")
            hmi2_bytes = b""
            if hmi2_member is not None:
                hmi2_file = tf.extractfile(hmi2_member)
                if hmi2_file is not None:
                    hmi2_bytes = hmi2_file.read()

            paper_class = _parse_hmi2_paper_class(hmi2_bytes, paper_type)
            return {
                "paper_type": paper_type,
                "paper_class": paper_class,
                "is_custom": is_custom,
            }
    except (OSError, tarfile.TarError):
        return None


def discover_canon_media_profiles(
    base_dir: Path | str | None = None,
) -> list[dict[str, object]]:
    """Scan Canon Media Configuration Tool folders for PRO-300 miniPOP_*.tar profiles."""
    root = Path(base_dir) if base_dir is not None else _default_media_tool_root()
    try:
        if not root.is_dir():
            return []
        candidate_dirs = [root] + [p for p in root.iterdir() if p.is_dir()]
    except OSError:
        return []

    pro300_tars: list[Path] = []
    fallback_tars: list[Path] = []

    for cand in candidate_dirs:
        has_pro300, tar_count, _latest_mtime, tars = _inspect_profile_dir(cand)
        if tar_count == 0:
            continue
        if has_pro300:
            pro300_tars.extend(tars)
        else:
            fallback_tars.extend(tars)

    target_tars = pro300_tars if pro300_tars else fallback_tars
    if not target_tars:
        return []

    parsed: list[dict[str, object]] = []
    for tar_path in target_tars:
        entry = _parse_minipop_tar(tar_path)
        if entry is not None:
            parsed.append(entry)

    # Sort custom profiles first, then alphabetically; deduplicate by case-insensitive paper_type
    parsed.sort(key=lambda p: (not bool(p["is_custom"]), str(p["paper_type"]).lower()))

    deduped: list[dict[str, object]] = []
    seen_names: set[str] = set()
    for item in parsed:
        key = str(item["paper_type"]).lower()
        if key in seen_names:
            continue
        seen_names.add(key)
        deduped.append(item)

    return deduped
