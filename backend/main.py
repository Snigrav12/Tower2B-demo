import os
from datetime import date, datetime
from typing import List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from db import (
    get_conn, init_db, log_event, reset_db,
    STATUS_NOT_ASKED, STATUS_NEEDS_PRODUCTION, STATUS_AWAITING_DISPATCH,
    STATUS_AVAILABLE_AT_SITE, STATUS_ERECTED,
)
from algorithm import (
    get_confirmed_position, get_window, get_dispatch_queue, get_dispatch_backlog,
    get_production_backlog, split_window, compute_cast_by, backlog_counts,
)
from master_sequence import TOTAL_FLOORS, DAILY_CAPACITY

app = FastAPI(title="Tower 2B Live Production Control")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # pilot only -- lock this down before it leaves the laptop
    allow_methods=["*"],
    allow_headers=["*"],
)

# Production sees everything due today or overdue (cast_by_date <= today) --
# see production_queue() below. Nothing with a future cast-by date is shown.


@app.on_event("startup")
def _startup():
    init_db(first_active_floor=1)


def row_to_dict(row):
    return dict(row)


# ---------------------------------------------------------------- STATUS

@app.get("/api/status")
def status():
    conn = get_conn()
    cp = get_confirmed_position(conn)
    counts = backlog_counts(conn)  # true totals per status, uncapped -- for the dashboard
    total_erected = conn.execute(
        "SELECT COUNT(*) c FROM elements WHERE status = ?", (STATUS_ERECTED,)
    ).fetchone()["c"]
    total = conn.execute("SELECT COUNT(*) c FROM elements").fetchone()["c"]
    active_floors = [r["floor"] for r in conn.execute(
        "SELECT floor FROM screed_gate WHERE active = 1 ORDER BY floor"
    ).fetchall()]
    # Erection's actionable list stays strictly windowed (must stay in exact
    # position order); Dispatch's does not (see algorithm.get_dispatch_queue).
    erection_window = get_window(conn)
    ready_for_erection_now, _, _ = split_window(erection_window)
    dispatch_ready_now = get_dispatch_queue(conn)
    conn.close()
    return {
        "date": date.today().isoformat(),
        "confirmed_position": cp,
        "total_positions": total,
        "total_erected": total_erected,
        "percent_complete": round(100 * total_erected / total, 2) if total else 0,
        "active_floors": active_floors,
        "daily_capacity": DAILY_CAPACITY,
        "backlog_by_status": counts,
        "today_actionable": {
            "ready_for_erection_now": len(ready_for_erection_now),
            "ready_for_dispatch_now": len(dispatch_ready_now),
            "total_awaiting_dispatch": counts.get(STATUS_AWAITING_DISPATCH, 0),
            "total_awaiting_production": counts.get(STATUS_NOT_ASKED, 0) + counts.get(STATUS_NEEDS_PRODUCTION, 0),
        },
    }


@app.get("/api/log")
def recent_log(limit: int = 50):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM event_log ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    return [row_to_dict(r) for r in rows]


# ------------------------------------------------------------ ACTIVITY HISTORY
#
# event_log is already the system's append-only activity ledger -- every
# PRODUCED/DISPATCHED/ERECTED confirm INSERTs a row and nothing ever
# UPDATEs or DELETEs one, so history for a given element is naturally
# never overwritten by a later stage. These two endpoints just expose
# that existing table (joined against `elements` for element_id/floor/
# side context, via the `position` column already shared by both
# tables) -- no new tables, no duplicated element data.

_HISTORY_QUERY = """
    SELECT el.id, el.ts AS timestamp, el.action AS activity, el.activity_date AS date,
           el.position, e.element_id, e.floor, e.side, e.pour_label
    FROM event_log el
    JOIN elements e ON el.position = e.position
    WHERE el.action IN ('PRODUCED', 'DISPATCHED', 'ERECTED')
    ORDER BY el.position ASC, el.ts ASC, el.id ASC
"""


@app.get("/api/activity/history")
def activity_history():
    conn = get_conn()
    rows = conn.execute(_HISTORY_QUERY).fetchall()
    conn.close()
    return {"count": len(rows), "records": [row_to_dict(r) for r in rows]}


