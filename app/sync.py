"""Apply outbox operations from phones. Every op is idempotent: sending the
same batch again changes nothing."""
import json
import sqlite3

from . import db, timeutil
from .pairing import is_take_closed

ACTION_HE = {"take": "יציאה", "return": "החזרה"}


def _s(v, maxlen=200):
    if v is None:
        return None
    v = str(v).strip()
    return v[:maxlen] if v else None


def _newer(incoming, existing):
    """Last write wins on the client's updated_at; ties go to the incoming write."""
    return (incoming or "") >= (existing or "")


def day_events(conn, day_date):
    return [dict(r) for r in conn.execute(
        "SELECT * FROM events WHERE day_date=? AND deleted_at IS NULL", (day_date,))]


def _ensure_day(conn, day_date, logger_name, now):
    conn.execute(
        "INSERT OR IGNORE INTO days(date, weekday, start_time, logger_name, created_at, updated_at) "
        "VALUES (?, ?, NULL, ?, ?, ?)",
        (day_date, timeutil.weekday_he(day_date), logger_name, now, now),
    )


def op_day_upsert(conn, d, now):
    date = _s(d.get("date"), 10)
    timeutil.parse(date + " 00:00")  # validates
    cur = conn.execute(
        "INSERT OR IGNORE INTO days(date, weekday, start_time, weather, day_type, logger_name, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (date, _s(d.get("weekday"), 10) or timeutil.weekday_he(date), _s(d.get("start_time"), 5),
         _s(d.get("weather"), 20), _s(d.get("day_type"), 20), _s(d.get("logger_name"), 60), now, now),
    )
    if cur.rowcount == 0:
        # day already exists (another logger started it, or auto-created): join it,
        # only fill fields that are still empty
        conn.execute(
            "UPDATE days SET start_time=COALESCE(start_time, ?), weather=COALESCE(weather, ?), "
            "day_type=COALESCE(day_type, ?), logger_name=COALESCE(logger_name, ?), updated_at=? WHERE date=?",
            (_s(d.get("start_time"), 5), _s(d.get("weather"), 20), _s(d.get("day_type"), 20),
             _s(d.get("logger_name"), 60), now, date),
        )
        return {"status": "ok", "joined": True}
    return {"status": "ok"}


def op_day_update(conn, d, now):
    date = _s(d.get("date"), 10)
    _ensure_day(conn, date, _s(d.get("logger_name"), 60), now)
    fields = {}
    for k, n in (("weekday", 10), ("start_time", 5), ("end_time", 5), ("weather", 20), ("day_type", 20)):
        if k in d:
            fields[k] = _s(d.get(k), n)
    if fields:
        sets = ", ".join(f"{k}=?" for k in fields)
        conn.execute(f"UPDATE days SET {sets}, updated_at=? WHERE date=?", (*fields.values(), now, date))
    return {"status": "ok"}


def op_event_upsert(conn, d, now):
    eid = _s(d.get("id"), 64)
    if not eid:
        return {"status": "rejected", "message": "missing id"}
    action = d.get("action") if d.get("action") in ("take", "return") else "take"
    day_date = _s(d.get("day_date"), 10)
    event_time = timeutil.normalize(d.get("event_time"))
    if not day_date and event_time:
        day_date = event_time[:10]
    if not event_time:
        event_time = (day_date or timeutil.today_str()) + now[10:]
    if not day_date:
        day_date = event_time[:10]
    row = {
        "id": eid, "day_date": day_date, "action": action,
        "vehicle_number": _s(d.get("vehicle_number"), 20),
        "vehicle_type": _s(d.get("vehicle_type"), 60),
        "event_time": event_time,
        "return_of": _s(d.get("return_of"), 64),
        "logger_name": _s(d.get("logger_name"), 60),
        "device_id": _s(d.get("device_id"), 64),
        "client_updated_at": _s(d.get("client_updated_at"), 30) or now,
    }
    existing = conn.execute("SELECT * FROM events WHERE id=?", (eid,)).fetchone()
    if existing is not None:
        if not _newer(row["client_updated_at"], existing["client_updated_at"]):
            return {"status": "ok", "stale": True}
        conn.execute(
            "UPDATE events SET day_date=?, action=?, vehicle_number=?, vehicle_type=?, event_time=?, "
            "return_of=?, logger_name=COALESCE(?, logger_name), client_updated_at=?, updated_at=? WHERE id=?",
            (row["day_date"], row["action"], row["vehicle_number"], row["vehicle_type"], row["event_time"],
             row["return_of"], row["logger_name"], row["client_updated_at"], now, eid),
        )
        _ensure_day(conn, row["day_date"], row["logger_name"], now)
        return {"status": "ok"}

    # new event
    if action == "return" and row["return_of"]:
        closer = is_take_closed(day_events(conn, day_date), row["return_of"])
        if closer is not None:
            who = closer.get("logger_name")
            num = row["vehicle_number"]
            msg = (f"רכב {num}" if num else "הרכב") + " כבר הוחזר"
            if who:
                msg += f" ע״י {who}"
            msg += f" ב-{closer['event_time'][11:16]}"
            return {"status": "conflict", "message": msg}
    _ensure_day(conn, day_date, row["logger_name"], now)
    conn.execute(
        "INSERT INTO events(id, day_date, action, vehicle_number, vehicle_type, event_time, return_of, "
        "logger_name, device_id, client_updated_at, created_at, updated_at) "
        "VALUES (:id, :day_date, :action, :vehicle_number, :vehicle_type, :event_time, :return_of, "
        ":logger_name, :device_id, :client_updated_at, :now, :now)",
        {**row, "now": now},
    )
    return {"status": "ok"}


