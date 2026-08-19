import math
from datetime import date, timedelta

from db import (
    STATUS_NOT_ASKED, STATUS_NEEDS_PRODUCTION, STATUS_AWAITING_DISPATCH,
    STATUS_AVAILABLE_AT_SITE, STATUS_ERECTED,
)
from master_sequence import DAILY_CAPACITY, CASTING_BUFFER_DAYS


def get_confirmed_position(conn):
    """
    The earliest position, among currently active (screed-unlocked) floors,
    that is not yet erected. This is recomputed fresh every time -- it is
    never stored -- so it can never drift out of sync with reality.
    Returns None if every active-floor position is erected (fully caught up).
    """
    row = conn.execute(
        """
        SELECT MIN(e.position) AS p
        FROM elements e JOIN screed_gate g ON e.floor = g.floor
        WHERE g.active = 1 AND e.status != ?
        """,
        (STATUS_ERECTED,),
    ).fetchone()
    return row["p"]


def get_window(conn, limit=DAILY_CAPACITY):
    """
    Walks forward from the confirmed position, in strict position order,
    collecting up to `limit` unresolved (non-erected) positions among
    active floors. This single walk both builds today's target list AND
    implements backlog-first: anything left unresolved from before is,
    by definition, earliest in this order, so it is naturally collected
    before anything new.

    This is for ERECTION and DISPATCH only -- both are genuinely capped by
    the 20/day physical pace. Production is NOT capped this way; see
    get_production_backlog below.
    """
    cp = get_confirmed_position(conn)
    if cp is None:
        return []
    rows = conn.execute(
        """
        SELECT e.* FROM elements e JOIN screed_gate g ON e.floor = g.floor
        WHERE g.active = 1 AND e.status != ? AND e.position >= ?
        ORDER BY e.position ASC
        LIMIT ?
        """,
        (STATUS_ERECTED, cp, limit),
    ).fetchall()
    return rows


def get_dispatch_queue(conn, limit=DAILY_CAPACITY):
    """
    Dispatch's own view -- capped at the same 20/day pace as erection,
    but NOT locked to the raw next-20-positions window the way erection
    is. Erection has to stay strictly in position order (a later element
    physically cannot go up before an earlier one). Dispatch has no such
    constraint -- trucking a later-produced element to site ahead of an
    earlier one just means it's staged early, which is fine. So this
    takes the earliest `limit` positions that are actually
    AWAITING_DISPATCH, wherever they sit in the sequence, instead of
    only looking inside the first 20 raw positions and hoping some of
    them happen to be ready.

    Used for the dashboard's "ready to dispatch right now" count. The
    Dispatch screen itself uses get_dispatch_backlog() below instead, so
    it can show more than one batch at a time.
    """
    rows = conn.execute(
        """
        SELECT e.* FROM elements e JOIN screed_gate g ON e.floor = g.floor
        WHERE g.active = 1 AND e.status = ?
        ORDER BY e.position ASC
        LIMIT ?
        """,
        (STATUS_AWAITING_DISPATCH, limit),
    ).fetchall()
    return rows


def get_dispatch_backlog(conn, cap=1000):
    """
    Dispatch's full backlog, uncapped at 20 -- same reasoning as
    get_production_backlog(). Position-ordered so the screen can chunk
    it into batches of DAILY_CAPACITY (20) for card display: the first
    20 AWAITING_DISPATCH elements are "Batch 1" regardless of what cast
    dates are mixed inside that batch, the next 20 are "Batch 2", and so
    on. Grouping is by batch (dispatch order / pace), not by the literal
    cast-date string, since a single batch can legitimately span more
    than one cast date.
    """
    rows = conn.execute(
        """
        SELECT e.* FROM elements e JOIN screed_gate g ON e.floor = g.floor
        WHERE g.active = 1 AND e.status = ?
        ORDER BY e.position ASC
        LIMIT ?
        """,
        (STATUS_AWAITING_DISPATCH, cap),
    ).fetchall()
    return rows


def get_production_backlog(conn, cap=1000):
    """
    Production's own view -- deliberately NOT capped at the 20/day
    erection window. If production falls behind, they need to see the
    real scope of it: every not-yet-produced element from the confirmed
    position onward, however many days of backlog that represents, not
    just the first 20 positions in the sequence. `cap` is a sanity
    ceiling only (guards against a pathological all-floors-active,
    nothing-ever-produced scenario), not a target.
    """
    cp = get_confirmed_position(conn)
    if cp is None:
        return []
    rows = conn.execute(
        """
        SELECT e.* FROM elements e JOIN screed_gate g ON e.floor = g.floor
        WHERE g.active = 1 AND e.status IN (?, ?) AND e.position >= ?
        ORDER BY e.position ASC
        LIMIT ?
        """,
        (STATUS_NOT_ASKED, STATUS_NEEDS_PRODUCTION, cp, cap),
    ).fetchall()
    return rows


def split_window(window_rows):
    """
    Splits today's window into the three team groups described in the
    live-system design:
      - at_site        -> already produced and at site, erection's actionable list
      - needs_dispatch -> produced but not at site, dispatch's request list
      - needs_production -> not yet produced, production's request list
    """
    at_site, needs_dispatch, needs_production = [], [], []
    for row in window_rows:
        if row["status"] == STATUS_AVAILABLE_AT_SITE:
            at_site.append(row)
        elif row["status"] == STATUS_AWAITING_DISPATCH:
            needs_dispatch.append(row)
        else:  # NOT_ASKED or NEEDS_PRODUCTION
            needs_production.append(row)
    return at_site, needs_dispatch, needs_production


def compute_cast_by(conn, position, confirmed_position, daily_capacity=DAILY_CAPACITY,
                     buffer_days=CASTING_BUFFER_DAYS):
    """
    Live cast-by prediction (Section 8): no date is ever pre-written.
    N = how many unresolved (non-erected, active-floor) positions sit
    between the confirmed position and this element, inclusive -- i.e.
    this element's rank in the real remaining queue.
    Estimated days away = ceil(N / daily_capacity).
    needed_by  = today + estimated days away
    cast_by    = needed_by - buffer_days  (covers curing + delivery together)
    Recalculated fresh every call, so it updates automatically as the
    real pace changes and gets more accurate as the element nears the front.
    """
    if confirmed_position is None:
        confirmed_position = position
    rank = conn.execute(
        """
        SELECT COUNT(*) AS c FROM elements e JOIN screed_gate g ON e.floor = g.floor
        WHERE g.active = 1 AND e.status != ? AND e.position BETWEEN ? AND ?
        """,
        (STATUS_ERECTED, confirmed_position, position),
    ).fetchone()["c"]
    rank = max(rank, 1)
    days_out = math.ceil(rank / daily_capacity)
    needed_by = date.today() + timedelta(days=days_out)
    cast_by = needed_by - timedelta(days=buffer_days)
    return cast_by.isoformat(), needed_by.isoformat()


def backlog_counts(conn):
    """Counts, per team, of unresolved items already past being 'new' work
    (i.e. everything currently sitting in a non-erected state on active
    floors) -- used for the dashboard, not for the walk itself."""
    rows = conn.execute(
        """
        SELECT e.status AS status, COUNT(*) AS c
        FROM elements e JOIN screed_gate g ON e.floor = g.floor
        WHERE g.active = 1 AND e.status != ?
        GROUP BY e.status
        """,
        (STATUS_ERECTED,),
    ).fetchall()
    return {r["status"]: r["c"] for r in rows}
