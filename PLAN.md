# Yarkon Rental Logger – Plan

Status: **approved and built 26.11.2026.** It is built on the home PC, pushed to a new GitHub repo, then installed on the **safari PC**, which is the real server.
Deadline: working on the live domain by **Fri 27.11.2026, 09:30**.

---

## 1. Where it runs, and keeping it apart from the golf-cart system

- **Built and tested** on the home PC (Windows 10, Python 3.13).
- **Real server:** the **safari PC** (Windows 10). It is downloaded there from a new private GitHub repo, **`yarkon-rental-logger`**.
- **Fully separate from the golf-cart system on the safari PC:**

| Thing | Golf-cart system | Rental Logger |
|---|---|---|
| Folder | `golf-cart-buisness` | `yarkon-rental-logger` (its own git repo) |
| Database | its own DB | `yarkon-rental-logger\data\yarkon.db` (separate file) |
| Python env | its `.venv` | its own `.venv` inside the logger folder |
| Port | 5000 | **5050** |
| Cloudflare tunnel | `rgsafari` (`~/.cloudflared/config.yml`) | **new tunnel `monitoring`**, run with its own token; it never reads or writes `config.yml` |
| Hostname | order. / manage. | **monitoring.rgsafari.com** |
| Auto-start | (its own) | its own Task Scheduler tasks, named "Rental Logger – …" |

The setup script refuses to start if port 5050 is already in use. It never runs `cloudflared service install`, because that would take over the default config.
All terminal output is English (PowerShell shows Hebrew badly). All screens are Hebrew.

---

## 2. Architecture

```
Phone (Safari/Chrome)                      Safari PC
┌───────────────────────────┐   HTTPS   ┌──────────────┐  http   ┌─────────────────────┐
│ index.html + app.js       │ ────────► │ Cloudflare   │ ──────► │ cloudflared (tunnel)│
│  • localStorage: outbox,  │           │ edge (cert)  │ tunnel  │        │            │
│    last snapshot, name,   │ ◄──────── │              │ ◄────── │ Waitress :5050      │
│    active day             │           └──────────────┘         │   Flask app         │
│  • service worker: app    │                                    │   SQLite (WAL)      │
│    shell works offline    │                                    │   hourly backups    │
└───────────────────────────┘                                    └─────────────────────┘
```

- **Server:** Flask app served by Waitress on `127.0.0.1:5050`. It listens only on localhost, so the only way in is through the tunnel.
- **Access:** **no login.** Anyone with the link can use it, as you asked. Not having a PIN also means there is one less thing to fail outdoors.
- **DB:** one SQLite file `data/yarkon.db`, WAL mode, `busy_timeout=5000`, one connection per request.
- **Client:** one HTML page, vanilla JS and CSS, with no build step. A small service worker caches the app shell, so the page still opens after a reload with no signal.
- **Times:** everything is stored as Asia/Jerusalem local time strings (`YYYY-MM-DD HH:MM:SS`). Requirements include the `tzdata` package because Windows has no tz database.

### File structure

```
yarkon-rental-logger/
├── PLAN.md
├── README.md
├── requirements.txt          flask, waitress, openpyxl, tzdata
├── start.ps1                 creates the venv if missing, loads .env, runs serve.py + tunnel
├── .env.example              PORT=5050
├── serve.py                  Waitress entry point + hourly backup thread
├── app/
│   ├── __init__.py           create_app(), routes
│   ├── db.py                 schema, connection, migrations
│   ├── sync.py               applies outbox operations idempotently
│   ├── pairing.py            take/return pairing (used for export + tests)
│   ├── export.py             openpyxl workbook
│   └── timeutil.py           Asia/Jerusalem helpers
├── static/
│   ├── index.html
│   ├── app.js                UI, outbox, sync loop, pairing (JS twin of pairing.py)
│   ├── style.css
│   ├── sw.js                 service worker (app-shell cache)
│   ├── manifest.webmanifest
│   └── icon-192.png, icon-512.png
├── deploy/
│   ├── setup-safari-pc.ps1   one-time setup on the safari PC (venv, token, autostart)
│   ├── install-autostart.ps1 registers the Task Scheduler jobs (run as admin)
│   └── logging-day-power.ps1 turns sleep off/on
├── tests/                    unittest + Flask test client
└── data/                     yarkon.db, backups/  (git-ignored)
```

