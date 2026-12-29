"""SQLite storage, snapshot diffing, and cost-tracking logic for Canon PRO-300."""

from __future__ import annotations

import csv
import io
import json
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterator

from .config import (
    BASELINE_PATH,
    CHANNELS,
    DB_PATH,
    DEFAULT_CURRENCY,
    DEFAULT_INK_PRICE,
    DEFAULT_PAPERS,
    DEFAULT_PRINTER_IP,
    LEGACY_BASELINE_PATH,
    LEGACY_DATA_DIR,
    LEGACY_DB_PATH,
    PAPER_SIZE_DIMS,
)
from .media_profiles import discover_canon_media_profiles
from .swap_advisor import build_swap_advisor


@contextmanager
def _connect(db_path: Path | str = DB_PATH) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        with conn:
            yield conn
    finally:
        conn.close()


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _migrate_legacy_data_files() -> None:
    """Move legacy app-folder data files into %LOCALAPPDATA%\\PRO300-Tracker once."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    legacy_db_candidates = [
        LEGACY_DATA_DIR / "pro300_tracker.db",
        LEGACY_DB_PATH,
    ]
    if not DB_PATH.exists():
        for legacy_db in legacy_db_candidates:
            if legacy_db.resolve() == DB_PATH.resolve():
                continue
            if legacy_db.is_file():
                for suffix in ("", "-wal", "-shm"):
                    src = Path(f"{legacy_db}{suffix}")
                    dst = Path(f"{DB_PATH}{suffix}")
                    if src.is_file() and not dst.exists():
                        try:
                            shutil.move(str(src), str(dst))
                        except OSError:
                            pass
                break

    legacy_baseline_candidates = [
        LEGACY_DATA_DIR / "baseline_cartridge_changes.json",
        LEGACY_BASELINE_PATH,
    ]
    if not BASELINE_PATH.exists():
        for legacy_baseline in legacy_baseline_candidates:
            if legacy_baseline.resolve() == BASELINE_PATH.resolve():
                continue
            if legacy_baseline.is_file():
                try:
                    shutil.move(str(legacy_baseline), str(BASELINE_PATH))
                except OSError:
                    pass
                break


def _load_baseline_dates(baseline_path: Path | str = BASELINE_PATH) -> dict[str, str]:
    path = Path(baseline_path)
    if not path.is_file() and path == BASELINE_PATH and LEGACY_BASELINE_PATH.is_file():
        path = LEGACY_BASELINE_PATH
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    cartridges = payload.get("cartridges")
    if not isinstance(cartridges, dict):
        return {}
    dates: dict[str, str] = {}
    for ch, info in cartridges.items():
        if isinstance(info, dict) and info.get("last_changed"):
            dates[str(ch).upper()] = str(info["last_changed"])
    return dates


def init_db(
    db_path: Path | str = DB_PATH,
    baseline_path: Path | str = BASELINE_PATH,
) -> None:
    """Create tables and seed settings, cartridge defaults, baseline dates, and papers."""
    if Path(db_path).resolve() == DB_PATH.resolve():
        _migrate_legacy_data_files()
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    with _connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS cartridge_config (
                channel TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                color_hex TEXT NOT NULL,
                sort_order INTEGER NOT NULL,
                unit_price REAL NOT NULL,
                last_changed TEXT
            );

            CREATE TABLE IF NOT EXISTS paper_catalog (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                paper_type TEXT NOT NULL,
                paper_size TEXT NOT NULL,
                width_mm REAL NOT NULL,
                height_mm REAL NOT NULL,
                paper_class TEXT NOT NULL,
                price_per_sheet REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                page_count INTEGER NOT NULL,
                absorber_level INTEGER,
                levels_json TEXT NOT NULL,
                counters_json TEXT NOT NULL DEFAULT '{}',
                source TEXT NOT NULL DEFAULT 'snmp'
            );

            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                event_type TEXT NOT NULL,
                summary TEXT NOT NULL,
                channel TEXT,
                pages_delta INTEGER NOT NULL DEFAULT 0,
                sheets INTEGER NOT NULL DEFAULT 0,
                paper_id INTEGER REFERENCES paper_catalog(id) ON DELETE SET NULL,
                paper_label TEXT,
                ink_delta_pct REAL NOT NULL DEFAULT 0,
                ink_cost REAL NOT NULL DEFAULT 0,
                paper_cost REAL NOT NULL DEFAULT 0,
                total_cost REAL NOT NULL DEFAULT 0,
                notes TEXT NOT NULL DEFAULT '',
                details_json TEXT NOT NULL DEFAULT '{}',
                snapshot_id INTEGER REFERENCES snapshots(id) ON DELETE SET NULL
            );
            """
        )

        # Migrate existing snapshots table if counters_json column is missing
        snap_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(snapshots)").fetchall()
        }
        if "counters_json" not in snap_cols:
            conn.execute(
                "ALTER TABLE snapshots ADD COLUMN counters_json TEXT NOT NULL DEFAULT '{}'"
            )

        # Seed default settings
        defaults = {
            "printer_ip": DEFAULT_PRINTER_IP,
            "currency": DEFAULT_CURRENCY,
            "default_ink_price": f"{DEFAULT_INK_PRICE:.2f}",
            "tracking_started_at": date.today().isoformat(),
            "idle_reminder_enabled": "false",
            "idle_reminder_days": "7",
            "locale": "auto",
        }
        for key, value in defaults.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (key, value),
            )

        # Seed cartridge config if empty
        cart_count = conn.execute("SELECT COUNT(*) FROM cartridge_config").fetchone()[0]
        if cart_count == 0:
            baseline_dates = _load_baseline_dates(baseline_path)
            price_row = conn.execute(
                "SELECT value FROM settings WHERE key = 'default_ink_price'"
            ).fetchone()
            default_price = float(price_row["value"]) if price_row else DEFAULT_INK_PRICE
            for ch in CHANNELS:
                code = str(ch["channel"])
                conn.execute(
                    """
                    INSERT INTO cartridge_config
                        (channel, name, color_hex, sort_order, unit_price, last_changed)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        code,
                        str(ch["name"]),
                        str(ch["color_hex"]),
                        int(ch["index"]),
                        default_price,
                        baseline_dates.get(code),
                    ),
                )

        # Seed starter paper catalog if empty
        paper_count = conn.execute("SELECT COUNT(*) FROM paper_catalog").fetchone()[0]
        if paper_count == 0:
            for paper in DEFAULT_PAPERS:
                conn.execute(
                    """
                    INSERT INTO paper_catalog
                        (paper_type, paper_size, width_mm, height_mm, paper_class, price_per_sheet)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        paper["paper_type"],
                        paper["paper_size"],
                        paper["width_mm"],
                        paper["height_mm"],
                        paper["paper_class"],
                        paper["price_per_sheet"],
                    ),
                )

        # Seed baseline cartridge_change activity events once if events table is empty
        event_count = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        if event_count == 0:
            baseline_rows = conn.execute(
                """
                SELECT channel, name, unit_price, last_changed
                FROM cartridge_config
                WHERE last_changed IS NOT NULL AND last_changed != ''
                ORDER BY sort_order ASC
                """
            ).fetchall()
            for row in baseline_rows:
                price = round(float(row["unit_price"]), 2)
                ts = f"{row['last_changed']}T12:00:00"
                details = json.dumps(
                    {
                        "source": "baseline",
                        "unit_price": price,
                        "channel": row["channel"],
                    }
                )
                conn.execute(
                    """
                    INSERT INTO events
                        (timestamp, event_type, summary, channel, ink_cost, paper_cost, total_cost, details_json)
                    VALUES (?, 'cartridge_change', ?, ?, ?, 0, ?, ?)
                    """,
                    (
                        ts,
                        f"{row['channel']} ({row['name']}) installed (baseline)",
                        row["channel"],
                        price,
                        price,
                        details,
                    ),
                )