@app.get("/api/activity/export")
def activity_export():
    """
    Downloads the complete Produced/Dispatched/Erected history as a real
    .xlsx file, built directly from the same query as /api/activity/history
    -- not static or hardcoded data.
    """
    import io
    from openpyxl import Workbook
    from fastapi.responses import StreamingResponse

    conn = get_conn()
    rows = conn.execute(_HISTORY_QUERY).fetchall()
    conn.close()

    wb = Workbook()
    ws = wb.active
    ws.title = "Activity History"
    headers = ["Position", "Element", "Floor", "Side", "Pour", "Activity", "Date", "Timestamp"]
    ws.append(headers)
    for r in rows:
        ws.append([
            r["position"], r["element_id"], r["floor"], r["side"], r["pour_label"],
            r["activity"], r["date"] or "", r["timestamp"],
        ])
    for col_idx, header in enumerate(headers, start=1):
        ws.column_dimensions[ws.cell(row=1, column=col_idx).column_letter].width = max(12, len(header) + 4)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f"tower2b_activity_history_{date.today().isoformat()}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ----------------------------------------------------------------- SCREED

class ScreedConfirm(BaseModel):
    floor: int


@app.get("/api/screed")
def screed_status():
    conn = get_conn()
    rows = conn.execute("SELECT * FROM screed_gate ORDER BY floor").fetchall()
    conn.close()
    return [row_to_dict(r) for r in rows]


@app.post("/api/screed/confirm")
def confirm_screed(body: ScreedConfirm):
    conn = get_conn()
    row = conn.execute("SELECT * FROM screed_gate WHERE floor = ?", (body.floor,)).fetchone()
    if row is None:
        conn.close()
        raise HTTPException(404, f"Floor {body.floor} does not exist")
    if row["active"]:
        conn.close()
        return {"ok": True, "message": f"Floor {body.floor} was already active"}
    conn.execute(
        "UPDATE screed_gate SET active = 1, confirmed_date = ? WHERE floor = ?",
        (date.today().isoformat(), body.floor),
    )
    log_event(conn, "admin", "SCREED_CONFIRMED", detail=f"floor {body.floor}")
    conn.commit()
    conn.close()
    return {"ok": True, "message": f"Floor {body.floor} screed confirmed -- now active"}


@app.post("/api/screed/unconfirm")
def unconfirm_screed(body: ScreedConfirm):
    """
    Reverses a mistaken screed confirmation. Purely undoes visibility --
    it never touches element statuses, so nothing already reported against
    that floor is lost. Once the floor is genuinely ready, just confirm it
    again.
    """
    conn = get_conn()
    row = conn.execute("SELECT * FROM screed_gate WHERE floor = ?", (body.floor,)).fetchone()
    if row is None:
        conn.close()
        raise HTTPException(404, f"Floor {body.floor} does not exist")
    if not row["active"]:
        conn.close()
        return {"ok": True, "message": f"Floor {body.floor} was already inactive"}
    conn.execute(
        "UPDATE screed_gate SET active = 0, confirmed_date = NULL WHERE floor = ?",
        (body.floor,),
    )
    log_event(conn, "admin", "SCREED_UNCONFIRMED", detail=f"floor {body.floor}")
    conn.commit()
    conn.close()
    return {"ok": True, "message": f"Floor {body.floor} screed un-confirmed -- hidden from all teams again"}


class ResetBody(BaseModel):
    first_active_floor: int = 1
    confirm: bool = False


@app.post("/api/admin/reset")
def admin_reset(body: ResetBody):
    """
    DEMO / TESTING ONLY. Wipes all progress and reseeds a clean 7,544-position
    backbone with only `first_active_floor` active. Irreversible -- requires
    confirm=true so it can't be triggered by accident from a script or a
    stray request.
    """
    if not body.confirm:
        raise HTTPException(400, "Reset requires confirm=true -- this wipes all progress.")
    reset_db(first_active_floor=body.first_active_floor)
    return {"ok": True, "message": f"System reset. Floor {body.first_active_floor} active, all progress cleared."}


class CorrectionBody(BaseModel):
    position: int
    action: str  # "undo_erection" | "undo_dispatch" | "undo_production"


