"""Start the Rental Logger with Waitress, plus an hourly backup of the database.

  python serve.py                  run the server (port from PORT, default 5050)
  python serve.py --backup-now     write one backup and exit
  python serve.py --reset-test-data  back up, then delete all days/events/notes (keeps vehicle types)
"""
import argparse
import glob
import os
import shutil
import socket
import sqlite3
import sys
import threading
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from app import create_app, db, timeutil  # noqa: E402


def load_env():
    path = os.path.join(ROOT, ".env")
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def db_path():
    return os.environ.get("DB_PATH") or os.path.join(ROOT, "data", "yarkon.db")


def backup_dir():
    return os.path.join(os.path.dirname(db_path()), "backups")


def backup_now(tag=""):
    src_path = db_path()
    if not os.path.exists(src_path):
        return None
    os.makedirs(backup_dir(), exist_ok=True)
    stamp = timeutil.now().strftime("%Y-%m-%d_%H%M")
    dest = os.path.join(backup_dir(), f"yarkon_{stamp}{tag}.db")
    src = sqlite3.connect(src_path)
    dst = sqlite3.connect(dest)
    try:
        src.backup(dst)  # safe while the app is writing
    finally:
        dst.close()
        src.close()
    copy_dir = os.environ.get("BACKUP_COPY_DIR")
    if copy_dir:
        try:
            os.makedirs(copy_dir, exist_ok=True)
            shutil.copy2(dest, os.path.join(copy_dir, "yarkon_latest.db"))
        except OSError as exc:
            print(f"[backup] copy to BACKUP_COPY_DIR failed: {exc}", flush=True)
    # keep 14 days
    cutoff = time.time() - 14 * 86400
    for f in glob.glob(os.path.join(backup_dir(), "yarkon_*.db")):
        if os.path.getmtime(f) < cutoff:
            try:
                os.remove(f)
            except OSError:
                pass
    return dest


def backup_loop():
    while True:
        try:
            dest = backup_now()
            if dest:
                print(f"[backup] {dest}", flush=True)
        except Exception as exc:
            print(f"[backup] FAILED: {exc}", flush=True)
        time.sleep(3600)


def port_free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def main():
    load_env()
    ap = argparse.ArgumentParser()
    ap.add_argument("--backup-now", action="store_true")
    ap.add_argument("--reset-test-data", action="store_true")
    args = ap.parse_args()

    if args.backup_now:
        print(backup_now() or "No database yet.")
        return
    if args.reset_test_data:
        if not os.path.exists(db_path()):
            print("No database yet, nothing to reset.")
            return
        dest = backup_now("_before-reset")
        print(f"Backup written: {dest}")
        conn = db.connect(db_path())
        n = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("days", "events", "notes")}
        conn.execute("BEGIN IMMEDIATE")
        for t in ("events", "notes", "days"):
            conn.execute(f"DELETE FROM {t}")
        db.bump_version(conn)
        conn.execute("COMMIT")
        conn.close()
        print(f"Deleted: {n['days']} days, {n['events']} events, {n['notes']} notes. Vehicle types kept.")
        print("Tell every logger to reload the page (old data stays on a phone only until it reloads).")
        return

    port = int(os.environ.get("PORT", "5050"))
    if not port_free(port):
        print(f"ERROR: port {port} is already in use. Is the logger already running? "
              f"(Set PORT in .env to use another port.)")
        sys.exit(1)
    from waitress import serve
    app = create_app(db_path())
    threading.Thread(target=backup_loop, daemon=True).start()
    print(f"Rental Logger running on http://127.0.0.1:{port}  (database: {db_path()})", flush=True)
    serve(app, host="127.0.0.1", port=port, threads=8, ident="rental-logger",
          trusted_proxy="127.0.0.1", trusted_proxy_headers="x-forwarded-for x-forwarded-proto",
          clear_untrusted_proxy_headers=True)


if __name__ == "__main__":
    main()