---

## 3. Data model (SQLite)

Each `id` is a UUID generated on the phone. Every table has `created_at`, `updated_at` and `logger_name`.

**days**
| column | notes |
|---|---|
| date | `YYYY-MM-DD`, **PRIMARY KEY**, so a duplicate day can't exist |
| weekday | ראשון…שבת (auto from the date, editable) |
| start_time, end_time | `HH:MM`; end_time is NULL until סיום יום |
| weather | שמש / מעונן / גשם / NULL |
| day_type | רגיל / חג / חופשה / NULL |
| logger_name | who started it |
| created_at, updated_at | |

**events** (raw log, never physically deleted)
| column | notes |
|---|---|
| id | UUID, PRIMARY KEY |
| day_date | FK → days.date |
| action | `take` / `return` |
| vehicle_number | TEXT, nullable (stored as text so "07" stays "07") |
| vehicle_type | TEXT, nullable |
| event_time | `YYYY-MM-DD HH:MM:SS`, the time **from the form** |
| return_of | nullable: id of the take this return closes. Set by the one-tap "החזרה" button. |
| logger_name, device_id | |
| created_at, updated_at | created_at = when the server first got it |
| deleted_at | soft delete: hidden from the app and export, kept in the DB |

**notes**: id, day_date, note_time, text, logger_name, created_at, updated_at, deleted_at

**settings**: key/value; `vehicle_types` = ordered JSON list, seeded with the 8 types from the spec.

Indexes: `events(day_date, event_time)`, `events(vehicle_number, event_time)`, `events(return_of)`.

A global `data_version` counter (in settings) goes up on every write. It works as a cheap ETag for polling.

---

## 4. Pairing rules (one algorithm, in both Python and JS)

Rules for one day's non-deleted events, sorted by `event_time` and then `created_at`:

1. A **return with `return_of`** closes exactly that take.
2. A **return with a number** (typed in the form) closes the open take with the same number.
3. A **take** for a number that is already open marks the earlier take as **"unmatched take"** (its return was probably missed) and opens the new one.
4. A return that closes nothing is an **"unmatched return"**. It is still saved and flagged in the export.
5. A numberless return without `return_of` is an "unmatched return".

**Out now** = takes from the active day that are still open after the rules run.

`pairing.py` and the JS copy are checked against the same test cases, so the screen and the Excel file always agree.

---

## 5. API endpoints

No authentication (open access). Responses are JSON with `Cache-Control: no-store`.

| Method & path | Purpose |
|---|---|
| `GET /api/snapshot?date=YYYY-MM-DD` | `{version, day, events, notes, vehicle_types, last_type_by_number, open_days}`. Sends `ETag: version` and returns **304** when nothing changed, so polling every 5 s is cheap. |
| `POST /api/sync` `{ops:[...]}` | **The only write endpoint.** Applies a batch of outbox operations and returns a result per op (see §6). |
| `GET /api/events?date=&number=&type=&action=&limit=` | History across days. |
| `GET /api/export.xlsx?from=&to=` | Excel download (all days if no range is given). |
| `GET /healthz` | Returns `ok`, for checking the tunnel. |
| `GET /` and `/static/*` | App shell. |

Op types for `/api/sync`: `day.upsert`, `day.end`, `event.upsert`, `event.delete`, `note.upsert`, `note.delete`, `settings.vehicle_types`.

---

## 6. Multi-user sync and the offline queue

### Writing (instant, never lost)
1. Tapping **שמור** builds the event on the phone (UUID, time from the form, logger name, day).
2. It goes into the **outbox** in `localStorage` right away, the UI updates, the form resets and the toast appears. All of this happens before any network call.
3. A sync loop sends the whole outbox in one `POST /api/sync`. Ops leave the outbox **only** when the server confirms them.
4. Retries back off: 1 s, 2 s, 4 s … up to 30 s. A retry also starts on the `online` event, when the app comes back to the foreground, and after every save.