def _row_to_snapshot(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    counters: dict[str, int] = {}
    if "counters_json" in row.keys() and row["counters_json"]:
        try:
            parsed = json.loads(row["counters_json"])
            if isinstance(parsed, dict):
                counters = {str(k): int(v) for k, v in parsed.items()}
        except (json.JSONDecodeError, TypeError, ValueError):
            counters = {}
    return {
        "id": row["id"],
        "timestamp": row["timestamp"],
        "page_count": row["page_count"],
        "absorber_level": row["absorber_level"],
        "levels": json.loads(row["levels_json"]),
        "counters": counters,
        "source": row["source"],
    }


def _row_to_event(row: sqlite3.Row) -> dict[str, Any]:
    try:
        details = json.loads(row["details_json"]) if row["details_json"] else {}
    except json.JSONDecodeError:
        details = {}
    paper_label = row["paper_label"] or ""
    paper_type = details.get("paper_type")
    paper_size = details.get("paper_size")
    if not paper_type and paper_label:
        if " (" in paper_label and paper_label.endswith(")"):
            paper_type, rest = paper_label.rsplit(" (", 1)
            paper_size = paper_size or rest[:-1]
        elif " — " in paper_label:
            paper_type, paper_size = paper_label.split(" — ", 1)
        else:
            paper_type = paper_label
    return {
        "id": row["id"],
        "timestamp": row["timestamp"],
        "event_type": row["event_type"],
        "summary": row["summary"],
        "channel": row["channel"],
        "pages_delta": row["pages_delta"],
        "sheets": row["sheets"],
        "paper_id": row["paper_id"],
        "paper_label": row["paper_label"],
        "paper_type": paper_type,
        "paper_size": paper_size,
        "ink_delta_pct": row["ink_delta_pct"],
        "ink_cost": row["ink_cost"],
        "paper_cost": row["paper_cost"],
        "total_cost": row["total_cost"],
        "notes": row["notes"],
        "details": details,
        "details_json": row["details_json"],
        "snapshot_id": row["snapshot_id"],
    }


def _row_to_paper(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "paper_type": row["paper_type"],
        "paper_size": row["paper_size"],
        "width_mm": row["width_mm"],
        "height_mm": row["height_mm"],
        "paper_class": row["paper_class"],
        "price_per_sheet": row["price_per_sheet"],
    }


def _clamp_idle_days(value: Any, default: int = 7) -> int:
    try:
        days = int(value)
    except (TypeError, ValueError):
        days = default
    return max(1, min(60, days))


def _days_since_iso(ts_str: str | None) -> int | None:
    if not ts_str or not str(ts_str).strip():
        return None
    cleaned = str(ts_str).strip()
    try:
        parsed_date = datetime.fromisoformat(cleaned).date()
    except ValueError:
        try:
            parsed_date = date.fromisoformat(cleaned[:10])
        except ValueError:
            return None
    return max(0, (datetime.now().date() - parsed_date).days)


def _parse_details_json(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


def _is_nozzle_check_event(details: dict[str, Any]) -> bool:
    return bool(details.get("nozzle_check")) if isinstance(details, dict) else False


def _is_major_cleaning_event(ink_delta_pct: float, details: dict[str, Any]) -> bool:
    if _is_nozzle_check_event(details):
        return False
    drops = details.get("channel_drops_pct") if isinstance(details, dict) else None
    channels_dropped = (
        sum(1 for v in drops.values() if isinstance(v, (int, float)) and v > 0)
        if isinstance(drops, dict)
        else 0
    )
    return channels_dropped >= 2 or abs(float(ink_delta_pct or 0.0)) >= 5.0


def _parse_iso_sort_key(ts: str) -> tuple[int, Any]:
    cleaned = str(ts).strip()
    try:
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is not None:
            dt = dt.replace(tzinfo=None)
        return (1, dt)
    except ValueError:
        return (0, cleaned)


def _select_latest_activity(
    candidates: list[tuple[str | None, str]],
) -> tuple[str | None, str | None]:
    best_ts: str | None = None
    best_key: tuple[int, Any] | None = None
    best_type: str | None = None
    for ts, activity_type in candidates:
        if not ts:
            continue
        key = _parse_iso_sort_key(ts)
        if best_key is None or key > best_key:
            best_ts = ts
            best_key = key
            best_type = activity_type
    return best_ts, best_type


def _compute_idle_reminder(
    settings: dict[str, Any],
    activity_summary: dict[str, Any],
    today: date | None = None,
) -> dict[str, Any]:
    """Compute canonical idle reminder status from settings and activity summary."""
    today_date = today or datetime.now().date()
    enabled = bool(settings.get("idle_reminder_enabled"))
    threshold_days = _clamp_idle_days(settings.get("idle_reminder_days", 7))
    days_since_last_print = activity_summary.get("days_since_last_print")
    last_print_at = activity_summary.get("last_print_at")
    days_since_last_activity = activity_summary.get("days_since_last_activity")
    last_activity_at = activity_summary.get("last_activity_at")
    last_activity_type = activity_summary.get("last_activity_type")

    idle_days = days_since_last_activity
    if idle_days is None:
        idle_days = days_since_last_print

    if idle_days is None:
        started_at = settings.get("tracking_started_at")
        if started_at:
            try:
                started_date = date.fromisoformat(str(started_at).strip()[:10])
                idle_days = max(0, (today_date - started_date).days)
            except ValueError:
                idle_days = None

    is_due = bool(enabled and idle_days is not None and idle_days >= threshold_days)
    return {
        "enabled": enabled,
        "threshold_days": threshold_days,
        "idle_days": idle_days,
        "days_since_last_print": days_since_last_print,
        "has_prints": last_print_at is not None,
        "last_print_at": last_print_at,
        "last_activity_at": last_activity_at,
        "last_activity_type": last_activity_type,
        "days_since_last_activity": days_since_last_activity,
        "has_activity": last_activity_at is not None,
        "is_due": is_due,
    }


def _get_settings_dict(conn: sqlite3.Connection) -> dict[str, Any]:
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    raw = {row["key"]: row["value"] for row in rows}
    idle_enabled = str(raw.get("idle_reminder_enabled", "false")).strip().lower() == "true"
    idle_days = _clamp_idle_days(raw.get("idle_reminder_days", "7"))
    return {
        "printer_ip": raw.get("printer_ip", DEFAULT_PRINTER_IP),
        "currency": raw.get("currency", DEFAULT_CURRENCY),
        "default_ink_price": float(raw.get("default_ink_price", DEFAULT_INK_PRICE)),
        "tracking_started_at": raw.get("tracking_started_at", date.today().isoformat()),
        "idle_reminder_enabled": idle_enabled,
        "idle_reminder_days": idle_days,
        "locale": (raw.get("locale") or "auto").strip() or "auto",
    }


def _get_cartridges_list(
    conn: sqlite3.Connection, latest_levels: dict[str, int] | None
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT channel, name, color_hex, unit_price, last_changed
        FROM cartridge_config
        ORDER BY sort_order ASC
        """
    ).fetchall()
    levels = latest_levels or {}
    return [
        {
            "channel": row["channel"],
            "name": row["name"],
            "color_hex": row["color_hex"],
            "unit_price": row["unit_price"],
            "last_changed": row["last_changed"],
            "level": levels.get(row["channel"]),
        }
        for row in rows
    ]


def get_full_state(db_path: Path | str = DB_PATH) -> dict[str, Any]:
    """Return full tracker state for the UI."""
    with _connect(db_path) as conn:
        settings = _get_settings_dict(conn)
        snap_row = conn.execute(
            "SELECT * FROM snapshots ORDER BY id DESC LIMIT 1"
        ).fetchone()
        latest_snapshot = _row_to_snapshot(snap_row)
        latest_levels = latest_snapshot["levels"] if latest_snapshot else None
        cartridges = _get_cartridges_list(conn, latest_levels)

        paper_rows = conn.execute(
            "SELECT * FROM paper_catalog ORDER BY paper_type ASC, width_mm ASC, id ASC"
        ).fetchall()
        usage_rows = conn.execute(
            """
            SELECT
                pc.paper_type AS paper_type,
                COALESCE(SUM(COALESCE(NULLIF(e.sheets, 0), e.pages_delta, 1)), 0) AS total_sheets
            FROM events e
            JOIN paper_catalog pc ON pc.id = e.paper_id
            WHERE e.event_type = 'print' AND e.paper_id IS NOT NULL
            GROUP BY pc.paper_type
            """
        ).fetchall()
        usage_by_type = {str(r["paper_type"]): int(r["total_sheets"]) for r in usage_rows}
        papers = [
            {**_row_to_paper(r), "usage_sheets": usage_by_type.get(str(r["paper_type"]), 0)}
            for r in paper_rows
        ]

        agg = conn.execute(
            """
            SELECT
                COALESCE(SUM(CASE WHEN event_type = 'cartridge_change' THEN ink_cost ELSE 0.0 END), 0.0) AS total_ink_cost,
                COALESCE(SUM(paper_cost), 0.0) AS total_paper_cost,
                COALESCE(SUM(CASE WHEN event_type = 'cartridge_change' THEN 1 ELSE 0 END), 0) AS cartridge_changes,
                COALESCE(SUM(CASE WHEN event_type = 'print' THEN 1 ELSE 0 END), 0) AS logged_prints,
                COALESCE(SUM(CASE WHEN event_type = 'maintenance' THEN 1 ELSE 0 END), 0) AS maintenance_events
            FROM events
            """
        ).fetchone()

        total_ink_cost = round(float(agg["total_ink_cost"]), 2)
        total_paper_cost = round(float(agg["total_paper_cost"]), 2)
        total_cost = round(total_ink_cost + total_paper_cost, 2)

        print_ts_row = conn.execute(
            """
            SELECT MAX(timestamp) AS ts
            FROM events
            WHERE event_type = 'print' AND details_json NOT LIKE '%baseline%'
            """
        ).fetchone()
        last_print_at = print_ts_row["ts"] if print_ts_row and print_ts_row["ts"] else None
        if last_print_at is None:
            fallback_row = conn.execute(
                "SELECT MAX(timestamp) AS ts FROM events WHERE event_type = 'print'"
            ).fetchone()
            last_print_at = fallback_row["ts"] if fallback_row and fallback_row["ts"] else None

        maint_rows = conn.execute(
            """
            SELECT timestamp, ink_delta_pct, details_json
            FROM events
            WHERE event_type = 'maintenance'
            ORDER BY timestamp DESC, id DESC
            """
        ).fetchall()
        last_cleaning_at: str | None = None
        last_nozzle_check_at: str | None = None
        last_major_cleaning_at: str | None = None
        for row in maint_rows:
            ts = row["timestamp"]
            if not ts:
                continue
            details = _parse_details_json(row["details_json"])
            if _is_nozzle_check_event(details):
                if last_nozzle_check_at is None:
                    last_nozzle_check_at = ts
            else:
                if last_cleaning_at is None:
                    last_cleaning_at = ts
                if last_major_cleaning_at is None and _is_major_cleaning_event(
                    row["ink_delta_pct"], details
                ):
                    last_major_cleaning_at = ts
            if last_cleaning_at and last_nozzle_check_at and last_major_cleaning_at:
                break

        swap_rows = conn.execute(
            """
            SELECT timestamp, details_json
            FROM events
            WHERE event_type = 'cartridge_change'
            ORDER BY timestamp DESC, id DESC
            """
        ).fetchall()
        last_cartridge_swap_at: str | None = None
        for row in swap_rows:
            ts = row["timestamp"]
            if not ts:
                continue
            details = _parse_details_json(row["details_json"])
            if details.get("source") != "baseline":
                last_cartridge_swap_at = ts
                break

        last_activity_at, last_activity_type = _select_latest_activity(
            [
                (last_print_at, "print"),
                (last_nozzle_check_at, "nozzle_check"),
                (last_major_cleaning_at, "cleaning"),
                (last_cartridge_swap_at, "cartridge_change"),
            ]
        )

        activity_summary = {
            "last_print_at": last_print_at,
            "days_since_last_print": _days_since_iso(last_print_at),
            "last_cleaning_at": last_cleaning_at,
            "days_since_last_cleaning": _days_since_iso(last_cleaning_at),
            "last_nozzle_check_at": last_nozzle_check_at,
            "days_since_last_nozzle_check": _days_since_iso(last_nozzle_check_at),
            "last_activity_at": last_activity_at,
            "days_since_last_activity": _days_since_iso(last_activity_at),
            "last_activity_type": last_activity_type,
        }

        return {
            "settings": settings,
            "latest_snapshot": latest_snapshot,
            "cartridges": cartridges,
            "papers": papers,
            "totals": {
                "total_ink_cost": total_ink_cost,
                "total_paper_cost": total_paper_cost,
                "total_cost": total_cost,
                "cartridge_changes": int(agg["cartridge_changes"]),
                "logged_prints": int(agg["logged_prints"]),
                "maintenance_events": int(agg["maintenance_events"]),
            },
            "activity_summary": activity_summary,
            "idle_reminder": _compute_idle_reminder(settings, activity_summary),
            "swap_advisor": _get_swap_advisor_for_conn(conn, cartridges),
        }


def _get_swap_advisor_for_conn(
    conn: sqlite3.Connection,
    cartridges: list[dict[str, Any]],
) -> dict[str, Any]:
    snap_rows = conn.execute(
        "SELECT id, timestamp, page_count, absorber_level, levels_json, counters_json, source FROM snapshots ORDER BY id ASC"
    ).fetchall()
    snapshots = [
        snap for snap in (_row_to_snapshot(row) for row in snap_rows) if snap is not None
    ]
    price_rows = conn.execute(
        """
        SELECT snapshot_id, channel, ink_cost
        FROM events
        WHERE event_type = 'cartridge_change'
          AND snapshot_id IS NOT NULL
          AND channel IS NOT NULL
        """
    ).fetchall()
    swap_event_prices = {
        (int(row["snapshot_id"]), str(row["channel"]).upper()): float(row["ink_cost"])
        for row in price_rows
    }
    return build_swap_advisor(
        snapshots=snapshots,
        cartridges=cartridges,
        swap_event_prices=swap_event_prices,
    )


def get_swap_advisor(db_path: Path | str = DB_PATH) -> dict[str, Any]:
    """Return swap-cycle calibration, history, and next-swap bundle recommendation."""
    with _connect(db_path) as conn:
        snap_row = conn.execute(
            "SELECT levels_json FROM snapshots ORDER BY id DESC LIMIT 1"
        ).fetchone()
        latest_levels = json.loads(snap_row["levels_json"]) if snap_row else None
        cartridges = _get_cartridges_list(conn, latest_levels)
        return _get_swap_advisor_for_conn(conn, cartridges)


def _insert_event(
    conn: sqlite3.Connection,
    *,
    timestamp: str,
    event_type: str,
    summary: str,
    channel: str | None = None,
    pages_delta: int = 0,
    sheets: int = 0,
    paper_id: int | None = None,
    paper_label: str | None = None,
    ink_delta_pct: float = 0.0,
    ink_cost: float = 0.0,
    paper_cost: float = 0.0,
    total_cost: float = 0.0,
    notes: str = "",
    details: dict[str, Any] | None = None,
    snapshot_id: int | None = None,
) -> dict[str, Any]:
    details_json = json.dumps(details or {})
    cur = conn.execute(
        """
        INSERT INTO events (
            timestamp, event_type, summary, channel, pages_delta, sheets,
            paper_id, paper_label, ink_delta_pct, ink_cost, paper_cost,
            total_cost, notes, details_json, snapshot_id
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            timestamp,
            event_type,
            summary,
            channel,
            pages_delta,
            sheets,
            paper_id,
            paper_label,
            ink_delta_pct,
            round(ink_cost, 4),
            round(paper_cost, 4),
            round(total_cost, 4),
            notes,
            details_json,
            snapshot_id,
        ),
    )
    row = conn.execute("SELECT * FROM events WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _row_to_event(row)


def _counter_delta(
    old_counters: dict[str, int],
    new_counters: dict[str, int],
    key: str,
) -> int:
    if key in old_counters and key in new_counters:
        return max(0, int(new_counters[key]) - int(old_counters[key]))
    return 0


def _format_print_summary(
    pages_delta: int,
    new_page_count: int,
    large_delta: int,
    small_delta: int,
    color_delta: int,
    bw_delta: int,
) -> str:
    if large_delta > 0 and small_delta == 0:
        size_part = f"{large_delta} Large (A3/A3+)"
        count_for_plural = large_delta
    elif small_delta > 0 and large_delta == 0:
        size_part = f"{small_delta} Small (A4/4x6)"
        count_for_plural = small_delta
    elif large_delta > 0 and small_delta > 0:
        size_part = f"{large_delta} Large (A3/A3+) + {small_delta} Small (A4/4x6)"
        count_for_plural = 2
    else:
        plural = "s" if pages_delta != 1 else ""
        return f"Printed {pages_delta} page{plural} (SNMP counter #{new_page_count})"

    if color_delta > 0 and bw_delta == 0:
        mode_part = " color"
    elif bw_delta > 0 and color_delta == 0:
        mode_part = " B&W"
    else:
        mode_part = ""

    plural = "s" if count_for_plural != 1 else ""
    return f"Printed {size_part}{mode_part} page{plural}"


def record_snapshot(
    poll_data: dict[str, Any],
    source: str = "snmp",
    db_path: Path | str = DB_PATH,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Record a printer poll snapshot and log detected swaps, prints, or maintenance."""
    timestamp = _now_iso()
    new_page_count = int(poll_data["page_count"])
    raw_absorber = poll_data.get("absorber_level")
    absorber_level = int(raw_absorber) if raw_absorber is not None else None
    new_levels = {str(k): int(v) for k, v in dict(poll_data["levels"]).items()}
    new_counters = {
        str(k): int(v)
        for k, v in dict(poll_data.get("counters") or {}).items()
        if isinstance(v, (int, float))
    }

    with _connect(db_path) as conn:
        prev_row = conn.execute(
            "SELECT * FROM snapshots ORDER BY id DESC LIMIT 1"
        ).fetchone()

        cur = conn.execute(
            """
            INSERT INTO snapshots (timestamp, page_count, absorber_level, levels_json, counters_json, source)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                timestamp,
                new_page_count,
                absorber_level,
                json.dumps(new_levels),
                json.dumps(new_counters),
                source,
            ),
        )
        snapshot_id = int(cur.lastrowid)
        snap_row = conn.execute(
            "SELECT * FROM snapshots WHERE id = ?", (snapshot_id,)
        ).fetchone()
        snapshot = _row_to_snapshot(snap_row)
        assert snapshot is not None

        created_events: list[dict[str, Any]] = []
        if prev_row is None:
            return snapshot, created_events

        old_page_count = int(prev_row["page_count"])
        old_levels: dict[str, int] = json.loads(prev_row["levels_json"])
        prev_snap = _row_to_snapshot(prev_row)
        old_counters: dict[str, int] = prev_snap["counters"] if prev_snap else {}

        cart_rows = conn.execute(
            "SELECT channel, name, unit_price FROM cartridge_config ORDER BY sort_order ASC"
        ).fetchall()
        cart_cfg = {row["channel"]: row for row in cart_rows}

        today_str = date.today().isoformat()
        drops: dict[str, int] = {}
        total_drop_pct = 0
        depletion_ink_cost = 0.0
        swapped_channels: list[str] = []
        new_tank_prime_drops: dict[str, int] = {}
        abandoned_ink_pct = 0
        prev_absorber = prev_row["absorber_level"]
        absorber_delta = (
            int(prev_absorber) - int(absorber_level)
            if prev_absorber is not None and absorber_level is not None
            else None
        )

        for ch_meta in CHANNELS:
            ch = str(ch_meta["channel"])
            old_lvl = old_levels.get(ch)
            new_lvl = new_levels.get(ch)
            if old_lvl is None or new_lvl is None:
                continue

            cfg = cart_cfg.get(ch)
            unit_price = float(cfg["unit_price"]) if cfg else DEFAULT_INK_PRICE
            ch_name = str(cfg["name"]) if cfg else str(ch_meta["name"])

            if new_lvl - old_lvl >= 25:
                swapped_channels.append(ch)
                new_tank_prime_drops[ch] = max(0, 100 - new_lvl)
                abandoned_ink_pct += max(0, old_lvl)
                conn.execute(
                    "UPDATE cartridge_config SET last_changed = ? WHERE channel = ?",
                    (today_str, ch),
                )
                swap_event = _insert_event(
                    conn,
                    timestamp=timestamp,
                    event_type="cartridge_change",
                    summary=f"Replaced {ch} ({ch_name}) cartridge ({old_lvl}% -> {new_lvl}%)",
                    channel=ch,
                    ink_cost=unit_price,
                    total_cost=unit_price,
                    details={
                        "channel": ch,
                        "old_level": old_lvl,
                        "new_level": new_lvl,
                        "unit_price": unit_price,
                    },
                    snapshot_id=snapshot_id,
                )
                created_events.append(swap_event)
            elif old_lvl - new_lvl > 0:
                drop_pct = old_lvl - new_lvl
                drops[ch] = drop_pct
                total_drop_pct += drop_pct
                depletion_ink_cost += (drop_pct / 100.0) * unit_price

        pages_delta = new_page_count - old_page_count
        if pages_delta > 0:
            color_large_delta = _counter_delta(old_counters, new_counters, "color_large_pages")
            color_small_delta = _counter_delta(old_counters, new_counters, "color_small_pages")
            bw_large_delta = _counter_delta(old_counters, new_counters, "bw_large_pages")
            bw_small_delta = _counter_delta(old_counters, new_counters, "bw_small_pages")

            color_delta = color_large_delta + color_small_delta
            bw_delta = bw_large_delta + bw_small_delta

            large_delta = (
                _counter_delta(old_counters, new_counters, "large_pages")
                if ("large_pages" in old_counters and "large_pages" in new_counters)
                else (color_large_delta + bw_large_delta)
            )
            small_delta = (
                _counter_delta(old_counters, new_counters, "small_pages")
                if ("small_pages" in old_counters and "small_pages" in new_counters)
                else (color_small_delta + bw_small_delta)
            )

            print_summary = _format_print_summary(
                pages_delta=pages_delta,
                new_page_count=new_page_count,
                large_delta=large_delta,
                small_delta=small_delta,
                color_delta=color_delta,
                bw_delta=bw_delta,
            )
            print_details = {
                "old_page_count": old_page_count,
                "new_page_count": new_page_count,
                "channel_drops_pct": drops,
                "large_delta": large_delta,
                "small_delta": small_delta,
                "color_delta": color_delta,
                "bw_delta": bw_delta,
            }

            # Link any unlinked Canon PPL prints covered by this SNMP page_count jump
            # so delayed printer polls don't double-count prints.
            unlinked_ppl_rows = conn.execute(
                """
                SELECT id, sheets, pages_delta FROM events
                WHERE event_type = 'print'
                  AND snapshot_id IS NULL
                  AND json_extract(details_json, '$.source') = 'ppl'
                ORDER BY id ASC
                """
            ).fetchall()
            covered_pages = 0
            linked_ppl_ids: list[int] = []
            for ppl_row in unlinked_ppl_rows:
                ppl_pages = max(1, int(ppl_row["sheets"] or ppl_row["pages_delta"] or 1))
                if covered_pages + ppl_pages <= pages_delta:
                    covered_pages += ppl_pages
                    linked_ppl_ids.append(int(ppl_row["id"]))
                if covered_pages >= pages_delta:
                    break

            for ppl_id in linked_ppl_ids:
                conn.execute(
                    "UPDATE events SET snapshot_id = ? WHERE id = ?",
                    (snapshot_id, ppl_id),
                )

            remaining_pages = max(0, pages_delta - covered_pages)
            if covered_pages > 0 and remaining_pages == 0:
                if total_drop_pct > 0:
                    plural = "s" if covered_pages != 1 else ""
                    sync_event = _insert_event(
                        conn,
                        timestamp=timestamp,
                        event_type="print_sync",
                        summary=f"Print sync: ink usage for {covered_pages} recent print{plural}",
                        pages_delta=0,
                        sheets=0,
                        ink_delta_pct=float(total_drop_pct),
                        ink_cost=depletion_ink_cost,
                        total_cost=depletion_ink_cost,
                        details={**print_details, "linked_ppl_ids": linked_ppl_ids},
                        snapshot_id=snapshot_id,
                    )
                    created_events.append(sync_event)
            else:
                effective_pages = remaining_pages if covered_pages > 0 else pages_delta
                if covered_pages > 0:
                    print_summary = _format_print_summary(
                        pages_delta=effective_pages,
                        new_page_count=new_page_count,
                        large_delta=large_delta,
                        small_delta=small_delta,
                        color_delta=color_delta,
                        bw_delta=bw_delta,
                    )
                print_event = _insert_event(
                    conn,
                    timestamp=timestamp,
                    event_type="print",
                    summary=print_summary,
                    pages_delta=effective_pages,
                    sheets=effective_pages,
                    ink_delta_pct=float(total_drop_pct),
                    ink_cost=depletion_ink_cost,
                    total_cost=depletion_ink_cost,
                    details=print_details,
                    snapshot_id=snapshot_id,
                )
                created_events.append(print_event)
        elif new_page_count == old_page_count and total_drop_pct > 0:
            maint_details: dict[str, Any] = {
                "page_count": new_page_count,
                "channel_drops_pct": drops,
                "trigger": "cartridge_swap" if swapped_channels else "idle_or_manual",
            }
            if absorber_delta is not None:
                maint_details["absorber_delta"] = absorber_delta
            if swapped_channels:
                new_prime_total = sum(new_tank_prime_drops.values())
                maint_details.update(
                    {
                        "tanks_swapped": swapped_channels,
                        "new_tank_prime_drops_pct": new_tank_prime_drops,
                        "new_tank_prime_drop_pct": new_prime_total,
                        "total_flush_pct": total_drop_pct + new_prime_total,
                        "abandoned_ink_pct": abandoned_ink_pct,
                    }
                )
            maint_event = _insert_event(
                conn,
                timestamp=timestamp,
                event_type="maintenance",
                summary=f"Cleaning cycle (-{total_drop_pct}% ink across {len(drops)} channel{'s' if len(drops) != 1 else ''})",
                pages_delta=0,
                ink_delta_pct=float(total_drop_pct),
                ink_cost=depletion_ink_cost,
                total_cost=depletion_ink_cost,
                details=maint_details,
                snapshot_id=snapshot_id,
            )
            created_events.append(maint_event)

        return snapshot, created_events


def _append_date_filters(
    clauses: list[str],
    params: list[Any],
    start_date: str | None,
    end_date: str | None,
) -> None:
    if start_date and start_date.strip():
        clauses.append("substr(timestamp, 1, 10) >= ?")
        params.append(start_date.strip()[:10])
    if end_date and end_date.strip():
        clauses.append("substr(timestamp, 1, 10) <= ?")
        params.append(end_date.strip()[:10])


def list_events(
    event_type: str | None = None,
    channel: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    limit: int = 200,
    db_path: Path | str = DB_PATH,
) -> list[dict[str, Any]]:
    """Return events ordered newest-first, optionally filtered by type, channel, and/or date range."""
    safe_limit = max(1, min(int(limit), 2000))
    clauses: list[str] = []
    params: list[Any] = []
    if event_type and event_type != "all":
        clauses.append("event_type = ?")
        params.append(event_type)
    if channel:
        clauses.append("channel = ?")
        params.append(channel.strip().upper())
    _append_date_filters(clauses, params, start_date, end_date)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(safe_limit)
    with _connect(db_path) as conn:
        rows = conn.execute(
            f"SELECT * FROM events {where} ORDER BY timestamp DESC, id DESC LIMIT ?",
            tuple(params),
        ).fetchall()
        return [_row_to_event(r) for r in rows]


def log_manual_print(
    summary: str,
    paper_id: int | None = None,
    sheets: int = 1,
    notes: str = "",
    date_str: str | None = None,
    db_path: Path | str = DB_PATH,
) -> dict[str, Any]:
    """Log a manual print event with paper and sheet cost."""
    clean_summary = (summary or "").strip() or "Manual print job"
    sheet_count = max(1, int(sheets))
    today_iso = date.today().isoformat()
    clean_date = date_str.strip()[:10] if date_str and date_str.strip() else ""
    ts = f"{clean_date}T12:00:00" if clean_date and clean_date != today_iso else _now_iso()
    with _connect(db_path) as conn:
        paper_label: str | None = None
        paper_cost = 0.0
        resolved_paper_id: int | None = None

        if paper_id is not None:
            paper = conn.execute(
                "SELECT * FROM paper_catalog WHERE id = ?", (int(paper_id),)
            ).fetchone()
            if paper is None:
                raise ValueError(f"Paper id {paper_id} not found")
            resolved_paper_id = int(paper["id"])
            paper_label = f"{paper['paper_type']} ({paper['paper_size']})"
            paper_cost = float(paper["price_per_sheet"]) * sheet_count

        details: dict[str, Any] = {"manual": True, "sheets": sheet_count}
        if clean_date:
            details["date"] = clean_date

        return _insert_event(
            conn,
            timestamp=ts,
            event_type="print",
            summary=clean_summary,
            pages_delta=sheet_count,
            sheets=sheet_count,
            paper_id=resolved_paper_id,
            paper_label=paper_label,
            ink_cost=0.0,
            paper_cost=paper_cost,
            total_cost=paper_cost,
            notes=(notes or "").strip(),
            details=details,
        )


def log_nozzle_check(
    date_str: str | None = None,
    notes: str = "",
    db_path: Path | str = DB_PATH,
) -> dict[str, Any]:
    """Log a manual Nozzle Check maintenance event with zero cost."""
    clean_date = date_str.strip() if date_str else ""
    if clean_date:
        try:
            parsed = date.fromisoformat(clean_date[:10])
        except ValueError as exc:
            raise ValueError("Invalid date format (expected YYYY-MM-DD)") from exc
        timestamp = _now_iso() if parsed == date.today() else f"{parsed.isoformat()}T12:00:00"
    else:
        timestamp = _now_iso()

    with _connect(db_path) as conn:
        return _insert_event(
            conn,
            timestamp=timestamp,
            event_type="maintenance",
            summary="Nozzle Check",
            ink_delta_pct=0.0,
            ink_cost=0.0,
            paper_cost=0.0,
            total_cost=0.0,
            notes=(notes or "").strip(),
            details={"source": "manual", "nozzle_check": True},
        )


def _get_custom_default_prices(conn: sqlite3.Connection) -> dict[str, float]:
    prices: dict[str, float] = {"4x6": 1.00, "A4": 3.00, "A3": 5.00, "A3+": 6.00}
    rows = conn.execute(
        """
        SELECT paper_size, price_per_sheet
        FROM paper_catalog
        WHERE LOWER(paper_type) = LOWER('Custom Paper (Default)')
        """
    ).fetchall()
    for r in rows:
        prices[str(r["paper_size"])] = float(r["price_per_sheet"])
    return prices


def log_ppl_print(
    ppl_job: dict[str, Any],
    db_path: Path | str = DB_PATH,
) -> dict[str, Any] | None:
    """Import a parsed Canon PPL print history job if not already logged."""
    file_name = str(ppl_job.get("file_name") or "").strip()
    media_type = str(ppl_job.get("media_type") or "").strip()
    paper_size = str(ppl_job.get("paper_size") or "").strip()
    serial_no = str(ppl_job.get("serial_no") or "").strip()
    quality = str(ppl_job.get("quality") or "").strip()
    borderless = bool(ppl_job.get("borderless", False))
    sheets = max(1, int(ppl_job.get("sheets") or 1))
    timestamp = str(ppl_job.get("timestamp") or _now_iso()).strip()

    with _connect(db_path) as conn:
        if file_name:
            dup = conn.execute(
                """
                SELECT 1 FROM events
                WHERE event_type = 'print'
                  AND json_extract(details_json, '$.ppl_file') = ?
                LIMIT 1
                """,
                (file_name,),
            ).fetchone()
            if dup is not None:
                return None

        paper = None
        if media_type and paper_size:
            paper = conn.execute(
                """
                SELECT * FROM paper_catalog
                WHERE LOWER(paper_type) = LOWER(?) AND LOWER(paper_size) = LOWER(?)
                LIMIT 1
                """,
                (media_type, paper_size),
            ).fetchone()
        if paper is None and media_type and paper_size:
            # Auto-register newly encountered PPL paper profile inheriting Custom Paper (Default) prices
            custom_defaults = _get_custom_default_prices(conn)
            default_price = custom_defaults.get(
                paper_size,
                custom_defaults.get("A4", 3.00),
            )
            w, h = PAPER_SIZE_DIMS.get(paper_size, (0.0, 0.0))
            inferred_class = (
                "plain"
                if "plain" in media_type.lower()
                else ("glossy_luster" if any(k in media_type.lower() for k in ("gloss", "luster", "satin", "baryta", "platinum", "pearl", "platine")) else "matte_fine_art")
            )
            # Seed standard sizes for the newly discovered profile so Settings stays consistent
            sizes_to_seed = list(PAPER_SIZE_DIMS.keys())
            if paper_size not in sizes_to_seed:
                sizes_to_seed.append(paper_size)
            for sz in sizes_to_seed:
                sw, sh = PAPER_SIZE_DIMS.get(sz, (w, h))
                sprice = custom_defaults.get(sz, default_price)
                exists_sz = conn.execute(
                    "SELECT 1 FROM paper_catalog WHERE LOWER(paper_type) = LOWER(?) AND LOWER(paper_size) = LOWER(?) LIMIT 1",
                    (media_type, sz),
                ).fetchone()
                if exists_sz is None:
                    conn.execute(
                        """
                        INSERT INTO paper_catalog
                            (paper_type, paper_size, width_mm, height_mm, paper_class, price_per_sheet)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (media_type, sz, sw, sh, inferred_class, sprice),
                    )
            paper = conn.execute(
                """
                SELECT * FROM paper_catalog
                WHERE LOWER(paper_type) = LOWER(?) AND LOWER(paper_size) = LOWER(?)
                LIMIT 1
                """,
                (media_type, paper_size),
            ).fetchone()
        if paper is None and paper_size:
            paper = conn.execute(
                """
                SELECT * FROM paper_catalog
                WHERE LOWER(paper_type) = LOWER('Custom Paper (Default)')
                  AND LOWER(paper_size) = LOWER(?)
                LIMIT 1
                """,
                (paper_size,),
            ).fetchone()

        if paper is not None:
            paper_id: int | None = int(paper["id"])
            matched_paper_type: str | None = str(paper["paper_type"])
            paper_label = f"{paper['paper_type']} ({paper['paper_size']})"
            paper_cost = float(paper["price_per_sheet"]) * sheets
        else:
            paper_id = None
            matched_paper_type = None
            paper_label = f"{media_type} ({paper_size})" if media_type and paper_size else (media_type or paper_size or None)
            paper_cost = 0.0

        summary_media = media_type or matched_paper_type or "Unknown Paper"
        summary = f"PPL Print: {summary_media} ({paper_size})" if paper_size else f"PPL Print: {summary_media}"

        note_parts: list[str] = []
        if quality:
            note_parts.append(quality)
        if borderless:
            note_parts.append("Borderless")
        notes = " · ".join(note_parts)

        details = {
            "source": "ppl",
            "ppl_file": file_name,
            "serial_no": serial_no,
            "media_type": media_type,
            "paper_size": paper_size,
            "paper_type": matched_paper_type,
            "quality": quality,
            "borderless": borderless,
        }

        return _insert_event(
            conn,
            timestamp=timestamp,
            event_type="print",
            summary=summary,
            pages_delta=sheets,
            sheets=sheets,
            paper_id=paper_id,
            paper_label=paper_label,
            ink_cost=0.0,
            paper_cost=paper_cost,
            total_cost=paper_cost,
            notes=notes,
            details=details,
        )


def _sync_cartridge_from_latest_event(conn: sqlite3.Connection, channel: str) -> None:
    """Keep cartridge_config.last_changed and unit_price aligned with the newest cartridge_change event."""
    latest = conn.execute(
        """
        SELECT timestamp, ink_cost
        FROM events
        WHERE event_type = 'cartridge_change' AND channel = ?
        ORDER BY timestamp DESC, id DESC
        LIMIT 1
        """,
        (channel,),
    ).fetchone()
    if latest is not None:
        latest_date = str(latest["timestamp"])[:10]
        conn.execute(
            "UPDATE cartridge_config SET last_changed = ?, unit_price = ? WHERE channel = ?",
            (latest_date, float(latest["ink_cost"]), channel),
        )


def log_manual_cartridge_change(
    channel: str,
    date_str: str,
    unit_price: float | None = None,
    note: str = "",
    db_path: Path | str = DB_PATH,
) -> dict[str, Any]:
    """Log a manual cartridge replacement; updates active tank price if supplied without altering older events."""
    clean_channel = (channel or "").strip().upper()
    today_iso = date.today().isoformat()
    clean_date = (date_str or "").strip() or today_iso
    clean_note = (note or "").strip()
    ts = _now_iso() if clean_date == today_iso else f"{clean_date}T12:00:00"

    with _connect(db_path) as conn:
        cfg = conn.execute(
            "SELECT * FROM cartridge_config WHERE channel = ?", (clean_channel,)
        ).fetchone()
        if cfg is None:
            raise ValueError(f"Unknown cartridge channel: {channel}")

        resolved_price = float(unit_price) if unit_price is not None else float(cfg["unit_price"])

        summary = f"Replaced {clean_channel} ({cfg['name']}) cartridge on {clean_date}"
        if clean_note:
            summary = f"{summary} — {clean_note}"

        event = _insert_event(
            conn,
            timestamp=ts,
            event_type="cartridge_change",
            summary=summary,
            channel=clean_channel,
            ink_cost=resolved_price,
            total_cost=resolved_price,
            notes=clean_note,
            details={
                "manual": True,
                "channel": clean_channel,
                "date": clean_date,
                "unit_price": resolved_price,
                "note": clean_note,
            },
        )
        _sync_cartridge_from_latest_event(conn, clean_channel)
        return event


def update_event(
    event_id: int,
    paper_id: int | None = None,
    summary: str | None = None,
    sheets: int | None = None,
    ink_cost: float | None = None,
    date_str: str | None = None,
    notes: str | None = None,
    update_active_tank_price: bool = True,
    db_path: Path | str = DB_PATH,
) -> dict[str, Any]:
    """Update an event's summary, date, notes, paper/sheets, or ink_cost without mutating older events."""
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM events WHERE id = ?", (int(event_id),)
        ).fetchone()
        if row is None:
            raise ValueError(f"Event {event_id} not found")

        new_summary = row["summary"] if summary is None else (summary.strip() or row["summary"])
        new_sheets = int(row["sheets"]) if sheets is None else max(0, int(sheets))
        new_paper_id = row["paper_id"]
        new_paper_label = row["paper_label"]
        new_paper_cost = float(row["paper_cost"])
        new_ink_cost = float(row["ink_cost"]) if ink_cost is None else float(ink_cost)
        new_notes = row["notes"] if notes is None else notes.strip()
        new_timestamp = row["timestamp"]
        if date_str is not None and date_str.strip():
            clean_date = date_str.strip()[:10]
            existing_time = str(row["timestamp"])[10:] if len(str(row["timestamp"])) > 10 else "T12:00:00"
            new_timestamp = f"{clean_date}{existing_time}"

        if paper_id is not None:
            if int(paper_id) <= 0:
                new_paper_id = None
                new_paper_label = None
                new_paper_cost = 0.0
            else:
                paper = conn.execute(
                    "SELECT * FROM paper_catalog WHERE id = ?", (int(paper_id),)
                ).fetchone()
                if paper is None:
                    raise ValueError(f"Paper id {paper_id} not found")
                new_paper_id = int(paper["id"])
                new_paper_label = f"{paper['paper_type']} ({paper['paper_size']})"
                effective_sheets = new_sheets if new_sheets > 0 else max(1, int(row["pages_delta"] or 1))
                new_sheets = effective_sheets
                new_paper_cost = float(paper["price_per_sheet"]) * effective_sheets
        elif sheets is not None and new_paper_id is not None:
            paper = conn.execute(
                "SELECT price_per_sheet FROM paper_catalog WHERE id = ?",
                (new_paper_id,),
            ).fetchone()
            if paper is not None:
                new_paper_cost = float(paper["price_per_sheet"]) * new_sheets

        new_total_cost = round(new_ink_cost + new_paper_cost, 4)

        conn.execute(
            """
            UPDATE events
            SET timestamp = ?, summary = ?, sheets = ?, paper_id = ?, paper_label = ?,
                ink_cost = ?, paper_cost = ?, total_cost = ?, notes = ?
            WHERE id = ?
            """,
            (
                new_timestamp,
                new_summary,
                new_sheets,
                new_paper_id,
                new_paper_label,
                round(new_ink_cost, 4),
                round(new_paper_cost, 4),
                new_total_cost,
                new_notes,
                int(event_id),
            ),
        )

        # Keep cartridge_config aligned with latest cartridge_change event when date or price changes
        if (
            update_active_tank_price
            and row["event_type"] == "cartridge_change"
            and row["channel"]
            and (ink_cost is not None or (date_str is not None and date_str.strip()))
        ):
            _sync_cartridge_from_latest_event(conn, str(row["channel"]))

        updated = conn.execute(
            "SELECT * FROM events WHERE id = ?", (int(event_id),)
        ).fetchone()
        return _row_to_event(updated)


def delete_event(event_id: int, db_path: Path | str = DB_PATH) -> None:
    """Delete an event by id and re-sync cartridge_config if it was a cartridge_change."""
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT event_type, channel FROM events WHERE id = ?", (int(event_id),)
        ).fetchone()
        if row is None:
            raise ValueError(f"Event {event_id} not found")
        conn.execute("DELETE FROM events WHERE id = ?", (int(event_id),))
        if row["event_type"] == "cartridge_change" and row["channel"]:
            _sync_cartridge_from_latest_event(conn, str(row["channel"]))


def update_settings(
    printer_ip: str | None = None,
    currency: str | None = None,
    default_ink_price: float | None = None,
    apply_default_to_all: bool = False,
    tracking_started_at: str | None = None,
    idle_reminder_enabled: bool | None = None,
    idle_reminder_days: int | None = None,
    locale: str | None = None,
    db_path: Path | str = DB_PATH,
) -> dict[str, Any]:
    """Update application settings and optionally apply default ink price to all tanks."""
    with _connect(db_path) as conn:
        if printer_ip is not None and printer_ip.strip():
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES ('printer_ip', ?)",
                (printer_ip.strip(),),
            )
        if currency is not None and currency.strip():
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES ('currency', ?)",
                (currency.strip(),),
            )
        if default_ink_price is not None:
            price_val = float(default_ink_price)
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES ('default_ink_price', ?)",
                (f"{price_val:.4f}".rstrip("0").rstrip(".") or "0",),
            )
        if tracking_started_at is not None and tracking_started_at.strip():
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES ('tracking_started_at', ?)",
                (tracking_started_at.strip()[:10],),
            )
        if idle_reminder_enabled is not None:
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES ('idle_reminder_enabled', ?)",
                ("true" if idle_reminder_enabled else "false",),
            )
        if idle_reminder_days is not None:
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES ('idle_reminder_days', ?)",
                (str(_clamp_idle_days(idle_reminder_days)),),
            )
        if locale is not None and locale.strip():
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES ('locale', ?)",
                (locale.strip()[:24],),
            )
        if apply_default_to_all:
            if default_ink_price is not None:
                target_price = float(default_ink_price)
            else:
                target_price = _get_settings_dict(conn)["default_ink_price"]
            conn.execute("UPDATE cartridge_config SET unit_price = ?", (target_price,))

        return _get_settings_dict(conn)


