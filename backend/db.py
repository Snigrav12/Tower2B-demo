import sqlite3
import os
from datetime import date

from master_sequence import MASTER_SEQUENCE, TOTAL_FLOORS, SIDES, POUR_PATTERN

DB_PATH = os.path.join(os.path.dirname(__file__), "tower2b.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS elements (
    position        INTEGER PRIMARY KEY,
    floor           INTEGER NOT NULL,
    side            TEXT NOT NULL,
    seq_index       INTEGER NOT NULL,
    element_id      TEXT NOT NULL,
    pour_label      TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'NOT_ASKED',
    cast_by_date    TEXT,
    needed_by_date  TEXT,
    produced_date   TEXT,
    dispatched_date TEXT,
    erected_date    TEXT,
    last_asked_date TEXT
);

CREATE TABLE IF NOT EXISTS screed_gate (
    floor           INTEGER PRIMARY KEY,
    active          INTEGER NOT NULL DEFAULT 0,
    confirmed_date  TEXT
);

CREATE TABLE IF NOT EXISTS event_log (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      TEXT NOT NULL,
    actor   TEXT NOT NULL,
    position INTEGER,
    action  TEXT NOT NULL,
    detail  TEXT,
    activity_date TEXT
);

CREATE INDEX IF NOT EXISTS idx_elements_status ON elements(status);
CREATE INDEX IF NOT EXISTS idx_elements_floor ON elements(floor);
"""

# Valid statuses, in the order an element normally moves through them.
STATUS_NOT_ASKED = "NOT_ASKED"
STATUS_NEEDS_PRODUCTION = "NEEDS_PRODUCTION"
STATUS_AWAITING_DISPATCH = "AWAITING_DISPATCH"      # produced, not yet at site
STATUS_AVAILABLE_AT_SITE = "AVAILABLE_AT_SITE"      # at site, ready for erection
STATUS_ERECTED = "ERECTED"


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _ensure_event_log_columns(conn):
    """
    Safe, idempotent migration for existing databases created before the
    activity-history feature: adds the activity_date column to event_log
    if it isn't already there. Never touches or deletes any existing row.
    New installs already get this column from SCHEMA above, so this is a
    no-op for them.
    """
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(event_log)").fetchall()]
    if "activity_date" not in cols:
        conn.execute("ALTER TABLE event_log ADD COLUMN activity_date TEXT")
        conn.commit()


def log_event(conn, actor, action, position=None, detail=None, activity_date=None):
    """
    Appends one row to event_log -- this table is INSERT-only, nothing
    ever UPDATEs or DELETEs a row here, so it is naturally a permanent,
    non-overwritten history. `activity_date` is the real-world date the
    activity relates to (cast date for PRODUCED, the confirm date for
    DISPATCHED/ERECTED) -- kept separate from `ts`, which is just when
    the row was written.
    """
    conn.execute(
        "INSERT INTO event_log (ts, actor, position, action, detail, activity_date) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (date.today().isoformat() + "T" + _now_time(), actor, position, action, detail, activity_date),
    )


def _now_time():
    from datetime import datetime
    return datetime.now().strftime("%H:%M:%S")


def init_db(first_active_floor=1):
    """
    Creates the schema (if missing) and seeds the full 7,544-position
    backbone (164 elements x 2 sides x 23 floors) exactly once. Safe to
    call every startup -- it only seeds if the elements table is empty.
    """
    fresh = not os.path.exists(DB_PATH)
    conn = get_conn()
    conn.executescript(SCHEMA)
    _ensure_event_log_columns(conn)  # safe no-op on fresh installs; migrates old DBs

    count = conn.execute("SELECT COUNT(*) FROM elements").fetchone()[0]
    if count == 0:
        position = 0
        rows = []
        for floor in range(1, TOTAL_FLOORS + 1):
            for side in SIDES:
                for seq_index, element_id in enumerate(MASTER_SEQUENCE):
                    position += 1
                    rows.append((position, floor, side, seq_index, element_id,
                                 POUR_PATTERN[seq_index], STATUS_NOT_ASKED))
        conn.executemany(
            "INSERT INTO elements (position, floor, side, seq_index, element_id, pour_label, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            rows,
        )

        for floor in range(1, TOTAL_FLOORS + 1):
            active = 1 if floor == first_active_floor else 0
            confirmed = date.today().isoformat() if active else None
            conn.execute(
                "INSERT INTO screed_gate (floor, active, confirmed_date) VALUES (?, ?, ?)",
                (floor, active, confirmed),
            )
        log_event(conn, "system", "SEED",
                  detail=f"Seeded {position} positions across {TOTAL_FLOORS} floors. "
                         f"Floor {first_active_floor} screed active on seed.")
        conn.commit()

    conn.close()
    return fresh


def reset_db(first_active_floor=1):
    """
    Wipes every position, every floor's screed status, and the activity
    log, then reseeds fresh -- exactly like a brand-new install, with the
    given floor active. Used for demos: one call gets you back to a clean
    starting point without touching any file on disk (safe to call while
    the server is running, including on Windows where a running process
    can hold the .db file locked).
    """
    conn = get_conn()
    conn.executescript(SCHEMA)
    _ensure_event_log_columns(conn)
    conn.execute("DELETE FROM elements")
    conn.execute("DELETE FROM screed_gate")
    conn.execute("DELETE FROM event_log")
    conn.commit()

    position = 0
    rows = []
    for floor in range(1, TOTAL_FLOORS + 1):
        for side in SIDES:
            for seq_index, element_id in enumerate(MASTER_SEQUENCE):
                position += 1
                rows.append((position, floor, side, seq_index, element_id,
                             POUR_PATTERN[seq_index], STATUS_NOT_ASKED))
    conn.executemany(
        "INSERT INTO elements (position, floor, side, seq_index, element_id, pour_label, status) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        rows,
    )
    for floor in range(1, TOTAL_FLOORS + 1):
        active = 1 if floor == first_active_floor else 0
        confirmed = date.today().isoformat() if active else None
        conn.execute(
            "INSERT INTO screed_gate (floor, active, confirmed_date) VALUES (?, ?, ?)",
            (floor, active, confirmed),
        )
    log_event(conn, "admin", "RESET",
              detail=f"Reset to {position} fresh positions. Floor {first_active_floor} active.")
    conn.commit()
    conn.close()
