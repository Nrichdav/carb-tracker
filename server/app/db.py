"""SQLite storage. One file, easy to back up."""
import json
import sqlite3

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  role TEXT NOT NULL CHECK (role IN ('user','caretaker')),
  pw_hash TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tokens (
  token TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS meals (
  id INTEGER PRIMARY KEY,
  client_id TEXT NOT NULL UNIQUE,
  ts INTEGER NOT NULL,
  meal_type TEXT,
  name TEXT NOT NULL,
  items TEXT NOT NULL DEFAULT '[]',
  carbs REAL NOT NULL,
  carbs_low REAL,
  carbs_high REAL,
  confidence TEXT,
  source TEXT NOT NULL DEFAULT 'manual',
  edited INTEGER NOT NULL DEFAULT 0,
  photo TEXT,
  logged_by TEXT
);
CREATE INDEX IF NOT EXISTS meals_ts ON meals(ts);
CREATE TABLE IF NOT EXISTS glucose (
  id INTEGER PRIMARY KEY,
  ts INTEGER NOT NULL,
  mgdl INTEGER NOT NULL,
  source TEXT NOT NULL DEFAULT 'manual',
  logged_by TEXT,
  UNIQUE (ts, source)
);
CREATE INDEX IF NOT EXISTS glucose_ts ON glucose(ts);
CREATE TABLE IF NOT EXISTS insulin (
  id INTEGER PRIMARY KEY,
  ts INTEGER NOT NULL,
  units REAL NOT NULL,
  kind TEXT NOT NULL DEFAULT 'rapid',
  logged_by TEXT
);
CREATE TABLE IF NOT EXISTS mood (
  id INTEGER PRIMARY KEY,
  ts INTEGER NOT NULL,
  level INTEGER NOT NULL CHECK (level BETWEEN 1 AND 5),
  tags TEXT NOT NULL DEFAULT '[]',
  note TEXT
);
CREATE TABLE IF NOT EXISTS favorites (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  items TEXT NOT NULL DEFAULT '[]',
  carbs REAL NOT NULL,
  photo TEXT
);
CREATE TABLE IF NOT EXISTS products (
  barcode TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  carbs REAL NOT NULL,
  serving TEXT
);
CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY,
  ts INTEGER NOT NULL,
  from_user INTEGER NOT NULL REFERENCES users(id),
  text TEXT NOT NULL,
  read INTEGER NOT NULL DEFAULT 0,
  scope TEXT NOT NULL DEFAULT 'to_user'
);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
-- Paired glucose-monitor app account. One row: pairing a new one replaces it.
CREATE TABLE IF NOT EXISTS cgm_connection (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  provider TEXT NOT NULL,
  label TEXT NOT NULL,
  username TEXT NOT NULL,
  enc_password TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'connected',
  error TEXT,
  last_reading_ts INTEGER,
  last_reading_mgdl INTEGER,
  connected_at INTEGER NOT NULL,
  connected_by INTEGER REFERENCES users(id)
);
-- Recurring supplies (sensors, pens, test strips, ...) with a due date so the
-- caretaker gets a heads-up before something runs out.
CREATE TABLE IF NOT EXISTS supplies (
  id INTEGER PRIMARY KEY,
  label TEXT NOT NULL,
  interval_days INTEGER NOT NULL,
  last_replaced_ts INTEGER NOT NULL,
  created_at INTEGER NOT NULL
);
"""

# Columns added after the first release: added with ALTER TABLE so existing
# databases pick them up without losing data. (name, column, definition)
MIGRATIONS = [
    ("meals", "logged_by", "TEXT"),
    ("glucose", "logged_by", "TEXT"),
    ("insulin", "logged_by", "TEXT"),
    ("favorites", "photo", "TEXT"),
    ("notes", "scope", "TEXT NOT NULL DEFAULT 'to_user'"),
]

# What the user shares with caretakers is his choice. Defaults are conservative:
# insulin and mood notes stay private until he turns them on.
DEFAULT_SETTINGS = {
    "share_meals": True,
    "share_glucose": True,
    "share_insulin": False,
    "share_mood": True,
    "share_mood_note": False,
    "target_low": 70,
    "target_high": 180,
    "contact_name": "",
    "contact_phone": "",
    # Escalation: a second contact, and how long an unresolved urgent reading
    # waits before the push message says to try them too.
    "contact2_name": "",
    "contact2_phone": "",
    "escalation_minutes": 15,
    # Gentle nudge if nothing's logged by his usual mealtime.
    "nudge_missed_meals": True,
    # A reduced, larger-button layout in the phone app.
    "simple_mode": False,
}


def connect() -> sqlite3.Connection:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    # FastAPI may open a request's connection in one worker thread and use or close it in
    # another. A connection is only ever used by one request, one step at a time, so this is safe.
    conn = sqlite3.connect(config.DB_PATH, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init() -> None:
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        for table, column, ddl in MIGRATIONS:
            cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
            if column not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
        conn.commit()
    finally:
        conn.close()


def get_db():
    """FastAPI dependency: one connection per request."""
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def get_settings(conn: sqlite3.Connection) -> dict:
    out = dict(DEFAULT_SETTINGS)
    for row in conn.execute("SELECT key, value FROM settings"):
        if row["key"] in out:
            out[row["key"]] = json.loads(row["value"])
    return out


def put_settings(conn: sqlite3.Connection, values: dict) -> dict:
    for key, value in values.items():
        if key not in DEFAULT_SETTINGS:
            continue
        conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value)),
        )
    conn.commit()
    return get_settings(conn)
