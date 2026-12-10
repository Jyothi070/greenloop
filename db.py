"""Database layer: connection helper, schema (17 tables) and password hashing."""
import hashlib
import hmac
import os
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).parent / "data" / "greenloop.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('supervisor','worker','partner')),
    worker_id INTEGER REFERENCES workers(worker_id),
    partner_id INTEGER REFERENCES recycling_partners(partner_id),
    is_active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS areas (
    area_id INTEGER PRIMARY KEY AUTOINCREMENT,
    area_name TEXT NOT NULL UNIQUE,
    area_type TEXT DEFAULT 'Residential',
    description TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS pickup_points (
    point_id INTEGER PRIMARY KEY AUTOINCREMENT,
    point_code TEXT NOT NULL UNIQUE,
    point_name TEXT NOT NULL,
    area_id INTEGER NOT NULL REFERENCES areas(area_id),
    address TEXT DEFAULT '',
    point_type TEXT DEFAULT 'Household',
    expected_volume TEXT DEFAULT 'medium',
    contact_person TEXT DEFAULT '',
    is_active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS workers (
    worker_id INTEGER PRIMARY KEY AUTOINCREMENT,
    worker_code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    phone TEXT DEFAULT '',
    role TEXT DEFAULT 'collector',
    joining_date TEXT,
    is_active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS routes (
    route_id INTEGER PRIMARY KEY AUTOINCREMENT,
    route_code TEXT NOT NULL UNIQUE,
    route_name TEXT NOT NULL,
    area_id INTEGER REFERENCES areas(area_id),
    is_active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS route_points (
    route_point_id INTEGER PRIMARY KEY AUTOINCREMENT,
    route_id INTEGER NOT NULL REFERENCES routes(route_id),
    point_id INTEGER NOT NULL REFERENCES pickup_points(point_id),
    sequence_no INTEGER NOT NULL,
    UNIQUE (route_id, point_id)
);
CREATE TABLE IF NOT EXISTS waste_categories (
    category_id INTEGER PRIMARY KEY AUTOINCREMENT,
    category_name TEXT NOT NULL UNIQUE,
    is_recyclable INTEGER NOT NULL DEFAULT 1,
    description TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS recycling_partners (
    partner_id INTEGER PRIMARY KEY AUTOINCREMENT,
    partner_name TEXT NOT NULL UNIQUE,
    contact_person TEXT DEFAULT '',
    phone TEXT DEFAULT '',
    address TEXT DEFAULT '',
    is_active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS partner_categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    partner_id INTEGER NOT NULL REFERENCES recycling_partners(partner_id),
    category_id INTEGER NOT NULL REFERENCES waste_categories(category_id),
    UNIQUE (partner_id, category_id)
);
CREATE TABLE IF NOT EXISTS escalation_rules (
    rule_id INTEGER PRIMARY KEY AUTOINCREMENT,
    level_no INTEGER NOT NULL UNIQUE,
    responsible_role TEXT NOT NULL,
    time_limit_minutes INTEGER NOT NULL CHECK (time_limit_minutes > 0)
);
CREATE TABLE IF NOT EXISTS schedules (
    schedule_id INTEGER PRIMARY KEY AUTOINCREMENT,
    route_id INTEGER NOT NULL REFERENCES routes(route_id),
    worker_id INTEGER NOT NULL REFERENCES workers(worker_id),
    days_of_week TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    valid_from TEXT NOT NULL,
    valid_to TEXT,
    is_active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS pickup_tasks (
    task_id INTEGER PRIMARY KEY AUTOINCREMENT,
    schedule_id INTEGER NOT NULL REFERENCES schedules(schedule_id),
    point_id INTEGER NOT NULL REFERENCES pickup_points(point_id),
    worker_id INTEGER NOT NULL REFERENCES workers(worker_id),
    task_date TEXT NOT NULL,
    planned_start TEXT NOT NULL,
    planned_end TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'Pending'
        CHECK (status IN ('Pending','Completed','Partial','Missed')),
    UNIQUE (point_id, task_date)
);
CREATE TABLE IF NOT EXISTS collection_logs (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL UNIQUE REFERENCES pickup_tasks(task_id),
    worker_id INTEGER NOT NULL REFERENCES workers(worker_id),
    actual_time TEXT,
    status TEXT NOT NULL CHECK (status IN ('Completed','Partial')),
    remarks TEXT DEFAULT '',
    entered_by INTEGER REFERENCES users(user_id),
    entered_at TEXT
);
CREATE TABLE IF NOT EXISTS collection_items (
    item_id INTEGER PRIMARY KEY AUTOINCREMENT,
    log_id INTEGER NOT NULL REFERENCES collection_logs(log_id),
    category_id INTEGER NOT NULL REFERENCES waste_categories(category_id),
    weight_kg REAL NOT NULL CHECK (weight_kg > 0),
    UNIQUE (log_id, category_id)
);
CREATE TABLE IF NOT EXISTS missed_pickups (
    missed_id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL UNIQUE REFERENCES pickup_tasks(task_id),
    reason TEXT DEFAULT '',
    reported_by TEXT DEFAULT '',
    detected_at TEXT NOT NULL,
    current_level INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'Open'
        CHECK (status IN ('Open','Reassigned','Escalated','Resolved','Closed')),
    assigned_worker_id INTEGER REFERENCES workers(worker_id),
    resolved_log_id INTEGER REFERENCES collection_logs(log_id),
    resolved_at TEXT,
    remarks TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS escalation_history (
    esc_id INTEGER PRIMARY KEY AUTOINCREMENT,
    missed_id INTEGER NOT NULL REFERENCES missed_pickups(missed_id),
    from_level INTEGER NOT NULL,
    to_level INTEGER NOT NULL,
    escalated_at TEXT NOT NULL,
    note TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS recycling_records (
    record_id INTEGER PRIMARY KEY AUTOINCREMENT,
    record_date TEXT NOT NULL,
    partner_id INTEGER NOT NULL REFERENCES recycling_partners(partner_id),
    category_id INTEGER NOT NULL REFERENCES waste_categories(category_id),
    area_id INTEGER NOT NULL REFERENCES areas(area_id),
    weight_kg REAL NOT NULL CHECK (weight_kg > 0),
    receipt_no TEXT DEFAULT '',
    remarks TEXT DEFAULT '',
    entered_by INTEGER REFERENCES users(user_id)
);
CREATE INDEX IF NOT EXISTS idx_tasks_date ON pickup_tasks(task_date);
CREATE INDEX IF NOT EXISTS idx_recycling_date ON recycling_records(record_date);
"""


def get_connection(db_path=None, check_same_thread=True):
    """Open a SQLite connection with foreign keys ON. Use ':memory:' for tests."""
    path = db_path if db_path is not None else DB_PATH
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn):
    """Create all tables if they do not exist."""
    conn.executescript(SCHEMA)
    conn.commit()


# ---------- passwords: store a salted hash, never the real password ----------
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 100_000)
    return f"{salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, digest_hex = stored.split("$")
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), 100_000)
        return hmac.compare_digest(digest.hex(), digest_hex)
    except ValueError:
        return False