@app.post("/api/admin/correct")
def admin_correct(body: CorrectionBody):
    """
    Fixes a single wrongly-confirmed element -- e.g. someone answered
    "Yes" for erection/dispatch/production by mistake. Steps that element
    back exactly one stage, clearing the date that was recorded for the
    step being undone. Nothing else about the position changes, and no
    other position is touched.

    undo_erection:   ERECTED           -> AVAILABLE_AT_SITE   (clears erected_date)
    undo_dispatch:   AVAILABLE_AT_SITE -> AWAITING_DISPATCH   (clears dispatched_date)
    undo_production: AWAITING_DISPATCH -> NEEDS_PRODUCTION    (clears produced_date)
    """
    conn = get_conn()
    row = conn.execute("SELECT * FROM elements WHERE position = ?", (body.position,)).fetchone()
    if row is None:
        conn.close()
        raise HTTPException(404, f"Position {body.position} does not exist")

    transitions = {
        "undo_erection": (STATUS_ERECTED, STATUS_AVAILABLE_AT_SITE, "erected_date"),
        "undo_dispatch": (STATUS_AVAILABLE_AT_SITE, STATUS_AWAITING_DISPATCH, "dispatched_date"),
        "undo_production": (STATUS_AWAITING_DISPATCH, STATUS_NEEDS_PRODUCTION, "produced_date"),
    }
    if body.action not in transitions:
        conn.close()
        raise HTTPException(400, f"Unknown action '{body.action}'. Use one of: {list(transitions)}")

    required_status, revert_to, date_field = transitions[body.action]
    if row["status"] != required_status:
        conn.close()
        raise HTTPException(
            400,
            f"Position {body.position} is currently '{row['status']}', not '{required_status}' -- "
            f"'{body.action}' does not apply.",
        )

    conn.execute(
        f"UPDATE elements SET status = ?, {date_field} = NULL WHERE position = ?",
        (revert_to, body.position),
    )
    log_event(conn, "admin", "CORRECTION", body.position,
              f"{body.action}: {required_status} -> {revert_to} ({row['element_id']})")
    conn.commit()
    conn.close()
    return {"ok": True, "message": f"Position {body.position} ({row['element_id']}) reverted to {revert_to}."}


# --------------------------------------------------------------- ERECTION

@app.get("/api/erection/today")
def erection_today():
    conn = get_conn()
    window = get_window(conn)
    at_site, _, _ = split_window(window)
    conn.close()
    return {
        "date": date.today().isoformat(),
        "count": len(at_site),
        "elements": [
            {
                "position": r["position"], "floor": r["floor"], "side": r["side"],
                "element_id": r["element_id"], "pour_label": r["pour_label"],
            } for r in at_site
        ],
    }


class ErectionConfirmItem(BaseModel):
    position: int
    erected: bool


class ErectionConfirmBody(BaseModel):
    confirmations: List[ErectionConfirmItem]


@app.post("/api/erection/confirm")
def erection_confirm(body: ErectionConfirmBody):
    conn = get_conn()
    updated, skipped = [], []
    for item in body.confirmations:
        row = conn.execute("SELECT * FROM elements WHERE position = ?", (item.position,)).fetchone()
        if row is None:
            skipped.append({"position": item.position, "reason": "unknown position"})
            continue
        if row["status"] != STATUS_AVAILABLE_AT_SITE:
            skipped.append({"position": item.position, "reason": f"not awaiting erection (status={row['status']})"})
            continue
        if item.erected:
            conn.execute(
                "UPDATE elements SET status = ?, erected_date = ? WHERE position = ?",
                (STATUS_ERECTED, date.today().isoformat(), item.position),
            )
            log_event(conn, "erection", "ERECTED", item.position, row["element_id"],
                      activity_date=date.today().isoformat())
            updated.append(item.position)
        else:
            # No answer / not erected -> stays AVAILABLE_AT_SITE, automatically
            # becomes tomorrow's backlog-first item since it's still earliest
            # in sequence order.
            log_event(conn, "erection", "NOT_ERECTED_TODAY", item.position, row["element_id"])
    conn.commit()
    conn.close()
    return {"ok": True, "erected": updated, "skipped": skipped}


# --------------------------------------------------------------- DISPATCH

@app.get("/api/dispatch/today")
def dispatch_today():
    conn = get_conn()
    # Full backlog, not capped at 20 -- the screen chunks this into
    # batches of DAILY_CAPACITY itself, so a batch can be shown even
    # after the first one is still pending.
    needs_dispatch = get_dispatch_backlog(conn)
    conn.close()
    return {
        "date": date.today().isoformat(),
        "count": len(needs_dispatch),
        "daily_capacity": DAILY_CAPACITY,
        "elements": [
            {
                "position": r["position"], "floor": r["floor"], "side": r["side"],
                "element_id": r["element_id"], "pour_label": r["pour_label"],
                "produced_date": r["produced_date"],
            } for r in needs_dispatch
        ],
    }


class DispatchConfirmItem(BaseModel):
    position: int
    dispatched: bool


class DispatchConfirmBody(BaseModel):
    confirmations: List[DispatchConfirmItem]


@app.post("/api/dispatch/confirm")
def dispatch_confirm(body: DispatchConfirmBody):
    conn = get_conn()
    updated, skipped = [], []
    for item in body.confirmations:
        row = conn.execute("SELECT * FROM elements WHERE position = ?", (item.position,)).fetchone()
        if row is None:
            skipped.append({"position": item.position, "reason": "unknown position"})
            continue
        if row["status"] != STATUS_AWAITING_DISPATCH:
            skipped.append({"position": item.position, "reason": f"not awaiting dispatch (status={row['status']})"})
            continue
        if item.dispatched:
            conn.execute(
                "UPDATE elements SET status = ?, dispatched_date = ? WHERE position = ?",
                (STATUS_AVAILABLE_AT_SITE, date.today().isoformat(), item.position),
            )
            log_event(conn, "dispatch", "DISPATCHED", item.position, row["element_id"],
                      activity_date=date.today().isoformat())
            updated.append(item.position)
        else:
            log_event(conn, "dispatch", "NOT_DISPATCHED_TODAY", item.position, row["element_id"])
    conn.commit()
    conn.close()
    return {"ok": True, "dispatched": updated, "skipped": skipped}