def _soft_delete(conn, table, d, now):
    rid = _s(d.get("id"), 64)
    conn.execute(f"UPDATE {table} SET deleted_at=?, updated_at=? WHERE id=? AND deleted_at IS NULL",
                 (now, now, rid))
    return {"status": "ok"}


def op_note_upsert(conn, d, now):
    nid = _s(d.get("id"), 64)
    if not nid:
        return {"status": "rejected", "message": "missing id"}
    note_time = timeutil.normalize(d.get("note_time")) or now
    day_date = _s(d.get("day_date"), 10) or note_time[:10]
    text = (d.get("text") or "")[:5000]
    cu = _s(d.get("client_updated_at"), 30) or now
    existing = conn.execute("SELECT client_updated_at FROM notes WHERE id=?", (nid,)).fetchone()
    if existing is not None:
        if not _newer(cu, existing["client_updated_at"]):
            return {"status": "ok", "stale": True}
        conn.execute("UPDATE notes SET day_date=?, note_time=?, text=?, client_updated_at=?, updated_at=? WHERE id=?",
                     (day_date, note_time, text, cu, now, nid))
    else:
        conn.execute(
            "INSERT INTO notes(id, day_date, note_time, text, logger_name, device_id, client_updated_at, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (nid, day_date, note_time, text, _s(d.get("logger_name"), 60), _s(d.get("device_id"), 64), cu, now, now),
        )
    return {"status": "ok"}


def op_types_set(conn, d, now):
    types = [t for t in (_s(x, 60) for x in (d.get("types") or [])) if t]
    seen, clean = set(), []
    for t in types:
        if t not in seen:
            seen.add(t)
            clean.append(t)
    if "אחר" not in seen:
        clean.append("אחר")
    db.set_setting(conn, "vehicle_types", json.dumps(clean, ensure_ascii=False))
    return {"status": "ok"}


def op_types_add(conn, d, now):
    name = _s(d.get("name"), 60)
    if not name:
        return {"status": "ok"}
    types = db.get_vehicle_types(conn)
    if name not in types:
        # keep 'אחר' last
        if types and types[-1] == "אחר":
            types.insert(len(types) - 1, name)
        else:
            types.append(name)
        db.set_setting(conn, "vehicle_types", json.dumps(types, ensure_ascii=False))
    return {"status": "ok"}


OPS = {
    "day.upsert": op_day_upsert,
    "day.update": op_day_update,
    "event.upsert": op_event_upsert,
    "event.delete": lambda c, d, n: _soft_delete(c, "events", d, n),
    "note.upsert": op_note_upsert,
    "note.delete": lambda c, d, n: _soft_delete(c, "notes", d, n),
    "types.set": op_types_set,
    "types.add": op_types_add,
}


def apply_ops(conn, ops):
    results = []
    for op in ops:
        op_id = op.get("op_id")
        fn = OPS.get(op.get("type"))
        if fn is None:
            results.append({"op_id": op_id, "status": "rejected", "message": "unknown op"})
            continue
        now = timeutil.now_str()
        try:
            conn.execute("BEGIN IMMEDIATE")
            res = fn(conn, op.get("data") or {}, now)
            if res.get("status") == "ok" and not res.get("stale"):
                db.bump_version(conn)
            conn.execute("COMMIT")
        except sqlite3.OperationalError as exc:  # e.g. database locked: phone keeps it and retries
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            res = {"status": "retry", "message": str(exc)}
        except Exception as exc:  # bad data: one bad op must not block the others
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            res = {"status": "rejected", "message": f"{type(exc).__name__}: {exc}"}
        res["op_id"] = op_id
        results.append(res)
    return results
