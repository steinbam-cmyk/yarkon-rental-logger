"""Excel export: Hebrew headers, right-to-left sheets."""
import io
from collections import defaultdict

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import timeutil
from .pairing import pair_events

ACTION_HE = {"take": "יציאה", "return": "החזרה"}
STATUS_HE = {"ok": "תקין", "open": "יציאה ללא החזרה", "no_return": "יציאה ללא החזרה", "no_take": "החזרה ללא יציאה"}
HEADER_FILL = PatternFill("solid", fgColor="DDEBF7")
FLAG_FILL = PatternFill("solid", fgColor="FCE4D6")


def _date(s):
    d = timeutil.parse((s or "")[:10] + " 00:00")
    return d.date() if d else s


def _time(s):
    d = timeutil.parse(s)
    return d.time() if d else None


def _hhmm(s):
    """'HH:MM' -> time"""
    if not s:
        return None
    d = timeutil.parse("2000-01-01 " + s)
    return d.time() if d else s


def _sheet(wb, title, headers, rows, formats=None, flag_col=None):
    ws = wb.create_sheet(title)
    ws.sheet_view.rightToLeft = True
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = HEADER_FILL
        c.alignment = Alignment(horizontal="center")
    for r in rows:
        ws.append(r)
    ws.freeze_panes = "A2"
    formats = formats or {}
    for col_idx, fmt in formats.items():
        for row in ws.iter_rows(min_row=2, min_col=col_idx, max_col=col_idx):
            for c in row:
                c.number_format = fmt
    if flag_col is not None:
        for row in ws.iter_rows(min_row=2):
            if row[flag_col - 1].value and row[flag_col - 1].value != STATUS_HE["ok"]:
                for c in row:
                    c.fill = FLAG_FILL
    for i, h in enumerate(headers, start=1):
        width = max([len(str(h))] + [len(str(c.value)) for c in ws[get_column_letter(i)][1:200] if c.value is not None])
        ws.column_dimensions[get_column_letter(i)].width = min(max(width + 3, 9), 60)
    if rows:
        ws.auto_filter.ref = ws.dimensions
    return ws


def build_workbook(conn, date_from=None, date_to=None):
    where, args = [], []
    if date_from:
        where.append("date >= ?")
        args.append(date_from)
    if date_to:
        where.append("date <= ?")
        args.append(date_to)
    wd = (" WHERE " + " AND ".join(where)) if where else ""
    days = [dict(r) for r in conn.execute(f"SELECT * FROM days{wd} ORDER BY date", args)]
    ewhere = wd.replace("date", "day_date")
    ewhere = (ewhere + " AND " if ewhere else " WHERE ") + "deleted_at IS NULL"
    events = [dict(r) for r in conn.execute(
        f"SELECT * FROM events{ewhere} ORDER BY event_time, created_at, id", args)]
    nwhere = wd.replace("date", "day_date")
    nwhere = (nwhere + " AND " if nwhere else " WHERE ") + "deleted_at IS NULL"
    notes = [dict(r) for r in conn.execute(f"SELECT * FROM notes{nwhere} ORDER BY note_time", args)]
    weekday = {d["date"]: d["weekday"] for d in days}

    def wday(date):
        return weekday.get(date) or timeutil.weekday_he(date)

    wb = Workbook()
    wb.remove(wb.active)

    _sheet(wb, "אירועים",
           ["תאריך", "יום", "שעה", "פעולה", "מספר רכב", "סוג רכב", "רושם", "נוצר", "עודכן", "מזהה"],
           [[_date(e["day_date"]), wday(e["day_date"]), _time(e["event_time"]), ACTION_HE[e["action"]],
             e["vehicle_number"], e["vehicle_type"], e["logger_name"], e["created_at"], e["updated_at"], e["id"]]
            for e in events],
           formats={1: "DD/MM/YYYY", 3: "HH:MM"})

    by_day = defaultdict(list)
    for e in events:
        by_day[e["day_date"]].append(e)
    rrows = []
    for date in sorted(by_day):
        for r in pair_events(by_day[date]):
            t, ret = r["take"], r["ret"]
            dur = None
            if t and ret:
                dur = round((timeutil.parse(ret["event_time"]) - timeutil.parse(t["event_time"])).total_seconds() / 60)
            rrows.append([
                _date(date), wday(date),
                (t or {}).get("vehicle_number") or (ret or {}).get("vehicle_number"),
                (t or {}).get("vehicle_type") or (ret or {}).get("vehicle_type"),
                _time(t["event_time"]) if t else None,
                _time(ret["event_time"]) if ret else None,
                dur, STATUS_HE[r["status"]],
                (t or {}).get("logger_name"), (ret or {}).get("logger_name"),
            ])
    _sheet(wb, "השכרות",
           ["תאריך", "יום", "מספר רכב", "סוג רכב", "שעת יציאה", "שעת החזרה", "משך (דקות)", "סטטוס",
            "רושם יציאה", "רושם החזרה"],
           rrows, formats={1: "DD/MM/YYYY", 5: "HH:MM", 6: "HH:MM"}, flag_col=8)

    _sheet(wb, "ימים",
           ["תאריך", "יום", "שעת התחלה", "שעת סיום", "מזג אוויר", "סוג יום", "נפתח ע״י"],
           [[_date(d["date"]), d["weekday"], _hhmm(d["start_time"]), _hhmm(d["end_time"]),
             d["weather"], d["day_type"], d["logger_name"]] for d in days],
           formats={1: "DD/MM/YYYY", 3: "HH:MM", 4: "HH:MM"})

    _sheet(wb, "הערות", ["תאריך", "שעה", "הערה", "רושם"],
           [[_date(n["day_date"]), _time(n["note_time"]), n["text"], n["logger_name"]] for n in notes],
           formats={1: "DD/MM/YYYY", 2: "HH:MM"})

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
