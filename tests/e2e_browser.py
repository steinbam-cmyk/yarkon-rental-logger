"""Browser end-to-end check (needs: pip install playwright; playwright install chromium).
Starts its own server on a temp database, so real data is never touched.

  python tests/e2e_browser.py [--shots DIR]
"""
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time

from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 5077
BASE = f"http://localhost:{PORT}"
FAILS = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg, flush=True)
    if not cond:
        FAILS.append(msg)


def wait_port(port, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.2)
    raise RuntimeError("server did not start")


def wait_for(fn, timeout=12, step=0.25):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if fn():
                return True
        except Exception:
            pass
        time.sleep(step)
    return False


def main():
    shots = sys.argv[sys.argv.index("--shots") + 1] if "--shots" in sys.argv else None
    tmp = tempfile.mkdtemp()
    dbp = os.path.join(tmp, "e2e.db")
    env = dict(os.environ, PORT=str(PORT), DB_PATH=dbp)
    srv = subprocess.Popen([sys.executable, os.path.join(ROOT, "serve.py")], env=env, cwd=tmp,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        wait_port(PORT)
        db = lambda q: sqlite3.connect(dbp).execute(q).fetchall()
        with sync_playwright() as p:
            br = p.chromium.launch()
            mobile = dict(viewport={"width": 360, "height": 760}, device_scale_factor=2, is_mobile=True,
                          has_touch=True, locale="he-IL", timezone_id="Asia/Jerusalem")
            ctxA = br.new_context(**mobile)
            ctxB = br.new_context(**mobile)
            A = ctxA.new_page()
            B = ctxB.new_page()
            errors = []
            for pg in (A, B):
                pg.on("pageerror", lambda e: errors.append(str(e)))

            print("JS pairing = Python pairing")
            A.goto(BASE)
            with open(os.path.join(ROOT, "tests", "pairing_cases.json"), encoding="utf-8") as f:
                cases = json.load(f)
            got = A.evaluate("""cases => cases.map(c => pairEvents(c.events).map(r =>
                [r.take ? r.take.id : null, r.ret ? r.ret.id : null, r.status]))""", cases)
            for c, g in zip(cases, got):
                check(g == c["expect"], f"pairing case: {c['name']}")

            print("Start of day + join")
            check(A.is_visible("#screen-start"), "A sees start-of-day screen")
            A.fill("#st-name", "דנה")
            A.click("#st-weather .chip >> text=שמש")
            A.click("#st-go")
            check(A.is_visible("#tab-monitor"), "A in monitoring tab")
            check(wait_for(lambda: len(db("SELECT * FROM days")) == 1), "day row created on server")
            B.goto(BASE)
            B.fill("#st-name", "יוסי")
            check(wait_for(lambda: "הצטרף" in B.inner_text("#st-go")), "B is offered to join the existing day")
            B.click("#st-go")
            check(len(db("SELECT * FROM days")) == 1, "still one day row after B joins")
            if shots:
                A.screenshot(path=os.path.join(shots, "1-monitor-empty.png"), full_page=True)

            print("Take with auto type, toast, undo")
            A.fill("#f-num", "12")
            A.click("#f-types .chip >> text=רכב גולף 4")
            A.click("#f-save")
            toast = A.inner_text("#toast-text")
            check(toast.startswith("נשמר: יציאה · רכב 12 · גולף 4 · "), f"toast text: {toast}")
            check(A.input_value("#f-num") == "" and A.locator("#f-types .chip.on").count() == 0, "form reset after save")
            check(wait_for(lambda: len(db("SELECT * FROM events WHERE deleted_at IS NULL")) == 1), "take reached server")
            # auto-fill the type for a known number
            A.fill("#f-num", "12")
            check(A.locator("#f-types .chip.on").inner_text() == "רכב גולף 4", "type auto-filled from number")
            A.fill("#f-num", "")
            A.click("#f-num")
            # undo
            A.fill("#f-num", "77")
            A.click("#f-save")
            A.click("#toast-undo")
            check(wait_for(lambda: db("SELECT COUNT(*) FROM events WHERE vehicle_number='77' AND deleted_at IS NULL")[0][0] == 0),
                  "undo removed the entry")

            print("Other type: free text becomes a chip")
            A.fill("#f-num", "40")
            A.click("#f-types .chip >> text=אחר")
            A.fill("#f-other", "קורקינט")
            A.click("#f-save")
            check(wait_for(lambda: db("SELECT vehicle_type FROM events WHERE vehicle_number='40'") == [("קורקינט",)]), "typed type saved")
            check(wait_for(lambda: B.locator("#f-types .chip >> text=קורקינט").count() == 1, timeout=12), "new type chip appears on B")

            print("Multi-user: B sees A's take and returns it")
            check(wait_for(lambda: B.locator(".out-row >> text=12").count() == 1, timeout=12), "B sees vehicle 12 out within ~5s")
            # numberless take on B
            B.click("#f-save")
            check(wait_for(lambda: A.locator(".out-num.none").count() == 1, timeout=12), "A sees B's numberless take")
            # A goes offline (stale screen), B returns 12, then A taps return too
            ctxA.set_offline(True)
            B.locator(".out-row", has_text="12").locator("button").click()
            check("החזרה · רכב 12" in B.inner_text("#toast-text"), "B one-tap return toast")
            A.locator(".out-row", has_text="12").locator("button").click()
            check(A.is_visible("#pending") and "1" in A.inner_text("#pending"), "A shows 1 unsent entry while offline")
            ctxA.set_offline(False)
            A.evaluate("window.dispatchEvent(new Event('online'))")
            check(wait_for(lambda: "כבר הוחזר" in A.inner_text("#toast-text"), timeout=15), "A gets 'already returned' message")
            check(db("SELECT COUNT(*) FROM events WHERE action='return' AND deleted_at IS NULL")[0][0] == 1, "only one return stored")
            check(wait_for(lambda: A.locator(".out-row >> text=12").count() == 0), "12 no longer out on A")
            check(wait_for(lambda: not A.is_visible("#pending")), "A has nothing pending")

            print("Offline: 5 entries + reload, then back online")
            ctxB.set_offline(True)
            times = ["13:01", "13:02", "13:03", "13:04", "13:05"]
            for i, t in enumerate(times):
                B.fill("#f-num", str(50 + i))
                B.fill("#f-time", t)
                B.dispatch_event("#f-time", "input")
                B.click("#f-save")
            check("5 ממתינים" in B.inner_text("#pending"), "B shows 5 pending")
            B.reload()
            check(B.locator(".out-row >> text=54").count() == 1, "after offline reload the page opens and entries are shown")
            check("5 ממתינים" in B.inner_text("#pending"), "still 5 pending after reload")
            ctxB.set_offline(False)
            B.evaluate("window.dispatchEvent(new Event('online'))")
            check(wait_for(lambda: db("SELECT COUNT(*) FROM events WHERE vehicle_number BETWEEN '50' AND '54'")[0][0] == 5, timeout=20),
                  "5 entries arrived")
            rows = db("SELECT vehicle_number, substr(event_time, 12, 5) FROM events WHERE vehicle_number BETWEEN '50' AND '54' ORDER BY vehicle_number")
            check([r[1] for r in rows] == times, f"offline entries kept their times: {rows}")
            B.evaluate("flush()")
            time.sleep(1.5)
            check(db("SELECT COUNT(*) FROM events WHERE vehicle_number BETWEEN '50' AND '54'")[0][0] == 5, "no duplicates after retry")

            print("History, edit, notes, export")
            A.click("#tabs button[data-tab=history]")
            check(wait_for(lambda: A.locator(".h-row").count() >= 8), "history lists entries")
            A.locator(".h-row", has_text="54").first.click()
            A.fill("#modal-body input[inputmode=numeric]", "64")
            A.click("#modal-body .btn.primary")
            check(wait_for(lambda: db("SELECT COUNT(*) FROM events WHERE vehicle_number='64'")[0][0] == 1), "edit saved")
            A.locator(".h-row", has_text="64").first.click()
            A.click("#modal-body .btn.danger")
            A.click("#modal-body .btn.danger.fill")
            check(wait_for(lambda: db("SELECT COUNT(*) FROM events WHERE vehicle_number='64' AND deleted_at IS NOT NULL")[0][0] == 1),
                  "delete via in-page confirm")
            A.fill("#h-num", "12")
            check(wait_for(lambda: A.locator(".h-row").count() == 2), "number filter shows 2 rows for 12")
            if shots:
                A.screenshot(path=os.path.join(shots, "3-history.png"), full_page=True)
            # paired view
            A.click("#h-mode button[data-v=pairs]")
            check(wait_for(lambda: A.locator(".p-row").count() == 1), "pairs view: one rental for vehicle 12")
            check("הוחזר" in A.inner_text(".p-row") and "←" in A.inner_text(".p-row"), "pairs row shows out -> back and status")
            check(not A.is_visible("#h-action"), "action filter hidden in pairs view")
            A.locator(".p-row").first.click()
            check(A.locator("#modal-body .ev-line").count() == 2, "rental sheet shows take and return")
            A.click("#modal-body .btn.ghost")
            A.fill("#h-num", "")
            check(wait_for(lambda: A.locator(".p-row").count() == 7), "pairs view lists all 7 rentals")
            if shots:
                A.screenshot(path=os.path.join(shots, "4-pairs.png"), full_page=True)
            # per-vehicle view
            A.click("#h-mode button[data-v=vehicles]")
            check(wait_for(lambda: A.locator(".v-group").count() >= 7), "vehicles view groups per vehicle")
            A.locator(".v-head", has_text="12").first.click()
            check(A.locator(".v-group", has_text="12").first.locator(".p-row").count() == 1, "vehicle group expands to its rentals")
            if shots:
                A.screenshot(path=os.path.join(shots, "5-vehicles.png"), full_page=True)
            A.click("#h-mode button[data-v=events]")
            A.click("#tabs button[data-tab=notes]")
            A.fill("#n-text", "קבוצה של 20 מחברה")
            A.click("#n-add")
            check(wait_for(lambda: db("SELECT text FROM notes") == [("קבוצה של 20 מחברה",)]), "note saved")
            check(wait_for(lambda: B.evaluate("viewNotes(S.day).length") == 1, timeout=12), "B gets the note")
            A.click("#tabs button[data-tab=export]")
            with A.expect_download() as dl:
                A.click("#x-go")
            path = os.path.join(tmp, "export.xlsx")
            dl.value.save_as(path)
            from openpyxl import load_workbook
            wb = load_workbook(path)
            check(wb.sheetnames == ["אירועים", "השכרות", "ימים", "הערות"], "export sheets")
            rent = [[c.value for c in r] for r in wb["השכרות"].iter_rows(min_row=2)]
            r12 = [r for r in rent if r[2] == "12"]
            check(len(r12) == 1 and r12[0][7] == "תקין", f"vehicle 12 paired in export: {r12}")

            print("Layout at 360px")
            A.click("#tabs button[data-tab=monitor]")
            sw = A.evaluate("document.documentElement.scrollWidth")
            check(sw <= 360, f"no horizontal scroll (scrollWidth={sw})")
            small = A.evaluate("""[...document.querySelectorAll('#tab-monitor button, #tabs button')]
                .filter(b => b.offsetParent && b.getBoundingClientRect().height < 48).map(b => b.textContent)""")
            check(not small, f"all buttons >= 48px tall {small}")
            if shots:
                A.screenshot(path=os.path.join(shots, "2-monitor.png"), full_page=True)

            print("End of day warns about vehicles out")
            A.click("#menu-btn")
            A.click("#menu [data-m=end]")
            check("עדיין בחוץ" in A.inner_text("#modal-body"), "end-day warning lists vehicles out")
            A.click("#modal-body .btn.danger.fill")
            check(wait_for(lambda: db("SELECT end_time IS NOT NULL FROM days")[0][0] == 1), "end time saved")
            check(A.is_visible("#screen-start"), "back to start screen")

            check(not errors, f"no JS errors {errors}")
            br.close()
    finally:
        srv.terminate()
        try:
            out = srv.communicate(timeout=5)[0].decode("utf-8", "replace")
        except Exception:
            out = ""
        if FAILS:
            print(out[-3000:])
    print(f"\n{len(FAILS)} failure(s)" if FAILS else "\nALL BROWSER CHECKS PASSED")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
