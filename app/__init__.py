"""Yarkon Rental Logger - Flask app."""
import os
from contextlib import closing

from flask import Flask, Response, jsonify, request, send_from_directory

from . import db, timeutil
from .export import build_workbook
from .sync import apply_ops

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "static")


def create_app(db_path=None):
    app = Flask(__name__, static_folder=None)
    app.config["DB_PATH"] = db_path or os.environ.get("DB_PATH") or os.path.join(ROOT, "data", "yarkon.db")
    app.config["JSON_AS_ASCII"] = False
    app.json.ensure_ascii = False
    db.init_db(app.config["DB_PATH"])

    def conn():
        return closing(db.connect(app.config["DB_PATH"]))

    @app.after_request
    def headers(resp):
        if request.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        else:
            resp.headers["Cache-Control"] = "no-cache"  # revalidate, so updates reach phones
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp

    # ---------- static ----------
    @app.get("/")
    def index():
        return send_from_directory(STATIC, "index.html")

    @app.get("/sw.js")
    def sw():
        resp = send_from_directory(STATIC, "sw.js")
        resp.headers["Service-Worker-Allowed"] = "/"
        return resp

    @app.get("/manifest.webmanifest")
    def manifest():
        return send_from_directory(STATIC, "manifest.webmanifest", mimetype="application/manifest+json")

    @app.get("/static/<path:name>")
    def static_file(name):
        return send_from_directory(STATIC, name)

    @app.get("/healthz")
    def healthz():
        return "ok"

    # ---------- api ----------
    @app.get("/api/snapshot")
    def snapshot():
        date = request.args.get("date") or timeutil.today_str()
        with conn() as c:
            version = db.get_version(c)
            etag = f'"{version}-{date}"'
            if request.headers.get("If-None-Match") == etag:
                return Response(status=304, headers={"ETag": etag})
            day = c.execute("SELECT * FROM days WHERE date=?", (date,)).fetchone()
            events = [dict(r) for r in c.execute(
                "SELECT id, day_date, action, vehicle_number, vehicle_type, event_time, return_of, logger_name, "
                "client_updated_at, created_at, updated_at FROM events "
                "WHERE day_date=? AND deleted_at IS NULL ORDER BY event_time, created_at, id", (date,))]
            notes = [dict(r) for r in c.execute(
                "SELECT id, day_date, note_time, text, logger_name, client_updated_at, created_at, updated_at "
                "FROM notes WHERE day_date=? AND deleted_at IS NULL ORDER BY note_time DESC", (date,))]
            # type most recently used with each number (any day, any logger)
            last_type = {r["vehicle_number"]: r["vehicle_type"] for r in c.execute(
                "SELECT vehicle_number, vehicle_type FROM events WHERE deleted_at IS NULL "
                "AND vehicle_number IS NOT NULL AND vehicle_type IS NOT NULL "
                "ORDER BY event_time, created_at")}
            days = [dict(r) for r in c.execute("SELECT date, weekday, start_time, end_time FROM days ORDER BY date DESC")]
            data = {
                "version": version, "date": date, "server_time": timeutil.now_str(),
                "day": dict(day) if day else None, "events": events, "notes": notes,
                "vehicle_types": db.get_vehicle_types(c), "last_type_by_number": last_type, "days": days,
            }
        resp = jsonify(data)
        resp.headers["ETag"] = etag
        return resp

    @app.post("/api/sync")
    def sync():
        body = request.get_json(silent=True) or {}
        ops = body.get("ops") or []
        if not isinstance(ops, list) or len(ops) > 500:
            return jsonify({"error": "bad ops"}), 400
        with conn() as c:
            results = apply_ops(c, ops)
            version = db.get_version(c)
        return jsonify({"results": results, "version": version})

    @app.get("/api/events")
    def events():
        where, args = ["deleted_at IS NULL"], []
        for key, col in (("date", "day_date"), ("number", "vehicle_number"), ("type", "vehicle_type"),
                         ("action", "action")):
            v = request.args.get(key)
            if v:
                where.append(f"{col}=?")
                args.append(v)
        limit = min(int(request.args.get("limit") or 2000), 10000)
        with conn() as c:
            rows = [dict(r) for r in c.execute(
                "SELECT id, day_date, action, vehicle_number, vehicle_type, event_time, return_of, logger_name, "
                "client_updated_at, created_at, updated_at FROM events WHERE " + " AND ".join(where) +
                " ORDER BY event_time DESC, created_at DESC LIMIT ?", (*args, limit))]
        return jsonify({"events": rows})

    @app.get("/api/export.xlsx")
    def export():
        dfrom = request.args.get("from") or None
        dto = request.args.get("to") or None
        with conn() as c:
            data = build_workbook(c, dfrom, dto)
        if dfrom or dto:
            name = f"yarkon_{dfrom or 'start'}_{dto or 'end'}.xlsx"
        else:
            name = f"yarkon_all_{timeutil.today_str()}.xlsx"
        return Response(data, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    return app
