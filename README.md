# Yarkon Rental Logger

A mobile web app (Hebrew, RTL) for logging golf-cart and buggy rentals at a stand: every vehicle going out and coming back.
It is for data collection only; analysis happens in Excel.

- Live address: **https://monitoring.rgsafari.com** (no login: anyone with the link can use it)
- Stack: Python + Flask + Waitress, SQLite (WAL), one HTML page with vanilla JS (no build step), openpyxl for the Excel export.
- Saves on the phone first (offline queue), then sends to the server in the background and retries until it succeeds.
- Everyone sees everyone's entries within about 5 seconds.

It is **completely separate from the golf-cart system**: its own folder, `.venv`, database (`data\yarkon.db`), port (**5050**), Cloudflare tunnel (`monitoring`) and Task Scheduler tasks. It never reads or changes `~\.cloudflared\config.yml`.

---

## Install on the safari PC (one time)

1. **Get the code.** In PowerShell:
   ```powershell
   cd $HOME
   git clone https://github.com/steinbam-cmyk/yarkon-rental-logger.git
   cd yarkon-rental-logger
   ```
   (No git? On GitHub open the repo, then **Code → Download ZIP**, unzip to `C:\Users\<you>\yarkon-rental-logger`.)

2. **Have the tunnel token ready.** It is *not* on GitHub. Copy the file `data\tunnel-token.txt` from the home PC (USB or email to yourself) into the same place here, **or** just paste its content when the setup asks.

3. **Stop the home PC copy** if it is still running (close its two windows, or stop the tasks there). Only **one** PC may run the `monitoring` tunnel, otherwise phones get split between two databases.

4. **Run the setup**, in PowerShell opened with **Run as administrator** (so autostart is installed too):
   ```powershell
   cd $HOME\yarkon-rental-logger
   powershell -ExecutionPolicy Bypass -File .\deploy\setup-safari-pc.ps1
   ```
   It creates `.venv`, installs the requirements, runs the tests, saves the token, and installs two Task Scheduler tasks, **"Rental Logger - server"** and **"Rental Logger - tunnel"**. These start at every boot, even if nobody logs in, and restart on failure.

5. Open **https://monitoring.rgsafari.com** on a phone with Wi-Fi off.

Needs: Python 3.10+ and `cloudflared` (already installed on the safari PC for the golf-cart tunnel; otherwise `winget install --id Cloudflare.cloudflared`).

## Everyday commands

| What | Command (in the project folder) |
|---|---|
| Start by hand (if autostart is not installed) | `.\start.ps1` (opens two windows: keep them open) |
| Stop and remove autostart | `.\deploy\install-autostart.ps1 -Remove` (as admin) |
| Logging day: never sleep | `.\deploy\logging-day-power.ps1 -On` (and `-Off` afterwards) |
| Backup now | `.\.venv\Scripts\python.exe serve.py --backup-now` |
| Wipe test data (backs up first) | `.\.venv\Scripts\python.exe serve.py --reset-test-data` |
| Run tests | `.\.venv\Scripts\python.exe -m unittest` |
| Browser end-to-end test | `.\.venv\Scripts\python.exe tests\e2e_browser.py` (needs `pip install playwright` + `playwright install chromium`) |

**Laptop as server:** keep it plugged in, set "When I close the lid" to "Do nothing", and set Windows Update active hours to 07:00–23:00.

## Data and backups

- Database: `data\yarkon.db` (one file).
- Every hour (and at startup), a safe copy goes to `data\backups\yarkon_YYYY-MM-DD_HHMM.db`. Copies are kept for 14 days.
- Optional: set `BACKUP_COPY_DIR=` in `.env` (e.g. a OneDrive folder) to also keep the latest copy there.
- Logs: `data\logs\`.
- Deleting in the app is a *soft delete*: the row stays in the database and is hidden in the app and the export.

## Phones

- Open the address and enter your name on the start-of-day screen (it is remembered).
- **Home screen:** iPhone Safari → Share → "הוסף למסך הבית"; Android Chrome → ⋮ → "Install app" / "Add to Home screen".
- The top bar shows 🟢 מחובר / 🟠 אין חיבור and "N ממתינים לשליחה". Entries are kept on the phone until the server confirms them, even across a reload.

## How it works (short)

- Every entry gets a UUID on the phone and keeps the time from the form. Retries are idempotent, so nothing is duplicated.
- Raw take/return events are stored. Pairing (take → next return of the same vehicle, or the exact take for one-tap returns) happens only when reading or exporting: `app/pairing.py` and its JS twin in `static/app.js`. Both are tested against `tests/pairing_cases.json`.
- A second one-tap return of the same vehicle is refused with a message. A typed return for a vehicle that isn't out is saved and flagged in the export.
- Excel sheets: אירועים (raw), השכרות (pairs + duration + flags), ימים, הערות. All are right-to-left.

## Cloudflare details

- Tunnel `monitoring` (id `adf528d0-01b1-4d6a-8ed2-1055a5fdc9f1`), DNS: `CNAME monitoring → adf528d0-01b1-4d6a-8ed2-1055a5fdc9f1.cfargotunnel.com` (proxied).
- Run command (what `deploy\run-tunnel.ps1` does):
  `cloudflared --config deploy\tunnel.yml tunnel --no-autoupdate run --url http://127.0.0.1:5050 --token-file data\tunnel-token.txt`
  The `--config deploy\tunnel.yml` part matters: without it cloudflared would load the golf-cart `config.yml`.
- When you change files in `static\`, bump the `?v=` number in `index.html` and `sw.js` (and the cache name in `sw.js`), so phones load the new version.
