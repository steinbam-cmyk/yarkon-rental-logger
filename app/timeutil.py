"""All times are Asia/Jerusalem local time, stored as 'YYYY-MM-DD HH:MM:SS' strings."""
from datetime import datetime, date
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Jerusalem")
FMT = "%Y-%m-%d %H:%M:%S"

WEEKDAYS_HE = ["שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת", "ראשון"]  # index = date.weekday()


def now():
    return datetime.now(TZ).replace(tzinfo=None)


def now_str():
    return now().strftime(FMT)


def today_str():
    return now().strftime("%Y-%m-%d")


def weekday_he(date_str):
    return WEEKDAYS_HE[date.fromisoformat(date_str).weekday()]


def parse(ts):
    """Parse 'YYYY-MM-DD HH:MM[:SS]' (or with 'T'). Returns naive datetime or None."""
    if not ts:
        return None
    ts = str(ts).replace("T", " ").strip()
    for fmt in (FMT, "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(ts[:19] if fmt == FMT else ts[:16], fmt)
        except ValueError:
            continue
    return None


def normalize(ts):
    d = parse(ts)
    return d.strftime(FMT) if d else None
