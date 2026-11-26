import json
import os
import sqlite3

DEFAULT_VEHICLE_TYPES = [
    "רכב גולף 4", "רכב גולף 6", "באגי יחיד", "באגי זוגי",
    "באגי 4", "באגי 6", "אופניים", "אחר",
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS days (
    date TEXT PRIMARY KEY,
    weekday TEXT,
    start_time TEXT,
    end_time TEXT,
    weather TEXT,
    day_type TEXT,
    logger_name TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY,
    day_date TEXT NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('take', 'return')),
    vehicle_number TEXT,
    vehicle_type TEXT,
    event_time TEXT NOT NULL,
    return_of TEXT,
    logger_name TEXT,
    device_id TEXT,
    client_updated_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_events_day ON events(day_date, event_time);
CREATE INDEX IF NOT EXISTS ix_events_num ON events(vehicle_number, event_time);
CREATE INDEX IF NOT EXISTS ix_events_return_of ON events(return_of);
CREATE TABLE IF NOT EXISTS notes (
    id TEXT PRIMARY KEY,
    day_date TEXT NOT NULL,
    note_time TEXT NOT NULL,
    text TEXT NOT NULL DEFAULT '',
    logger_name TEXT,
    device_id TEXT,
    client_updated_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def connect(path):
    conn = sqlite3.connect(path, timeout=10, isolation_level=None)  # autocommit; explicit BEGIN
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = connect(path)
    try:
        conn.executescript(SCHEMA)
        conn.execute(
            "INSERT OR IGNORE INTO settings(key, value) VALUES ('vehicle_types', ?)",
            (json.dumps(DEFAULT_VEHICLE_TYPES, ensure_ascii=False),),
        )
        conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES ('data_version', '0')")
    finally:
        conn.close()


def get_setting(conn, key, default=None):
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn, key, value):
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


def get_vehicle_types(conn):
    return json.loads(get_setting(conn, "vehicle_types", "[]"))


def bump_version(conn):
    conn.execute(
        "UPDATE settings SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) WHERE key='data_version'"
    )


def get_version(conn):
    return int(get_setting(conn, "data_version", "0"))
