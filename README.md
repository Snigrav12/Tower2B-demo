# Tower 2B — Live Production Control System

This is the working pilot for Tower 2B, built exactly to the design in
`Tower2B_Live_System_Explanation.docx`: a live daily loop, not a monthly
file. It runs the sequencing arithmetic; erection, dispatch, and production
each just answer yes/no against a specific list they're shown.

## 1. What's in this folder

```
tower2b/
  backend/
    master_sequence.py   the fixed 164-element master list, exactly as supplied
    db.py                SQLite schema + one-time seed of all 7,544 positions
    algorithm.py          confirmed position, backlog-first window, live cast-by
    main.py               FastAPI app — all endpoints the three screens use
    requirements.txt
  frontend/
    index.html             one-file React app (loaded from CDN, no build step) —
                            four tabs: Status/Admin, Erection, Dispatch, Production
  README.md               this file
```

## 2. Running it (on one laptop, as the design doc specifies for the pilot)

**Backend:**
```bash
cd backend
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
python3 main.py
```
This starts the API on `http://localhost:8000`. On first run it creates
`tower2b.db` and seeds all 7,544 positions automatically. **Floor 1 is
seeded as active**, matching what you told me — floor 1 screeding is done.
Floors 2–23 start dormant; you activate each from the Admin tab the day its
screed is confirmed.

**Frontend:**
Just open `frontend/index.html` in a browser (double-click it, or serve it
with `python3 -m http.server 5500` from the `frontend/` folder and visit
`http://localhost:5500`). It talks to the API at `localhost:8000` — no
build step, no npm install, so it runs on a site laptop with nothing more
than Python installed. `Section 9.2` of the design doc named React for the
screens; this is React (loaded via CDN in the page), just skipping the
Node/Vite build step so it's a single file you can hand to anyone. If you
later want a proper build pipeline (bundling, offline caching, PWA install
on tablets), the component code in `index.html` ports over to Vite with
minimal changes — say the word and I'll set that up.

Give each team a bookmark straight to their tab (`?tab=erection` isn't
wired up yet, but the tab bar is one click).

## 3. How the whole thing actually works

### The backbone
164 elements (your master list, used exactly as given, duplicates and
all) × 2 sides (LHS then RHS) × 23 floors = **7,544 positions**, numbered
1 to 7,544, floor 1 LHS first, then floor 1 RHS, then floor 2 LHS, and so
on. This order never changes. Every position has one status at a time:

| Status | Meaning |
|---|---|
| `NOT_ASKED` | nobody has been asked about it yet |
| `NEEDS_PRODUCTION` | asked, production hasn't confirmed it made yet |
| `AWAITING_DISPATCH` | produced, not yet confirmed at site |
| `AVAILABLE_AT_SITE` | at site, waiting for erection |
| `ERECTED` | done |

### The screed gate
A floor's 328 positions are invisible to everyone until you confirm its
screed is complete (Admin tab → tap the floor chip). Floor 1 is active on
day one. This purely gates *visibility* — the walk below is still strict
position order, so it will never touch floor 2 while floor 1 still has
unresolved work, even if floor 2's screed is confirmed early.

### The confirmed position (recomputed every time, never stored)
The lowest position number, among active floors, that isn't `ERECTED` yet.
Nothing writes this number anywhere — it's a live query, so it can never
drift out of sync with what's actually happened.

### Today's window = backlog-first, automatically
Every screen, every time it loads, asks the same question: *starting at
the confirmed position, walking forward in strict order, give me the next
20 positions that aren't erected yet.* If yesterday only 14 of 20 got
erected, those 6 are — by definition — still the earliest unresolved
positions, so they're simply the first 6 of today's 20. Nothing has to
track "backlog" as a separate number; it falls out of the walk. This is
implemented in `algorithm.get_window()`.

### The three screens
That 20-position window is split by each position's current status:
- **Erection** sees the ones already `AVAILABLE_AT_SITE` — up to 20, could
  be fewer if some of the window is still stuck on dispatch/production.
  Yes/No per element: erected today or not.
- **Dispatch** sees the ones `AWAITING_DISPATCH`. Yes/No: sent and at
  site, or not.