### Idempotency (no duplicates)
- `event.upsert` uses `INSERT … ON CONFLICT(id) DO UPDATE … WHERE excluded.updated_at > events.updated_at`. If a request is sent twice, the second one does nothing. The newest edit wins.
- `day.upsert` on an existing date **joins** that day: the first logger's start time and fields are kept, and no new row is created.
- `event_time` always comes from the phone, so 5 entries logged offline keep their real times.

### Duplicate returns
- In a one-tap return (`return_of` set), the server checks whether that take is already closed (another `return_of` points to it, or a later return with the same number exists). If so, the result is `conflict` with a Hebrew message, e.g. "רכב 12 כבר הוחזר ע״י דנה ב-10:50". The return is **not stored**. The phone removes it from the outbox and shows the message.
- A return typed into the form for a vehicle that isn't out is **saved** and flagged later as an unmatched return. It might be real data, for example a take that someone missed.

### Undo
- **בטל** within 5 s: if the op hasn't been sent yet, it is dropped from the outbox. Otherwise an `event.delete` (soft delete) is queued.

### Reading (seeing the others)
- Every 5 s while the app is visible, `GET /api/snapshot?date=<active day>` is sent with `If-None-Match`. The response is cached in `localStorage`, so an offline reload still shows the last known state.
- **Screen state = server snapshot + pending outbox ops on top.** Your unsent entries appear immediately and never flicker away.
- `last_type_by_number` is the type most recently used with each number, across all days and all loggers. It drives the auto-fill. Your own unsent entries are added locally.

### Status bar
- 🟢 מחובר · 🟠 אין חיבור, plus "N ממתינים לשליחה" when the outbox isn't empty.

---

## 7. Screens (Hebrew, RTL, mobile-first)

General style: `dir="rtl"`, system font at 18 px or larger, all touch targets 48 px or more (main buttons 56–64 px), dark text on white with strong colors for sunlight. The **tab bar sits at the bottom** for one-handed use. It works at 360 px with no horizontal scroll.

**Top bar (all tabs):** day (e.g. "שישי 27.11"), connection dot, pending count, ⚙ menu (settings, logger name, סיום יום).

1. **Start of day**: shown when the phone has no active day.
   - Date (today), weekday (auto, editable chips ראשון…שבת), start time (now).
   - Optional: weather chips, day-type chips, logger name (remembered on the device).
   - If the server already has a day open for this date, the screen says "היום כבר נפתח ע״י X ב-09:30 – הצטרף" and the button joins it.
2. **ניטור (main)**
   - Big segmented toggle **יציאה / החזרה** (default יציאה).
   - Vehicle number: `inputmode="numeric"`. Typing auto-selects the last-used type (with a small "אוטומטי" hint), and you can override it.
   - Type chips in a wrapping grid. Tapping again unselects.
   - **אחר**: picking it shows an **optional** text field. If you type something (e.g. "קורקינט"), that text is saved as the type **and added to the vehicle-types list**, so it becomes a chip for everyone. If you leave it empty, the type is saved as "אחר".
   - Time: `HH:MM`, defaults to now and refreshes every minute while untouched. A "עכשיו" button resets it.
   - **שמור**: full width, 64 px.
   - Toast: "נשמר: יציאה · רכב 12 · גולף 4 · 10:42" with a **בטל** button for 5 s.
   - **בחוץ עכשיו (N)**: rows with number (or "ללא מספר"), type, time out, a live timer (`0:42`) that turns **orange after 60 min**, and a big **החזרה** button. The oldest rows are at the top.
