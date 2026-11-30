"""Database setup: schema, connection helper, and demo seed data.

Everything lives in one SQLite file. Delete the file (or call /api/reset)
to start again from the seed data.
"""
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Dubai")
DB_PATH = os.environ.get("DB_PATH", str(Path(__file__).resolve().parent / "garage.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    id        TEXT PRIMARY KEY,
    name      TEXT NOT NULL,
    phone     TEXT NOT NULL UNIQUE,
    email     TEXT,
    language  TEXT DEFAULT 'English',
    notes     TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS vehicles (
    plate         TEXT PRIMARY KEY,   -- normalised, e.g. 'A12345'
    plate_display TEXT NOT NULL,      -- how people say it, e.g. 'A 12345'
    customer_id   TEXT NOT NULL REFERENCES customers(id),
    make TEXT, model TEXT, year INTEGER, mileage INTEGER
);
CREATE TABLE IF NOT EXISTS jobs (
    id             TEXT PRIMARY KEY,
    plate          TEXT NOT NULL REFERENCES vehicles(plate),
    status         TEXT NOT NULL,  -- booked, in_progress, waiting_approval, ready, collected
    eta            TEXT,           -- ISO datetime
    mechanic_notes TEXT DEFAULT '',
    created_at     TEXT NOT NULL,
    completed_at   TEXT
);
CREATE TABLE IF NOT EXISTS job_items (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id         TEXT NOT NULL REFERENCES jobs(id),
    description    TEXT NOT NULL,
    price_aed      REAL NOT NULL,
    status         TEXT NOT NULL,  -- planned, pending_approval, approved, declined
    mechanic_note  TEXT DEFAULT '',
    photo_url      TEXT,
    decided_at     TEXT,
    customer_words TEXT
);
CREATE TABLE IF NOT EXISTS price_list (
    service      TEXT PRIMARY KEY,
    price_aed    REAL NOT NULL,
    duration_hrs REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS bookings (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id TEXT NOT NULL REFERENCES customers(id),
    plate       TEXT NOT NULL,
    service     TEXT NOT NULL,
    slot        TEXT NOT NULL UNIQUE,  -- ISO datetime; one car per slot
    job_id      TEXT,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS call_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id TEXT,
    channel     TEXT NOT NULL,   -- phone, kiosk, web
    direction   TEXT NOT NULL,   -- inbound, outbound
    summary     TEXT NOT NULL,
    outcome     TEXT NOT NULL,
    time        TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tickets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id TEXT,
    reason      TEXT NOT NULL,
    summary     TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'open',  -- open, resolved
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outbound_calls (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id TEXT NOT NULL,
    job_id      TEXT NOT NULL,
    purpose     TEXT NOT NULL,   -- approval, ready
    item_id     INTEGER,
    status      TEXT NOT NULL DEFAULT 'queued',  -- queued, in_progress, done
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id TEXT NOT NULL,
    kind        TEXT NOT NULL,   -- photo_link, confirmation
    text        TEXT NOT NULL,
    url         TEXT,
    time        TEXT NOT NULL
);
"""


def now() -> datetime:
    return datetime.now(TZ).replace(second=0, microsecond=0)


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="minutes")


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def session():
    """Open a connection, commit if everything worked, roll back if not."""
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(reset: bool = False) -> None:
    with session() as conn:
        if reset:
            for table in ["messages", "outbound_calls", "tickets", "call_log", "bookings",
                          "job_items", "jobs", "price_list", "vehicles", "customers"]:
                conn.execute(f"DROP TABLE IF EXISTS {table}")
        conn.executescript(SCHEMA)
        empty = conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 0
        if empty:
            seed(conn)


# ---------------------------------------------------------------- seed data
# All people, phone numbers and the garage are fictional. Prices are demo values.

CUSTOMERS = [
    ("C1", "Ahmed Al Mansoori", "+971500000001", "ahmed@example.com", "English",
     "Prefers calls after 5 PM."),
    ("C2", "Priya Nair", "+971500000002", "priya@example.com", "English", ""),
    ("C3", "James Carter", "+971500000003", "james@example.com", "English", ""),
    ("C4", "Fatima Hassan", "+971500000004", "fatima@example.com", "Arabic", ""),
    ("C5", "Ravi Menon", "+971500000005", "ravi@example.com", "English",
     "Usually brings the car in on Saturdays."),
]

VEHICLES = [
    ("A12345", "A 12345", "C1", "Toyota", "Camry", 2019, 61200),
    ("K48210", "K 48210", "C2", "Nissan", "Patrol", 2021, 38900),
    ("D7731", "D 7731", "C2", "Kia", "Picanto", 2017, 102400),
    ("M90215", "M 90215", "C3", "BMW", "320i", 2020, 47500),
    ("B33018", "B 33018", "C4", "Honda", "Civic", 2018, 88300),
    ("R5520", "R 5520", "C5", "Mitsubishi", "Pajero", 2016, 154000),
]

PRICE_LIST = [
    ("Oil and filter change", 180, 1),
    ("Minor service", 450, 2),
    ("Major service", 950, 4),
    ("Front brake pads", 450, 2),
    ("Rear brake pads", 400, 2),
    ("Brake discs (pair)", 900, 3),
    ("AC diagnostic", 150, 1),
    ("AC regas", 250, 1),
    ("Battery replacement", 420, 0.5),
    ("Wheel alignment", 160, 1),
    ("Tyre (each, fitted)", 450, 0.5),
    ("Diagnostic scan", 120, 1),
]


def seed(conn: sqlite3.Connection) -> None:
    t = now()
    # The car in for a service is due back about 3 hours from whenever you seed,
    # kept inside opening hours (8 AM to 6 PM) so the demo never says "2 AM".
    service_eta = (t + timedelta(hours=3)).replace(minute=0)
    if service_eta.hour >= 18 or service_eta.date() != t.date():
        service_eta = (t + timedelta(days=1)).replace(hour=12, minute=0)
    elif service_eta.hour < 8:
        service_eta = service_eta.replace(hour=12)
    tomorrow_1pm = (t + timedelta(days=1)).replace(hour=13, minute=0)
    tomorrow_10am = (t + timedelta(days=1)).replace(hour=10, minute=0)

    conn.executemany("INSERT INTO customers VALUES (?,?,?,?,?,?)", CUSTOMERS)
    conn.executemany("INSERT INTO vehicles VALUES (?,?,?,?,?,?,?)", VEHICLES)
    conn.executemany("INSERT INTO price_list VALUES (?,?,?)", PRICE_LIST)

    jobs = [
        # Open jobs
        ("J1001", "A12345", "in_progress", iso(service_eta),
         "60,000 km major service.", iso(t - timedelta(hours=4)), None),
        ("J1002", "K48210", "in_progress", iso(tomorrow_1pm),
         "Customer reports AC not cooling. Running diagnostic.", iso(t - timedelta(hours=2)), None),
        ("J1003", "M90215", "ready", iso(t - timedelta(hours=1)),
         "Front pads replaced. Test drive done.", iso(t - timedelta(days=1)), iso(t - timedelta(hours=1))),
        ("J1004", "B33018", "booked", iso(tomorrow_10am),
         "Booked oil change.", iso(t - timedelta(days=2)), None),
        # History (collected)
        ("J0901", "A12345", "collected", iso(t - timedelta(days=180)),
         "Oil change. Rear pads at 4 mm, recommend replacing within 6 months.",
         iso(t - timedelta(days=180)), iso(t - timedelta(days=180))),
        ("J0902", "R5520", "collected", iso(t - timedelta(days=95)),
         "Four new tyres fitted.", iso(t - timedelta(days=95)), iso(t - timedelta(days=95))),
        ("J0903", "D7731", "collected", iso(t - timedelta(days=40)),
         "Battery replaced.", iso(t - timedelta(days=40)), iso(t - timedelta(days=40))),
    ]
    conn.executemany("INSERT INTO jobs VALUES (?,?,?,?,?,?,?)", jobs)

    items = [
        ("J1001", "Major service", 950, "approved", ""),
        ("J1002", "AC diagnostic", 150, "approved", ""),
        ("J1003", "Front brake pads", 450, "approved", ""),
        ("J1004", "Oil and filter change", 180, "planned", ""),
        ("J0901", "Oil and filter change", 180, "approved", ""),
        ("J0902", "Tyre (each, fitted) x4", 1800, "approved", ""),
        ("J0903", "Battery replacement", 420, "approved", ""),
    ]
    conn.executemany(
        "INSERT INTO job_items (job_id, description, price_aed, status, mechanic_note) VALUES (?,?,?,?,?)",
        items,
    )
    conn.execute(
        "INSERT INTO bookings (customer_id, plate, service, slot, job_id, created_at) VALUES (?,?,?,?,?,?)",
        ("C4", "B33018", "Oil and filter change", iso(tomorrow_10am), "J1004", iso(t - timedelta(days=2))),
    )
