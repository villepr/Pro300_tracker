"""FastAPI REST API and static frontend server for the Canon PRO-300 Tracker."""

from __future__ import annotations

from contextlib import asynccontextmanager
import ctypes
from pathlib import Path
import threading
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .background import BackgroundMonitor
from .config import DATA_DIR, DB_PATH, STATIC_DIR
from .media_profiles import _default_media_tool_root
from .database import (
    delete_event,
    delete_paper,
    export_events_csv,
    get_full_state,
    get_swap_advisor,
    init_db,
    list_events,
    log_manual_cartridge_change,
    log_manual_print,
    log_nozzle_check,
    record_snapshot,
    sync_media_profiles,
    update_cartridges,
    update_event,
    update_settings,
    upsert_paper,
)
from .notifications import IDLE_REMINDER_TAG, clear_windows_toast, notify_user
from .ppl_watcher import default_ppl_history_dir, sync_new_ppl_prints
from .snmp_client import discover_pro300, poll_pro300


def _get_process_memory_mb() -> float | None:
    """Return current process WorkingSet RAM in MB on Windows via psapi (stdlib ctypes)."""
    try:
        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_uint32),
                ("PageFaultCount", ctypes.c_uint32),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
        psapi.GetProcessMemoryInfo.restype = ctypes.c_int
        hproc = k32.GetCurrentProcess()
        if psapi.GetProcessMemoryInfo(hproc, ctypes.byref(counters), counters.cb):
            return round(counters.WorkingSetSize / (1024 * 1024), 1)
    except Exception:
        pass
    return None


class PollRequest(BaseModel):
    ip: str | None = None


class ManualPrintRequest(BaseModel):
    summary: str = ""
    paper_id: int | None = None
    sheets: int = Field(default=1, ge=1)
    notes: str = ""
    date: str | None = None


class ManualCartridgeChangeRequest(BaseModel):
    channel: str
    date: str | None = None
    date_str: str | None = None
    unit_price: float | None = Field(default=None, ge=0)
    note: str = ""


class NozzleCheckRequest(BaseModel):
    date: str | None = None
    notes: str = ""


def _clear_idle_toast_if_live_db(target_db_path: Path | str) -> None:
    """Clear the Windows idle reminder toast in the background when mutating the live DB."""
    try:
        if Path(target_db_path).resolve() != DB_PATH.resolve():
            return
    except OSError:
        return

    def _worker() -> None:
        try:
            clear_windows_toast(IDLE_REMINDER_TAG)
        except Exception:
            pass

    threading.Thread(
        target=_worker,
        name="ClearIdleToast",
        daemon=True,
    ).start()


class UpdateEventRequest(BaseModel):
    paper_id: int | None = None
    summary: str | None = None
    sheets: int | None = Field(default=None, ge=0)
    ink_cost: float | None = Field(default=None, ge=0)
    date: str | None = None
    notes: str | None = None
    update_active_tank_price: bool = True


class UpdateSettingsRequest(BaseModel):
    printer_ip: str | None = None
    currency: str | None = None
    default_ink_price: float | None = Field(default=None, ge=0)
    apply_default_to_all: bool = False
    tracking_started_at: str | None = None
    idle_reminder_enabled: bool | None = None
    idle_reminder_days: int | None = Field(default=None, ge=1, le=60)
    locale: str | None = None


class PPLSyncRequest(BaseModel):
    since: str | None = None
    serial_no: str | None = None
    import_all: bool = False


class CartridgeUpdateItem(BaseModel):
    channel: str
    unit_price: float | None = Field(default=None, ge=0)
    last_changed: str | None = None


class UpdateCartridgesRequest(BaseModel):
    cartridges: list[CartridgeUpdateItem] | None = None
    items: list[CartridgeUpdateItem] | None = None