- **Production** sees its **full backlog** — every not-yet-produced
  element from the confirmed position onward on active floors whose
  cast-by date is **today or earlier**, with no 20-item cap (that cap is
  erection/dispatch's daily-capacity limit, not production's — see
  Section 3.1). Grouped by date, oldest first (e.g. 10 Aug, 11 Aug, 12,
  13, then today), with today's group visually distinct. Anything whose
  cast-by date is still in the future is **not shown at all** — no
  preview, no "upcoming" section — it simply isn't due yet.
  Yes/No per element: produced, plus the casting date if yes.

### 3.1 Why production isn't capped at 20 (and erection is)

Erection has a real physical daily limit — roughly 20 elements a day
gets erected, so showing them more than that is just noise. Production
doesn't have that same constraint, and more importantly: **if production
falls behind, hiding the backlog behind a 20-item cap hides the exact
thing they need to see** — that they're now five days deep instead of
one. `algorithm.get_production_backlog()` walks the full active-floor
sequence (capped only at a generous sanity ceiling, not a target); the
date filter in `main.py`'s `/api/production/queue` then keeps only
what's actually due (cast-by ≤ today), so a real backlog shows up as
extra date groups, not as missing data — and nothing not yet due
clutters the list.

### 3.2 Why an out-of-window produced element used to disappear (fixed)

Early on, Dispatch's list was built from the same rigid "earliest 20 raw
positions" window Erection uses. Erection has to stay locked to that —
a later element physically cannot go up before an earlier one — but
Dispatch has no such constraint: trucking a later-produced element to
site ahead of an earlier one just means it's staged early, which is
fine. With Production now able to work ahead across the whole backlog
(Section 3.1), it became possible to mark something far down the
sequence as produced while Dispatch's window still only looked at the
first 20 raw positions — so that element would vanish from view even
though nothing was actually wrong with its status.

`algorithm.get_dispatch_queue()` fixes this: Dispatch now shows the
earliest 20 elements that are genuinely `AWAITING_DISPATCH`, wherever
they sit in the sequence, instead of only the first 20 raw positions.
Erection's window is untouched and still strictly ordered, because that
one has to be.

A "No" (or no answer) just leaves the status where it was — that element
stays in tomorrow's window automatically, at the front, because it's still
the earliest unresolved position. This is the exact backlog-first rule
from Section 7 of the design doc, and it's the same mechanism for all
three teams.

### The live cast-by date (Section 8)
No date is ever pre-written. For an element sitting N positions back in
the real remaining queue (counted from the confirmed position), the system
estimates it's `ceil(N / 20)` days away at the current 20/day pace, and
sets cast-by = that estimated need-date **minus 5 days** (curing +
delivery). This is recalculated from scratch on every request, so it
tightens automatically as the pace changes or the element nears the front.

### The one open item from Section 10
The design doc left open whether production should always see the cast-by
estimate for their whole queue, or only once an element is genuinely close
to due. I defaulted to **"always show the full runway"**
(`PRODUCTION_VISIBILITY_MODE = "full_runway"` in `backend/main.py`) because
it matches the doc's stated preference ("so they always know their full
runway") and it's the simpler behavior to reason about. If you'd rather
production's list only surface elements within, say, 5 days of cast-by,
flip that one line to `"near_due"` — the code path already exists
(`NEAR_DUE_DAYS` right below it), no rebuild needed.

## 4. Daily capacity

The 20/day cap lives in one place: `DAILY_CAPACITY` in
`backend/master_sequence.py`. Both the window size (what erection and
dispatch can see) and the cast-by pace estimate read from this constant,
so raising or lowering the daily target only ever needs a one-line change.

## 5. What "live" means day to day

There's no batch job, no end-of-day close-out step, and nothing to
re-upload. Every screen always reflects the database at the instant it's
opened:
1. Erection opens their tab → sees today's actionable list → answers →
   submits.
2. Dispatch and production do the same, independently, whenever they open
   their tab.
3. The moment any of the three submits, the confirmed position and every
   other screen's window recompute on their very next load — there's
   nothing to "run" between days.
4. Admin/Status tab is the one live dashboard showing overall % complete,
   today's split across the three teams, active floors, and a rolling
   activity log (`/api/log`) so you can see exactly who confirmed what and
   when.

## 6. A few things worth knowing before you rely on this in production