def update_cartridges(
    items: list[dict[str, Any]],
    db_path: Path | str = DB_PATH,
) -> list[dict[str, Any]]:
    """Update unit_price and/or last_changed for specific channels without altering historical events."""
    with _connect(db_path) as conn:
        for item in items:
            ch = str(item.get("channel", "")).strip().upper()
            if not ch:
                continue
            exists = conn.execute(
                "SELECT channel FROM cartridge_config WHERE channel = ?", (ch,)
            ).fetchone()
            if exists is None:
                raise ValueError(f"Unknown cartridge channel: {ch}")

            if item.get("unit_price") is not None:
                conn.execute(
                    "UPDATE cartridge_config SET unit_price = ? WHERE channel = ?",
                    (float(item["unit_price"]), ch),
                )
            if "last_changed" in item:
                val = item["last_changed"]
                clean_date = str(val).strip() if val else None
                conn.execute(
                    "UPDATE cartridge_config SET last_changed = ? WHERE channel = ?",
                    (clean_date, ch),
                )

        snap_row = conn.execute(
            "SELECT levels_json FROM snapshots ORDER BY id DESC LIMIT 1"
        ).fetchone()
        latest_levels = json.loads(snap_row["levels_json"]) if snap_row else None
        return _get_cartridges_list(conn, latest_levels)