3. **השכרות קודמות**: filter chips for day, number, type and action. Newest first, with date, time, action, number, type and logger. Tapping a row opens a bottom sheet to edit every field. The delete button opens an in-page confirm dialog.
4. **הערות**: a text area and "הוסף" (auto time + current day). The list shows the newest first. Tap a note to edit or delete it (in-page confirm).
5. **ייצוא לאקסל**: "כל הימים" or from/to date pickers. Shows the counts that will be exported. Download button.
6. **הגדרות**: vehicle types list (add, rename, reorder ↑↓, remove) and the logger name.
7. **סיום יום** dialog: end time (default now). Warns "עדיין בחוץ: 3 רכבים" and lists them. Buttons: "סיים בכל זאת" and "חזור".

---

## 8. Excel export (openpyxl)

Every sheet is `rightToLeft = True`, with a bold frozen header row, auto-fit widths and a date range in the filename (`yarkon_2026-11-27_2026-11-30.xlsx`).

| Sheet | Columns |
|---|---|
| **אירועים** | תאריך, יום, שעה, פעולה (יציאה/החזרה), מספר רכב, סוג רכב, רושם, נוצר, עודכן, מזהה |
| **השכרות** | תאריך, יום, מספר רכב, סוג רכב, שעת יציאה, שעת החזרה, משך (דקות), סטטוס (תקין / יציאה ללא החזרה / החזרה ללא יציאה), רושם יציאה, רושם החזרה |
| **ימים** | תאריך, יום, שעת התחלה, שעת סיום, מזג אוויר, סוג יום, נפתח ע״י |
| **הערות** | תאריך, שעה, הערה, רושם |

Times are real Excel time values, durations are numbers, and vehicle numbers are text. Soft-deleted rows are left out.

---

## 9. Deployment on your domain

### Cloudflare Tunnel (new tunnel `monitoring`)
Why a tunnel: it only makes outgoing connections, so there are no router ports, no static IP, no firewall changes and no exposed IP, and HTTPS comes from Cloudflare automatically. rgsafari.com is already on Cloudflare.