- **This pilot has no login/auth** — anyone with the URL can confirm on
  behalf of any team. Fine for a single-laptop pilot in Section 9.2's own
  words; add auth before it's reachable beyond one room.
- **SQLite is a single file** (`backend/tower2b.db`). Back it up like any
  other important file — copy it out periodically, especially before any
  schema change.
- If the *real* master sequence ever changes, don't hand-edit rows in the
  database — update `master_sequence.py` and reseed onto a fresh database
  file, because every position number downstream depends on that exact
  164-item order.
- The system was built and sanity-checked against the exact backlog
  scenario in Section 7 (20 targeted, 14 done, 6 roll over) and confirmed
  it produces exactly a 20-item window the next day with the 6 unresolved
  items first.

## 7. Fixing mistakes

**One wrongly-confirmed element** — someone tapped "Yes" by mistake on
erection, dispatch, or production. Go to the Admin tab → **Correct a
Mistake** → enter the position number → pick which step to undo → Apply.
It steps that one element back exactly one stage and clears the date that
step recorded — nothing else about it, and no other position, changes.
It reappears on the right team's screen right away. A wrong **"No"**
needs no correction at all — nothing advanced, so just answer correctly
next time.

| Wrongly marked as... | Undo action | Goes back to |
|---|---|---|
| Erected | Undo erection | Available at site (on erection's list again) |
| Sent to site | Undo dispatch | Awaiting dispatch (on dispatch's list again) |
| Produced | Undo production | Needs production (on production's list again) |

**Everything, for a demo** — Admin tab → Demo Controls → **Reset Demo
Data**. Type `RESET` when prompted. Wipes every reported status, rebuilds
all 7,544 positions fresh, Floor 1 active. Nothing to restart, nothing to
delete by hand.

## 8. Pour indicator (P1 / P2 / P3)

Every element name, on all three screens, now shows its pour label —
e.g. `POD-301 (P1)`. This is a fixed property of the element's **position**
in the 164-item master sequence (`seq_index`, 0–163), computed once from
`POUR_PATTERN` in `master_sequence.py` and written onto every one of the
7,544 positions at seed time. Because it's stored, not recalculated, the
same occurrence shows the identical pour label on Production, Dispatch,
and Erection — they're reading the same stored value, not computing it
independently three times.

The six-section pattern (P1 → P2 → P1 → P3 → P2 → P3) is defined once, as
plain index ranges, in `master_sequence.py`. If the real pour boundaries
ever change, that's the only file to touch — nothing else references pour
logic directly.

One judgment call worth knowing about: the given section boundaries left
one element (the second `POD-301P`, at sequence index 151) unassigned by
name — Section 4 and Section 6 both reference "POD-301P" but at different
occurrences, leaving a one-element gap between where Section 5 ends and
where Section 6's named start (`PB-301`) begins. It's been placed at the
front of Section 6 (P3), since that keeps every one of the 164 index
positions covered with no gaps or overlaps. If you want it grouped
differently, adjust the `_POUR_SECTIONS` counts in `master_sequence.py` —
it's a config change, not a code change.

## 9. Select All (Erection, Dispatch, Production)

Each of the three screens now has a **Select all** bar above its table:
**All Yes**, **All No**, and **Clear**. It only affects what's currently
visible on that screen — nothing is submitted until you press the normal
submit button, so it's a fast way to fill in a uniform day (e.g. everything
on today's erection list actually went up) without tapping each row.
On Production, "Select all" applies across every date group at once —
overdue and today together.

## 10. Mandatory Cast Date, Dispatch date grouping, and permanent Activity History

**Cast Date is now mandatory on Production.** You can no longer mark an
element Produced without entering a date — the Yes/No buttons still work
the same, but the date field is now enforced twice: the frontend blocks
the submit button and shows "Cast Date required" under any row missing
one, and the backend independently rejects (with a clear skip reason)
any Produced=true request that arrives without a valid `YYYY-MM-DD` date
— so this can't be bypassed by calling the API directly either. This
reuses the existing `produced_date` field; no new column was added for
it.

**Dispatch groups by the exact cast date each element was produced
with — one card per date, matching one-to-one with whichever Production
date-card it came from.** If 3 elements were confirmed Produced from
Production's 15-Aug card and 2 from its 16-Aug card, Dispatch shows a
15-Aug card (those same 3) and a separate 16-Aug card (those same 2) —
using the existing `produced_date` field directly, since that field
already *is* the cast date the person typed in on Production. Nothing
is recalculated or duplicated; Dispatch just displays what Production
already recorded, grouped the same way. Dispatch still sees its full
backlog (not capped at 20 — see Section 3.1), so however many distinct
dates exist, all of them get their own card; nothing is hardcoded to
any specific date.

**"Recent Activity" is gone — replaced by a permanent Activity History.**
The system already had an append-only event log (`event_log`) that
recorded every Produced/Dispatched/Erected confirmation as its own row —
nothing was ever overwritten by a later stage. That table has been
extended with one new column, `activity_date` (the real-world date each
step relates to — cast date for Produced, confirm date for
Dispatched/Erected), added via a safe migration that runs automatically
on startup and never touches or deletes any existing row. Two new
endpoints expose it:
- `GET /api/activity/history` — the full history as JSON.
- `GET /api/activity/export` — the same data as a real, downloadable
  `.xlsx` file (via `openpyxl`), built fresh from the database on every
  request — never static or cached.

On the Admin tab, the old "Recent Activity" list is replaced with a
**Download Excel** button. Every Produced/Dispatched/Erected record for
every element is in the file, permanently — a server restart or page
refresh never loses any of it, since it was always written straight to
SQLite, never held only in the browser.

## 11. Going live — deploying so anyone with the link can see it

**Short version: don't use Vercel for this.** Vercel runs backends as
serverless functions with no persistent disk — the SQLite file this
app writes to would very likely be wiped or become inconsistent between
requests, meaning confirmed production/dispatch/erection data could
just disappear. Vercel is great for a purely static site; this app is
not that, because it has to remember what actually happened.

**Use Render instead** (Railway and Fly.io work the same way, if you
prefer one of those). It gives you the same "push and get a live URL"
experience, but runs a real, always-on server with a persistent disk —
what a stateful app like this actually needs. As of this update, the
backend also serves the frontend directly, so it's **one deployment,
one URL** — no separate frontend host, no CORS setup between two
domains.

### Steps (Render)

1. Push this whole `tower2b/` folder to a GitHub repo.
2. On Render: **New → Web Service** → connect that repo.
3. Root directory: `backend`
4. Build command: `pip install -r requirements.txt`
5. Start command: `uvicorn main:app --host 0.0.0.0 --port $PORT`
6. **Add a persistent disk** (Render → your service → Disks → Add
   Disk), mounted at the `backend` folder, at least 1 GB. This is the
   step that's easy to miss and matters most: without it, `tower2b.db`
   gets reset every time you redeploy, and you'd lose all recorded
   progress.
7. Deploy. Render gives you a URL like `https://tower2b.onrender.com`
   — that's the one link to share. The frontend and every `/api/...`
   endpoint are both served from it.

### Before you actually share the link

**This pilot still has no login.** Right now, anyone with the link can
see production data, confirm elements on any team's behalf, and — more
importantly — trigger **Reset Demo Data**, which wipes all real
progress. Before this goes out to more than a trusted few:
- At minimum, put the whole app behind a single shared password (Render
  supports this natively for free — Settings → Environment →
  add HTTP Basic Auth, or a lightweight middleware in `main.py` if you
  want per-team logins later).
- Consider disabling or hiding the **Reset Demo Data** button once real
  data is being tracked — it's meant for the pilot/demo phase, not for
  a live production run.

## 12. Quick smoke test once it's running

1. Open the Admin tab — you should see Floor 1 active, 328 positions
   available to it, confirmed position = 1.
2. Open Production — the first 20 elements from the master sequence
   (POD-301, POD-301, POD-301M, …) should appear, each with a cast-by
   date roughly today (they're right at the front of the queue).
3. Mark a few as produced with a cast date, submit.
4. Open Dispatch — the ones you just produced should now appear there.
5. Confirm dispatch, then open Erection — they should now be there,
   ready to mark erected.
6. Erect fewer than you were shown (say 14 of 20) and submit — reopen
   Erection tomorrow (or right now) and you should see those same
   unerected ones still first in line, backlog-first, exactly as
   Section 7 describes.