class PaperRequest(BaseModel):
    paper_type: str
    paper_size: str
    width_mm: float = Field(default=0.0, ge=0)
    height_mm: float = Field(default=0.0, ge=0)
    paper_class: str = "glossy_luster"
    price_per_sheet: float = Field(ge=0)


def create_app(db_path: Path | str = DB_PATH) -> FastAPI:
    """Create and configure the FastAPI application."""

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        init_db(db_path=db_path)
        try:
            sync_media_profiles(db_path=db_path)
        except Exception:
            pass
        yield

    app = FastAPI(title="Canon PRO-300 Ink & Cost Tracker", lifespan=lifespan)

    app.mount(
        "/static",
        StaticFiles(directory=str(STATIC_DIR), check_dir=False),
        name="static",
    )

    @app.get("/", include_in_schema=False)
    def serve_index():
        index_file = STATIC_DIR / "index.html"
        if not index_file.is_file():
            raise HTTPException(
                status_code=404,
                detail="Frontend index.html not found in pro300_tracker/static",
            )
        return FileResponse(index_file)

    @app.get("/favicon.ico", include_in_schema=False)
    def serve_favicon():
        icon_file = STATIC_DIR / "favicon.svg"
        if icon_file.is_file():
            return FileResponse(icon_file, media_type="image/svg+xml")
        return Response(status_code=204)

    @app.get("/api/state")
    def api_get_state() -> dict[str, Any]:
        return get_full_state(db_path=db_path)

    @app.get("/api/swap-advisor")
    def api_get_swap_advisor() -> dict[str, Any]:
        return get_swap_advisor(db_path=db_path)

    @app.get("/api/info")
    def api_get_info() -> dict[str, Any]:
        ppl_dir = default_ppl_history_dir()
        media_dir = _default_media_tool_root()
        return {
            "version": __version__,
            "release_date": __version__,
            "snmp_interval_minutes": int(BackgroundMonitor.SNMP_INTERVAL_SEC // 60),
            "ppl_interval_seconds": int(BackgroundMonitor.PPL_INTERVAL_SEC),
            "ppl_followup_delay_seconds": int(BackgroundMonitor.PPL_FOLLOWUP_SNMP_DELAY_SEC),
            "data_dir": str(DATA_DIR),
            "db_path": str(Path(db_path)),
            "ppl_history_dir": str(ppl_dir),
            "ppl_history_found": ppl_dir.is_dir(),
            "media_profiles_dir": str(media_dir),
            "media_profiles_found": media_dir.is_dir(),
            "memory_mb": _get_process_memory_mb(),
        }

    @app.post("/api/poll")
    def api_poll(payload: PollRequest | None = Body(default=None)) -> dict[str, Any]:
        state = get_full_state(db_path=db_path)
        explicit_ip = payload.ip.strip() if payload and payload.ip else ""
        target_ip = explicit_ip or (state["settings"]["printer_ip"] or "").strip()

        if not target_ip:
            found = discover_pro300()
            if not found:
                return {
                    "ok": False,
                    "error": "No printer IP configured and mDNS auto-discovery did not find a Canon PRO-300 on the local network.",
                }
            target_ip = found["ip"]
            update_settings(printer_ip=target_ip, db_path=db_path)

        try:
            poll_data = poll_pro300(target_ip)
        except RuntimeError as exc:
            # If using a saved IP and it timed out (e.g. DHCP lease changed), try mDNS re-discovery once.
            if not explicit_ip:
                found = discover_pro300()
                if found and found["ip"] != target_ip:
                    target_ip = found["ip"]
                    update_settings(printer_ip=target_ip, db_path=db_path)
                    try:
                        poll_data = poll_pro300(target_ip)
                    except RuntimeError as exc2:
                        return {"ok": False, "error": str(exc2)}
                else:
                    return {"ok": False, "error": str(exc)}
            else:
                return {"ok": False, "error": str(exc)}

        snapshot, events = record_snapshot(poll_data, source="snmp", db_path=db_path)
        try:
            sync_media_profiles(db_path=db_path)
        except Exception:
            pass
        return {
            "ok": True,
            "snapshot": snapshot,
            "new_events": events,
            "events": events,
            "state": get_full_state(db_path=db_path),
        }

    @app.post("/api/discover")
    def api_discover() -> dict[str, Any]:
        result = discover_pro300()
        if not result:
            return {"found": False, "ip": None, "model": None}
        return {"found": True, "ip": result["ip"], "model": result["model"]}

    @app.get("/api/events")
    def api_get_events(
        event_type: str | None = Query(default=None),
        channel: str | None = Query(default=None),
        start_date: str | None = Query(default=None),
        end_date: str | None = Query(default=None),
        limit: int = Query(default=200, ge=1, le=2000),
    ) -> dict[str, Any]:
        return {
            "events": list_events(
                event_type=event_type,
                channel=channel,
                start_date=start_date,
                end_date=end_date,
                limit=limit,
                db_path=db_path,
            )
        }

    @app.post("/api/events/manual-print")
    def api_manual_print(payload: ManualPrintRequest) -> dict[str, Any]:
        try:
            event = log_manual_print(
                summary=payload.summary,
                paper_id=payload.paper_id,
                sheets=payload.sheets,
                notes=payload.notes,
                date_str=payload.date,
                db_path=db_path,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        _clear_idle_toast_if_live_db(db_path)
        return {"event": event, "state": get_full_state(db_path=db_path)}

    @app.post("/api/events/nozzle-check")
    def api_nozzle_check(payload: NozzleCheckRequest | None = Body(default=None)) -> dict[str, Any]:
        try:
            event = log_nozzle_check(
                date_str=payload.date if payload else None,
                notes=payload.notes if payload else "",
                db_path=db_path,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        _clear_idle_toast_if_live_db(db_path)
        return {"event": event, "state": get_full_state(db_path=db_path)}

    @app.post("/api/events/cartridge-change")
    def api_cartridge_change(payload: ManualCartridgeChangeRequest) -> dict[str, Any]:
        date_str = payload.date or payload.date_str or ""
        try:
            event = log_manual_cartridge_change(
                channel=payload.channel,
                date_str=date_str,
                unit_price=payload.unit_price,
                note=payload.note,
                db_path=db_path,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        _clear_idle_toast_if_live_db(db_path)
        return {"event": event, "state": get_full_state(db_path=db_path)}

    @app.patch("/api/events/{event_id}")
    def api_update_event(event_id: int, payload: UpdateEventRequest) -> dict[str, Any]:
        try:
            event = update_event(
                event_id=event_id,
                paper_id=payload.paper_id,
                summary=payload.summary,
                sheets=payload.sheets,
                ink_cost=payload.ink_cost,
                date_str=payload.date,
                notes=payload.notes,
                update_active_tank_price=payload.update_active_tank_price,
                db_path=db_path,
            )
        except ValueError as exc:
            status = 404 if "not found" in str(exc).lower() else 400
            raise HTTPException(status_code=status, detail=str(exc)) from exc
        return {"event": event, "state": get_full_state(db_path=db_path)}

    @app.delete("/api/events/{event_id}")
    def api_delete_event(event_id: int) -> dict[str, Any]:
        try:
            delete_event(event_id=event_id, db_path=db_path)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"deleted": True, "state": get_full_state(db_path=db_path)}

    @app.put("/api/settings")
    def api_update_settings(payload: UpdateSettingsRequest) -> dict[str, Any]:
        settings = update_settings(
            printer_ip=payload.printer_ip,
            currency=payload.currency,
            default_ink_price=payload.default_ink_price,
            apply_default_to_all=payload.apply_default_to_all,
            tracking_started_at=payload.tracking_started_at,
            idle_reminder_enabled=payload.idle_reminder_enabled,
            idle_reminder_days=payload.idle_reminder_days,
            locale=payload.locale,
            db_path=db_path,
        )
        return {"settings": settings, "state": get_full_state(db_path=db_path)}

    @app.post("/api/notifications/test")
    def api_test_notification(request: Request) -> dict[str, Any]:
        launch_url = str(request.base_url).rstrip("/")
        state = get_full_state(db_path=db_path)
        idle_days = (state.get("idle_reminder") or {}).get("idle_days")
        message = (
            "Windows notifications are working! Idle print reminders will appear here "
            "and stay in Notification Center."
        )
        if idle_days is not None:
            day_word = "day" if idle_days == 1 else "days"
            message = f"{message} ({idle_days} {day_word} since last print.)"

        ok, method = notify_user(
            "Canon PRO-300 Tracker — Test Notification",
            message,
            launch_url=launch_url,
            tag="test-notification",
            scenario="default",
        )
        return {
            "ok": ok,
            "method": method,
            "error": None if ok else "Could not send a Windows notification.",
        }

    @app.post("/api/ppl/sync")
    def api_sync_ppl(payload: PPLSyncRequest | None = Body(default=None)) -> dict[str, Any]:
        if payload and payload.import_all:
            since_iso: str | None = None
        else:
            explicit_since = payload.since.strip() if payload and payload.since else ""
            since_iso = explicit_since or get_full_state(db_path=db_path)["settings"].get("tracking_started_at")

        serial_no = payload.serial_no if payload else None
        events = sync_new_ppl_prints(
            since_iso=since_iso,
            serial_no=serial_no,
            db_path=db_path,
        )
        return {
            "ok": True,
            "added_count": len(events),
            "events": events,
            "state": get_full_state(db_path=db_path),
        }

    @app.put("/api/cartridges")
    def api_update_cartridges(
        payload: UpdateCartridgesRequest | list[CartridgeUpdateItem],
    ) -> dict[str, Any]:
        if isinstance(payload, UpdateCartridgesRequest):
            raw_items = payload.cartridges if payload.cartridges is not None else (payload.items or [])
        else:
            raw_items = payload
        items = [item.model_dump(exclude_unset=True) for item in raw_items]
        try:
            cartridges = update_cartridges(items, db_path=db_path)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"cartridges": cartridges, "state": get_full_state(db_path=db_path)}

    @app.post("/api/papers")
    def api_create_paper(payload: PaperRequest) -> dict[str, Any]:
        paper = upsert_paper(payload.model_dump(), paper_id=None, db_path=db_path)
        return {"paper": paper, "state": get_full_state(db_path=db_path)}

    @app.put("/api/papers/{paper_id}")
    def api_update_paper(paper_id: int, payload: PaperRequest) -> dict[str, Any]:
        try:
            paper = upsert_paper(payload.model_dump(), paper_id=paper_id, db_path=db_path)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"paper": paper, "state": get_full_state(db_path=db_path)}

    @app.delete("/api/papers/{paper_id}")
    def api_delete_paper(paper_id: int) -> dict[str, Any]:
        try:
            delete_paper(paper_id=paper_id, db_path=db_path)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"deleted": True, "state": get_full_state(db_path=db_path)}

    @app.post("/api/papers/sync")
    def api_sync_papers() -> dict[str, Any]:
        result = sync_media_profiles(db_path=db_path)
        return {
            "ok": True,
            "discovered": result["discovered"],
            "added_papers": result["added_papers"],
            "added_count": result["added_count"],
            "state": get_full_state(db_path=db_path),
        }

    @app.get("/api/export/events.csv")
    def api_export_csv(
        start_date: str | None = Query(default=None),
        end_date: str | None = Query(default=None),
    ) -> Response:
        csv_text = export_events_csv(
            start_date=start_date,
            end_date=end_date,
            db_path=db_path,
        )
        return Response(
            content=csv_text,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="pro300_events.csv"'
            },
        )

    return app


app = create_app()