**Once, from the home PC (I do this; it's already signed in to Cloudflare):**
```powershell
cloudflared tunnel create monitoring
# DNS: creates CNAME  monitoring -> <tunnel-id>.cfargotunnel.com  (proxied) in the rgsafari.com zone
cloudflared tunnel route dns monitoring monitoring.rgsafari.com
```
DNS record, if done by hand (Cloudflare → rgsafari.com → DNS): `CNAME` · Name `monitoring` · Target `<tunnel-id>.cfargotunnel.com` · Proxy **on**.

**The connection runs with a token.** `cloudflared tunnel token monitoring` prints a secret token. It goes in `data\tunnel-token.txt`, which is git-ignored and **never pushed to GitHub**. The tunnel runs as:
```powershell
cloudflared --config deploy	unnel.yml tunnel --no-autoupdate run --url http://127.0.0.1:5050 --token-file data	unnel-token.txt
```
`--config deploy	unnel.yml` is required: without it cloudflared loads `~/.cloudflared/config.yml` (the golf-cart tunnel) and answers 404. Found and fixed during testing on 26.11. The DNS route was also made with an empty config for the same reason.

**Getting the token onto the safari PC:** `deploy\setup-safari-pc.ps1` first tries `cloudflared tunnel token monitoring`, which works if that PC is signed in to Cloudflare. If that fails, it asks you to paste the token. I'll give you the token in the chat, not on GitHub.

**Only one PC may run the tunnel at a time.** During testing tonight it runs on the home PC. Once it's installed on the safari PC, the home PC's copy is stopped.

### Running with Waitress
```powershell
git clone https://github.com/<you>/yarkon-rental-logger.git
cd yarkon-rental-logger
.\deploy\setup-safari-pc.ps1   # once: venv + requirements + tunnel token + autostart tasks
.\start.ps1                     # manual start: Waitress on 127.0.0.1:5050 + the tunnel
```
`serve.py`: `waitress.serve(app, host="127.0.0.1", port=5050, threads=8)`. `trusted_proxy` is set so the real client IP comes from `CF-Connecting-IP`.

### Auto-start at boot
`deploy/install-autostart.ps1` (run once as administrator on the safari PC; `setup-safari-pc.ps1` calls it) registers two Task Scheduler tasks, **"Rental Logger – server"** and **"Rental Logger – tunnel"**:
- Trigger: *At startup*, plus restart every 1 min on failure, with no time limit.
- They run even if nobody logs in.
- An uninstall switch removes them.

### Keeping the PC awake on logging days
`deploy/logging-day-power.ps1 -On` runs:
```powershell
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
powercfg /change monitor-timeout-ac 10     # screen may turn off; that's fine
```
`-Off` restores your normal values (they are saved first). If this is a laptop: keep it plugged in and set "When I close the lid" to "Do nothing" (Control Panel → Power Options). Also set Windows Update "active hours" to 07:00–23:00 so it won't restart during the day.

### Backups
A background thread in `serve.py` runs every hour. It uses SQLite's online backup API, which is safe while the app is writing, and writes `data/backups/yarkon_YYYY-MM-DD_HH00.db`. It keeps 14 days and also writes one backup at startup. An optional second copy can go to a folder you choose (`BACKUP_COPY_DIR` in `.env`).

### Home screen
`manifest.webmanifest` (name "יומן השכרות", RTL, standalone, theme color) + icons + `apple-touch-icon`. On iPhone: Share → "הוסף למסך הבית". On Android: menu → "Install app".

---

## 10. Test plan

**Automated (`python -m unittest`)**, with Flask test client and a temp DB:
- Sync idempotency: the same batch sent 3× → each event exists exactly once. Older `updated_at` doesn't overwrite newer.
- Start day twice for the same date (two "devices") → one row, the second joins.
- One-tap return: device A takes, B returns, A returns the same take → the second return is a `conflict`, with only one return stored.
- Offline replay: 5 ops with past times sent late in one batch → stored with **their** times, not the server time.
- Pairing (Python): normal pair, missed return, missed take, numberless take + one-tap return, same number twice in a day.
- The JS pairing runs against the same cases. A JSON fixture is shared, and I run it with a tiny check page or Node if available.
- Export: open the file with openpyxl, check the sheet names, Hebrew headers, `rightToLeft`, and the pairing rows and durations.

**Manual, on the home PC (me):**
- Two separate browser profiles logging at once; one returns what the other took. Both screens update within 5 s.
- DevTools "Offline": log 5 entries, reload the page (it still opens and the entries are still shown), go back online → all arrive exactly once with the right times.
- DevTools device mode at 360 px: no horizontal scroll, buttons 48 px or larger.
- Open the exported .xlsx and look at the Hebrew text and the השכרות sheet.

**On a real phone (you, tonight):** Wi-Fi off, open `https://monitoring.rgsafari.com`, start a test day, log, return, add it to the home screen, turn on airplane mode, log 2 entries, then turn airplane mode off. Afterwards I'll **wipe the test data** (one command: `python serve.py --reset-test-data`, which backs up first).

---

## 11. Build order (after approval)

1. **Priority 1** (tonight, about 3–4 h): DB + sync + snapshot → start of day and ניטור screens with toast/undo and out-now with one-tap return → outbox + service worker → tunnel live on the domain → tests for this part → you test on the phone.
2. **Priority 2**: Excel export + tests.
3. **Priority 3**: history with filters and the edit sheet.
4. **Priority 4**: notes, settings, backups, manifest, autostart scripts, README.

Everything is committed to its own git repo and pushed to a **new private GitHub repo `yarkon-rental-logger`** (you asked for this). Then you clone it on the safari PC.

---

## 12. Decisions (answered 26.11)

- Server: the **safari PC** (Windows 10), fully separate from the golf-cart system (see §1). The code goes to a new GitHub repo.
- Cloudflare Tunnel on **monitoring.rgsafari.com**, no login.
- "אחר": optional free text; a typed type becomes a new chip (see §7).
- Defaults I'm using (tell me if you want any changed):
  - A second one-tap return gets a message and isn't saved. A typed return for a vehicle that isn't out is saved and flagged.
  - Delete is a soft delete: kept in the DB, hidden in the app and the export.
  - Logging never goes past midnight.
  - Vehicle numbers are digits only (numeric keypad), stored as text.
  - Every logger can edit and delete every entry.