# ------------------------------------------------------------- PRODUCTION

@app.get("/api/production/queue")
def production_queue():
    conn = get_conn()
    cp = get_confirmed_position(conn)
    # Production's own full backlog -- not capped at 20 positions, but
    # capped by DATE: only elements whose cast-by date is today or
    # earlier are shown. Anything with a cast-by date still in the
    # future isn't due yet, so it's left out entirely rather than shown
    # as a preview.
    backlog = get_production_backlog(conn)
    today_str = date.today().isoformat()

    result = []
    for r in backlog:
        if r["status"] == STATUS_NOT_ASKED:
            conn.execute(
                "UPDATE elements SET status = ?, last_asked_date = ? WHERE position = ?",
                (STATUS_NEEDS_PRODUCTION, today_str, r["position"]),
            )
            log_event(conn, "system", "ASKED_PRODUCTION", r["position"], r["element_id"])

        cast_by, needed_by = compute_cast_by(conn, r["position"], cp)
        if cast_by > today_str:
            continue  # not due yet -- left out, not previewed

        result.append({
            "position": r["position"], "floor": r["floor"], "side": r["side"],
            "element_id": r["element_id"], "pour_label": r["pour_label"],
            "cast_by_date": cast_by, "needed_on_site_by": needed_by,
        })

    conn.commit()
    conn.close()
    return {
        "date": today_str,
        "count": len(result),
        "elements": result,
    }


class ProductionConfirmItem(BaseModel):
    position: int
    produced: bool
    cast_date: Optional[str] = None  # YYYY-MM-DD, required if produced=True


class ProductionConfirmBody(BaseModel):
    confirmations: List[ProductionConfirmItem]


@app.post("/api/production/confirm")
def production_confirm(body: ProductionConfirmBody):
    conn = get_conn()
    updated, skipped = [], []
    for item in body.confirmations:
        row = conn.execute("SELECT * FROM elements WHERE position = ?", (item.position,)).fetchone()
        if row is None:
            skipped.append({"position": item.position, "reason": "unknown position"})
            continue
        if row["status"] not in (STATUS_NOT_ASKED, STATUS_NEEDS_PRODUCTION):
            skipped.append({"position": item.position, "reason": f"not awaiting production (status={row['status']})"})
            continue
        if item.produced:
            # Cast Date is mandatory -- no default-to-today fallback. This
            # is enforced here so the requirement can't be bypassed by
            # calling the API directly, even though the frontend also
            # blocks submission without one.
            cast_date = (item.cast_date or "").strip()
            if not cast_date:
                skipped.append({"position": item.position, "reason": "cast date is required to mark produced"})
                continue
            try:
                datetime.strptime(cast_date, "%Y-%m-%d")
            except ValueError:
                skipped.append({"position": item.position, "reason": f"invalid cast date '{cast_date}' -- expected YYYY-MM-DD"})
                continue
            conn.execute(
                "UPDATE elements SET status = ?, produced_date = ? WHERE position = ?",
                (STATUS_AWAITING_DISPATCH, cast_date, item.position),
            )
            log_event(conn, "production", "PRODUCED", item.position,
                      f"{row['element_id']} cast {cast_date}", activity_date=cast_date)
            updated.append(item.position)
        else:
            log_event(conn, "production", "NOT_PRODUCED_TODAY", item.position, row["element_id"])
    conn.commit()
    conn.close()
    return {"ok": True, "produced": updated, "skipped": skipped}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=int(os.environ.get("PORT", 8000)), reload=True)


# ------------------------------------------------------------------ FRONTEND
#
# Serves the single-file frontend directly from this same backend, so the
# whole app is one deployable service with one URL -- no separate static
# host, no CORS to configure between two different domains. Must be the
# LAST thing registered: Starlette checks routes in the order they were
# added, so every /api/... route above still matches first; only requests
# that don't match anything above fall through to the frontend files.
_FRONTEND_DIR = os.path.join(os.path.dirname(__file__), "..", "frontend")
if os.path.isdir(_FRONTEND_DIR):
    app.mount("/", StaticFiles(directory=_FRONTEND_DIR, html=True), name="frontend")