def upsert_paper(
    data: dict[str, Any],
    paper_id: int | None = None,
    db_path: Path | str = DB_PATH,
) -> dict[str, Any]:
    """Insert a new paper entry or update an existing one by id."""
    fields = (
        str(data["paper_type"]).strip(),
        str(data["paper_size"]).strip(),
        float(data["width_mm"]),
        float(data["height_mm"]),
        str(data.get("paper_class") or "glossy_luster").strip(),
        float(data["price_per_sheet"]),
    )
    with _connect(db_path) as conn:
        if paper_id is None:
            cur = conn.execute(
                """
                INSERT INTO paper_catalog
                    (paper_type, paper_size, width_mm, height_mm, paper_class, price_per_sheet)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                fields,
            )
            target_id = int(cur.lastrowid)
        else:
            target_id = int(paper_id)
            cur = conn.execute(
                """
                UPDATE paper_catalog
                SET paper_type = ?, paper_size = ?, width_mm = ?, height_mm = ?,
                    paper_class = ?, price_per_sheet = ?
                WHERE id = ?
                """,
                (*fields, target_id),
            )
            if cur.rowcount == 0:
                raise ValueError(f"Paper id {paper_id} not found")

        row = conn.execute(
            "SELECT * FROM paper_catalog WHERE id = ?", (target_id,)
        ).fetchone()
        return _row_to_paper(row)


def delete_paper(paper_id: int, db_path: Path | str = DB_PATH) -> bool:
    """Delete a paper catalog entry by id."""
    with _connect(db_path) as conn:
        cur = conn.execute(
            "DELETE FROM paper_catalog WHERE id = ?", (int(paper_id),)
        )
        if cur.rowcount == 0:
            raise ValueError(f"Paper id {paper_id} not found")
        return True


def sync_media_profiles(
    profiles: list[dict[str, object]] | None = None,
    db_path: Path | str = DB_PATH,
) -> dict[str, Any]:
    """Add newly discovered Canon Media Configuration Tool profiles to paper_catalog (additive only)."""
    discovered_profiles = (
        discover_canon_media_profiles() if profiles is None else profiles
    )
    if not discovered_profiles:
        return {"discovered": 0, "added_papers": [], "added_count": 0}

    custom_prices: dict[str, float] = {
        "4x6": 1.00,
        "A4": 3.00,
        "A3": 5.00,
        "A3+": 6.00,
    }
    canon_prices: dict[str, float] = {
        "4x6": 0.50,
        "A4": 2.50,
        "A3": 3.00,
        "A3+": 4.00,
    }
    plain_prices: dict[str, float] = {
        "A4": 0.02,
        "A3": 0.05,
    }

    added_papers: list[str] = []

    with _connect(db_path) as conn:
        default_rows = conn.execute(
            """
            SELECT paper_size, price_per_sheet
            FROM paper_catalog
            WHERE LOWER(paper_type) = LOWER('Custom Paper (Default)')
            """
        ).fetchall()
        for r in default_rows:
            size = str(r["paper_size"])
            if size in PAPER_SIZE_DIMS:
                custom_prices[size] = float(r["price_per_sheet"])

        for prof in discovered_profiles:
            paper_type = str(prof.get("paper_type") or "").strip()
            if not paper_type:
                continue

            exists = conn.execute(
                "SELECT 1 FROM paper_catalog WHERE LOWER(paper_type) = LOWER(?) LIMIT 1",
                (paper_type,),
            ).fetchone()
            if exists is not None:
                continue

            paper_class = str(prof.get("paper_class") or "glossy_luster").strip()
            is_custom = bool(prof.get("is_custom", False))

            if paper_class == "plain":
                size_prices = plain_prices
            elif is_custom:
                size_prices = custom_prices
            else:
                size_prices = canon_prices

            for size, price in size_prices.items():
                dims = PAPER_SIZE_DIMS.get(size)
                if dims is None:
                    continue
                width_mm, height_mm = dims
                conn.execute(
                    """
                    INSERT INTO paper_catalog
                        (paper_type, paper_size, width_mm, height_mm, paper_class, price_per_sheet)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        paper_type,
                        size,
                        width_mm,
                        height_mm,
                        paper_class,
                        float(price),
                    ),
                )

            added_papers.append(paper_type)

    return {
        "discovered": len(discovered_profiles),
        "added_papers": added_papers,
        "added_count": len(added_papers),
    }


def export_events_csv(
    start_date: str | None = None,
    end_date: str | None = None,
    db_path: Path | str = DB_PATH,
) -> str:
    """Export tracked events (optionally filtered by date range) as a CSV string."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "id",
            "timestamp",
            "event_type",
            "summary",
            "channel",
            "pages_delta",
            "sheets",
            "paper_label",
            "ink_delta_pct",
            "ink_cost",
            "paper_cost",
            "total_cost",
            "notes",
        ]
    )
    clauses: list[str] = []
    params: list[Any] = []
    _append_date_filters(clauses, params, start_date, end_date)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with _connect(db_path) as conn:
        rows = conn.execute(
            f"SELECT * FROM events {where} ORDER BY timestamp DESC, id DESC",
            tuple(params),
        ).fetchall()
        for row in rows:
            writer.writerow(
                [
                    row["id"],
                    row["timestamp"],
                    row["event_type"],
                    row["summary"],
                    row["channel"] or "",
                    row["pages_delta"],
                    row["sheets"],
                    row["paper_label"] or "",
                    row["ink_delta_pct"],
                    row["ink_cost"],
                    row["paper_cost"],
                    row["total_cost"],
                    row["notes"],
                ]
            )
    return buf.getvalue()
