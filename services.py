"""Business logic: master data, scheduling, collection logs, missed pickups,
escalation, recycling and report queries.  No Streamlit code lives here, so every
function can be unit-tested."""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

import db

DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
DATE_FMT = "%Y-%m-%d"
DT_FMT = "%Y-%m-%d %H:%M"
MAX_WEIGHT_KG = 500.0
OPEN_STATUSES = ("Open", "Reassigned", "Escalated")
MISSED_REASONS = ["Road blocked", "Vehicle breakdown", "Bin locked / inaccessible",
                  "Worker absent", "Not collected by deadline", "Other"]


class ValidationError(Exception):
    """Raised when user input breaks a business rule."""


# ----------------------------------------------------------------- helpers
def _d(x) -> str:
    return x.strftime(DATE_FMT) if isinstance(x, date) else str(x)


def _dt(x: datetime) -> str:
    return x.strftime(DT_FMT)


def _parse_dt(s: str) -> datetime:
    return datetime.strptime(s, DT_FMT)


def fetch_df(conn, sql: str, params=()) -> pd.DataFrame:
    cur = conn.execute(sql, params)
    cols = [c[0] for c in cur.description]
    return pd.DataFrame([tuple(r) for r in cur.fetchall()], columns=cols)


def _insert(conn, sql, params, duplicate_msg="Record already exists."):
    try:
        with conn:
            return conn.execute(sql, params).lastrowid
    except sqlite3.IntegrityError as exc:
        raise ValidationError(duplicate_msg if "UNIQUE" in str(exc) else f"Invalid data: {exc}")


def safe_pct(part, whole):
    """Percentage that never divides by zero (works on numbers and Series)."""
    part = np.asarray(part, dtype=float)
    whole = np.asarray(whole, dtype=float)
    out = np.where(whole > 0, part / np.where(whole > 0, whole, 1) * 100, 0.0)
    return np.round(out, 1)


# ------------------------------------------------------------ authentication
def authenticate(conn, username: str, password: str):
    row = conn.execute("SELECT * FROM users WHERE username=? AND is_active=1",
                       (username.strip(),)).fetchone()
    if row and db.verify_password(password, row["password_hash"]):
        return row
    return None


def create_user(conn, username, password, role, worker_id=None, partner_id=None):
    if not username.strip() or len(password) < 4:
        raise ValidationError("Username required and password must have 4+ characters.")
    return _insert(conn, "INSERT INTO users(username,password_hash,role,worker_id,partner_id) VALUES(?,?,?,?,?)",
                   (username.strip(), db.hash_password(password), role, worker_id, partner_id),
                   "Username already exists.")


# --------------------------------------------------------------- master data
def add_area(conn, name, area_type="Residential", description=""):
    if not name.strip():
        raise ValidationError("Area name is required.")
    return _insert(conn, "INSERT INTO areas(area_name,area_type,description) VALUES(?,?,?)",
                   (name.strip(), area_type, description), f"Area '{name}' already exists.")


def add_point(conn, code, name, area_id, address="", point_type="Household",
              expected_volume="medium", contact_person=""):
    if not code.strip() or not name.strip():
        raise ValidationError("Point code and name are required.")
    return _insert(conn, """INSERT INTO pickup_points(point_code,point_name,area_id,address,point_type,
                            expected_volume,contact_person) VALUES(?,?,?,?,?,?,?)""",
                   (code.strip().upper(), name.strip(), area_id, address, point_type,
                    expected_volume, contact_person), f"Point code '{code}' already exists.")


def update_point(conn, point_id, name, address, point_type, expected_volume, contact_person):
    if not name.strip():
        raise ValidationError("Point name is required.")
    with conn:
        conn.execute("""UPDATE pickup_points SET point_name=?,address=?,point_type=?,expected_volume=?,
                        contact_person=? WHERE point_id=?""",
                     (name.strip(), address, point_type, expected_volume, contact_person, point_id))


_ACTIVE_TABLES = {"pickup_points": "point_id", "workers": "worker_id", "routes": "route_id",
                  "recycling_partners": "partner_id", "users": "user_id"}


def set_active(conn, table: str, row_id: int, flag: bool):
    """Soft delete: history is kept, the row is only hidden from new work."""
    if table not in _ACTIVE_TABLES:
        raise ValidationError("Unknown table.")
    with conn:
        conn.execute(f"UPDATE {table} SET is_active=? WHERE {_ACTIVE_TABLES[table]}=?", (int(flag), row_id))


def add_worker(conn, code, name, phone="", role="collector", joining_date=None):
    if not code.strip() or not name.strip():
        raise ValidationError("Worker code and name are required.")
    return _insert(conn, "INSERT INTO workers(worker_code,name,phone,role,joining_date) VALUES(?,?,?,?,?)",
                   (code.strip().upper(), name.strip(), phone, role, joining_date or _d(date.today())),
                   f"Worker code '{code}' already exists.")


def update_worker(conn, worker_id, name, phone, role):
    if not name.strip():
        raise ValidationError("Worker name is required.")
    with conn:
        conn.execute("UPDATE workers SET name=?,phone=?,role=? WHERE worker_id=?", (name.strip(), phone, role, worker_id))


def add_category(conn, name, is_recyclable=True, description=""):
    if not name.strip():
        raise ValidationError("Category name is required.")
    return _insert(conn, "INSERT INTO waste_categories(category_name,is_recyclable,description) VALUES(?,?,?)",
                   (name.strip(), int(is_recyclable), description), f"Category '{name}' already exists.")


def add_partner(conn, name, contact_person="", phone="", address="", category_ids=()):
    if not name.strip():
        raise ValidationError("Partner name is required.")
    pid = _insert(conn, "INSERT INTO recycling_partners(partner_name,contact_person,phone,address) VALUES(?,?,?,?)",
                  (name.strip(), contact_person, phone, address), f"Partner '{name}' already exists.")
    set_partner_categories(conn, pid, category_ids)
    return pid


def set_partner_categories(conn, partner_id, category_ids):
    with conn:
        conn.execute("DELETE FROM partner_categories WHERE partner_id=?", (partner_id,))
        conn.executemany("INSERT INTO partner_categories(partner_id,category_id) VALUES(?,?)",
                         [(partner_id, int(c)) for c in category_ids])


def update_escalation_rule(conn, level_no, responsible_role, minutes):
    if minutes <= 0:
        raise ValidationError("Time limit must be positive.")
    with conn:
        conn.execute("""INSERT INTO escalation_rules(level_no,responsible_role,time_limit_minutes) VALUES(?,?,?)
                        ON CONFLICT(level_no) DO UPDATE SET responsible_role=excluded.responsible_role,
                        time_limit_minutes=excluded.time_limit_minutes""", (level_no, responsible_role, minutes))


# -------------------------------------------------------------------- routes
def create_route(conn, code, name, area_id=None):
    if not code.strip() or not name.strip():
        raise ValidationError("Route code and name are required.")
    return _insert(conn, "INSERT INTO routes(route_code,route_name,area_id) VALUES(?,?,?)",
                   (code.strip().upper(), name.strip(), area_id), f"Route code '{code}' already exists.")


def route_points_df(conn, route_id) -> pd.DataFrame:
    return fetch_df(conn, """SELECT rp.sequence_no, p.point_id, p.point_code, p.point_name, a.area_name
                             FROM route_points rp JOIN pickup_points p ON p.point_id=rp.point_id
                             JOIN areas a ON a.area_id=p.area_id
                             WHERE rp.route_id=? ORDER BY rp.sequence_no""", (route_id,))


def add_point_to_route(conn, route_id, point_id):
    """Rule for beginners: one pickup point belongs to ONE active route."""
    clash = conn.execute("""SELECT r.route_code FROM route_points rp JOIN routes r ON r.route_id=rp.route_id
                            WHERE rp.point_id=? AND r.is_active=1 AND rp.route_id<>?""",
                         (point_id, route_id)).fetchone()
    if clash:
        raise ValidationError(f"This point is already on active route {clash['route_code']}.")
    nxt = conn.execute("SELECT COALESCE(MAX(sequence_no),0)+1 FROM route_points WHERE route_id=?",
                       (route_id,)).fetchone()[0]
    return _insert(conn, "INSERT INTO route_points(route_id,point_id,sequence_no) VALUES(?,?,?)",
                   (route_id, point_id, nxt), "Point is already on this route.")


def _resequence(conn, route_id):
    ids = [r[0] for r in conn.execute(
        "SELECT route_point_id FROM route_points WHERE route_id=? ORDER BY sequence_no", (route_id,))]
    for i, rpid in enumerate(ids, start=1):
        conn.execute("UPDATE route_points SET sequence_no=? WHERE route_point_id=?", (i, rpid))


def remove_point_from_route(conn, route_id, point_id):
    with conn:
        conn.execute("DELETE FROM route_points WHERE route_id=? AND point_id=?", (route_id, point_id))
        _resequence(conn, route_id)


def move_point(conn, route_id, point_id, direction: int):
    """direction = -1 (up) or +1 (down)."""
    df = route_points_df(conn, route_id)
    ids = list(df.point_id)
    if point_id not in ids:
        return
    i = ids.index(point_id)
    j = i + direction
    if j < 0 or j >= len(ids):
        return
    ids[i], ids[j] = ids[j], ids[i]
    with conn:
        for seq, pid in enumerate(ids, start=1):
            conn.execute("UPDATE route_points SET sequence_no=? WHERE route_id=? AND point_id=?",
                         (seq, route_id, pid))


# ---------------------------------------------------------------- scheduling
def create_schedule(conn, route_id, worker_id, days, start_time, end_time, valid_from, valid_to=None):
    if not days:
        raise ValidationError("Choose at least one day.")
    if start_time >= end_time:
        raise ValidationError("End time must be after start time.")
    return _insert(conn, """INSERT INTO schedules(route_id,worker_id,days_of_week,start_time,end_time,valid_from,valid_to)
                            VALUES(?,?,?,?,?,?,?)""",
                   (route_id, worker_id, ",".join(days), start_time, end_time, _d(valid_from),
                    _d(valid_to) if valid_to else None))


def generate_tasks(conn, task_date) -> int:
    """Create one pickup task per point for every schedule running on task_date.
    Safe to press twice: UNIQUE(point_id, task_date) prevents duplicates."""
    d = _d(task_date)
    day = DAY_NAMES[datetime.strptime(d, DATE_FMT).weekday()]
    created = 0
    schedules = conn.execute("""SELECT * FROM schedules WHERE is_active=1 AND valid_from<=?
                                AND (valid_to IS NULL OR valid_to='' OR valid_to>=?)""", (d, d)).fetchall()
    with conn:
        for s in schedules:
            if day not in [x.strip() for x in s["days_of_week"].split(",")]:
                continue
            points = conn.execute("""SELECT rp.point_id FROM route_points rp
                                     JOIN pickup_points p ON p.point_id=rp.point_id
                                     WHERE rp.route_id=? AND p.is_active=1 ORDER BY rp.sequence_no""",
                                  (s["route_id"],)).fetchall()
            for p in points:
                cur = conn.execute("""INSERT OR IGNORE INTO pickup_tasks
                    (schedule_id,point_id,worker_id,task_date,planned_start,planned_end)
                    VALUES(?,?,?,?,?,?)""", (s["schedule_id"], p["point_id"], s["worker_id"], d,
                                             s["start_time"], s["end_time"]))
                created += cur.rowcount
    return created


def replace_worker_for_day(conn, task_date, route_id, new_worker_id) -> int:
    with conn:
        cur = conn.execute("""UPDATE pickup_tasks SET worker_id=? WHERE task_date=? AND status='Pending'
                              AND point_id IN (SELECT point_id FROM route_points WHERE route_id=?)""",
                           (new_worker_id, _d(task_date), route_id))
    return cur.rowcount


def get_tasks(conn, task_date, worker_id=None) -> pd.DataFrame:
    sql = """SELECT t.task_id, t.task_date, t.planned_start, t.planned_end, t.status,
                    p.point_code, p.point_name, a.area_name, r.route_code, w.name AS worker,
                    t.worker_id, t.point_id
             FROM pickup_tasks t
             JOIN pickup_points p ON p.point_id=t.point_id
             JOIN areas a ON a.area_id=p.area_id
             JOIN schedules s ON s.schedule_id=t.schedule_id
             JOIN routes r ON r.route_id=s.route_id
             JOIN route_points rp ON rp.route_id=r.route_id AND rp.point_id=p.point_id
             JOIN workers w ON w.worker_id=t.worker_id
             WHERE t.task_date=?"""
    params = [_d(task_date)]
    if worker_id is not None:
        sql += " AND t.worker_id=?"
        params.append(worker_id)
    sql += " ORDER BY t.planned_start, r.route_code, rp.sequence_no"
    return fetch_df(conn, sql, params)


# ----------------------------------------------------------- collection logs
def save_collection_log(conn, task_id, worker_id, status, items: dict, actual_time=None,
                        remarks="", entered_by=None, now: datetime | None = None):
    """Save proof of a pickup with category-wise weights.  items = {category_id: kg}.
    If the task had a missed-pickup case, this log RESOLVES it."""
    now = now or datetime.now()
    if status not in ("Completed", "Partial"):
        raise ValidationError("Status must be Completed or Partial.")
    task = conn.execute("SELECT * FROM pickup_tasks WHERE task_id=?", (task_id,)).fetchone()
    if task is None:
        raise ValidationError("Task not found.")
    if conn.execute("SELECT 1 FROM collection_logs WHERE task_id=?", (task_id,)).fetchone():
        raise ValidationError("This pickup has already been logged.")
    clean = {}
    for cat, w in items.items():
        w = float(w)
        if w < 0:
            raise ValidationError("Weight cannot be negative.")
        if w == 0:
            continue
        if w > MAX_WEIGHT_KG:
            raise ValidationError(f"{w} kg is above the sanity limit of {MAX_WEIGHT_KG:.0f} kg. Please check.")
        clean[int(cat)] = round(w, 2)
    if not clean:
        raise ValidationError("Enter at least one weight greater than zero.")
    actual = actual_time or _dt(now)
    with conn:
        log_id = conn.execute("""INSERT INTO collection_logs(task_id,worker_id,actual_time,status,remarks,entered_by,entered_at)
                                 VALUES(?,?,?,?,?,?,?)""",
                              (task_id, worker_id, actual, status, remarks, entered_by, _dt(now))).lastrowid
        conn.executemany("INSERT INTO collection_items(log_id,category_id,weight_kg) VALUES(?,?,?)",
                         [(log_id, c, w) for c, w in clean.items()])
        conn.execute("UPDATE pickup_tasks SET status=? WHERE task_id=?", (status, task_id))
        conn.execute("""UPDATE missed_pickups SET status='Resolved', resolved_log_id=?, resolved_at=?
                        WHERE task_id=? AND status IN ('Open','Reassigned','Escalated')""",
                     (log_id, _dt(now), task_id))
    return log_id


# ------------------------------------------------------------ missed pickups
def report_missed(conn, task_id, reason, reported_by="system", detected_at: datetime | None = None):
    detected_at = detected_at or datetime.now()
    task = conn.execute("SELECT * FROM pickup_tasks WHERE task_id=?", (task_id,)).fetchone()
    if task is None:
        raise ValidationError("Task not found.")
    if task["status"] in ("Completed", "Partial"):
        raise ValidationError("This pickup is already completed.")
    existing = conn.execute("SELECT missed_id FROM missed_pickups WHERE task_id=?", (task_id,)).fetchone()
    if existing:
        return existing["missed_id"]
    with conn:
        mid = conn.execute("""INSERT INTO missed_pickups(task_id,reason,reported_by,detected_at)
                              VALUES(?,?,?,?)""", (task_id, reason, reported_by, _dt(detected_at))).lastrowid
        conn.execute("UPDATE pickup_tasks SET status='Missed' WHERE task_id=?", (task_id,))
    return mid


def detect_missed_pickups(conn, now: datetime, grace_minutes: int = 30) -> int:
    """Any Pending task whose end time + grace has passed becomes a missed pickup."""
    count = 0
    for r in conn.execute("SELECT task_id,task_date,planned_end FROM pickup_tasks WHERE status='Pending'").fetchall():
        deadline = datetime.strptime(f"{r['task_date']} {r['planned_end']}", DT_FMT) + timedelta(minutes=grace_minutes)
        if now >= deadline:
            report_missed(conn, r["task_id"], "Not collected by deadline", "system", detected_at=deadline)
            count += 1
    return count


def assign_relief(conn, missed_id, worker_id):
    case = conn.execute("SELECT * FROM missed_pickups WHERE missed_id=?", (missed_id,)).fetchone()
    if case is None or case["status"] not in OPEN_STATUSES:
        raise ValidationError("Only unresolved cases can be reassigned.")
    with conn:
        conn.execute("""UPDATE missed_pickups SET assigned_worker_id=?,
                        status=CASE WHEN status='Open' THEN 'Reassigned' ELSE status END WHERE missed_id=?""",
                     (worker_id, missed_id))
        conn.execute("UPDATE pickup_tasks SET worker_id=? WHERE task_id=?", (worker_id, case["task_id"]))


def close_case(conn, missed_id, remarks=""):
    case = conn.execute("SELECT status FROM missed_pickups WHERE missed_id=?", (missed_id,)).fetchone()
    if case is None or case["status"] != "Resolved":
        raise ValidationError("Only resolved cases can be closed.")
    with conn:
        conn.execute("UPDATE missed_pickups SET status='Closed', remarks=? WHERE missed_id=?", (remarks, missed_id))


# ---------------------------------------------------------------- escalation
def _rules(conn) -> dict:
    return {r["level_no"]: r["time_limit_minutes"]
            for r in conn.execute("SELECT level_no,time_limit_minutes FROM escalation_rules ORDER BY level_no")}


def _level_start(conn, missed_id, detected_at: str) -> datetime:
    last = conn.execute("SELECT MAX(escalated_at) FROM escalation_history WHERE missed_id=?", (missed_id,)).fetchone()[0]
    return _parse_dt(last or detected_at)


def check_escalations(conn, now: datetime) -> list[dict]:
    """Move every unresolved case up the ladder when its time limit has passed.
    Runs on dashboard load or when the supervisor presses the button (no timer needed)."""
    rules = _rules(conn)
    if not rules:
        return []
    top = max(rules)
    moved = []
    cases = conn.execute(f"SELECT * FROM missed_pickups WHERE status IN {OPEN_STATUSES}").fetchall()
    with conn:
        for c in cases:
            level, start = c["current_level"], _level_start(conn, c["missed_id"], c["detected_at"])
            while level < top:
                deadline = start + timedelta(minutes=rules.get(level, 120))
                if now < deadline:
                    break
                conn.execute("""INSERT INTO escalation_history(missed_id,from_level,to_level,escalated_at,note)
                                VALUES(?,?,?,?,?)""",
                             (c["missed_id"], level, level + 1, _dt(deadline),
                              f"Not resolved within {rules.get(level, 120)} min"))
                moved.append({"missed_id": c["missed_id"], "from": level, "to": level + 1})
                level, start = level + 1, deadline
            if level != c["current_level"]:
                conn.execute("UPDATE missed_pickups SET current_level=?, status='Escalated' WHERE missed_id=?",
                             (level, c["missed_id"]))
    return moved


def missed_cases_df(conn, now: datetime, only_open=True) -> pd.DataFrame:
    where = f"WHERE m.status IN {OPEN_STATUSES}" if only_open else ""
    df = fetch_df(conn, f"""SELECT m.missed_id, p.point_code, p.point_name, a.area_name, t.task_date,
            m.reason, m.reported_by, m.detected_at, m.current_level, m.status,
            w.name AS assigned_worker, m.resolved_at
        FROM missed_pickups m JOIN pickup_tasks t ON t.task_id=m.task_id
        JOIN pickup_points p ON p.point_id=t.point_id JOIN areas a ON a.area_id=p.area_id
        LEFT JOIN workers w ON w.worker_id=m.assigned_worker_id {where} ORDER BY m.detected_at""")
    if df.empty:
        df["minutes_left"] = []
        return df
    rules, mins = _rules(conn), []
    for _, r in df.iterrows():
        if r["status"] not in OPEN_STATUSES:
            mins.append(np.nan)
            continue
        start = _level_start(conn, r["missed_id"], r["detected_at"])
        deadline = start + timedelta(minutes=rules.get(r["current_level"], 120))
        mins.append(round((deadline - now).total_seconds() / 60))
    df["minutes_left"] = mins
    return df


def escalation_history_df(conn, missed_id) -> pd.DataFrame:
    return fetch_df(conn, """SELECT escalated_at, from_level, to_level, note FROM escalation_history
                             WHERE missed_id=? ORDER BY esc_id""", (missed_id,))


# ----------------------------------------------------------------- recycling
def add_recycling_record(conn, record_date, partner_id, category_id, area_id, weight_kg,
                         receipt_no="", remarks="", entered_by=None):
    """Returns (record_id, warning_or_None)."""
    weight_kg = float(weight_kg)
    if weight_kg <= 0:
        raise ValidationError("Weight must be greater than zero.")
    ok = conn.execute("SELECT 1 FROM partner_categories WHERE partner_id=? AND category_id=?",
                      (partner_id, category_id)).fetchone()
    if not ok:
        raise ValidationError("This partner does not accept the selected waste category.")
    d = _d(record_date)
    collected = conn.execute("""SELECT COALESCE(SUM(ci.weight_kg),0) FROM collection_items ci
        JOIN collection_logs l ON l.log_id=ci.log_id JOIN pickup_tasks t ON t.task_id=l.task_id
        JOIN pickup_points p ON p.point_id=t.point_id
        WHERE p.area_id=? AND ci.category_id=? AND t.task_date<=?""", (area_id, category_id, d)).fetchone()[0]
    already = conn.execute("""SELECT COALESCE(SUM(weight_kg),0) FROM recycling_records
        WHERE area_id=? AND category_id=? AND record_date<=?""", (area_id, category_id, d)).fetchone()[0]
    warning = None
    if already + weight_kg > collected + 1e-9:
        warning = (f"Recycled total ({already + weight_kg:.1f} kg) is more than collected "
                   f"({collected:.1f} kg) for this area and category. Please double-check.")
    rid = _insert(conn, """INSERT INTO recycling_records(record_date,partner_id,category_id,area_id,weight_kg,
                           receipt_no,remarks,entered_by) VALUES(?,?,?,?,?,?,?,?)""",
                  (d, partner_id, category_id, area_id, round(weight_kg, 2), receipt_no, remarks, entered_by))
    return rid, warning


# ------------------------------------------------------------------- reports
def collection_detail_df(conn, start, end) -> pd.DataFrame:
    return fetch_df(conn, """SELECT t.task_date, a.area_id, a.area_name, p.point_code, r.route_code,
            w.name AS worker, c.category_name, ci.weight_kg
        FROM collection_items ci JOIN collection_logs l ON l.log_id=ci.log_id
        JOIN pickup_tasks t ON t.task_id=l.task_id JOIN pickup_points p ON p.point_id=t.point_id
        JOIN areas a ON a.area_id=p.area_id JOIN waste_categories c ON c.category_id=ci.category_id
        JOIN workers w ON w.worker_id=l.worker_id
        JOIN schedules s ON s.schedule_id=t.schedule_id JOIN routes r ON r.route_id=s.route_id
        WHERE t.task_date BETWEEN ? AND ?""", (_d(start), _d(end)))


def area_collection_report(conn, start, end) -> pd.DataFrame:
    """Area x category pivot with a Total column."""
    df = collection_detail_df(conn, start, end)
    if df.empty:
        return pd.DataFrame()
    pv = df.pivot_table(index="area_name", columns="category_name", values="weight_kg",
                        aggfunc="sum", fill_value=0.0)
    pv["Total (kg)"] = pv.sum(axis=1)
    pv.loc["TOTAL"] = pv.sum()
    return pv.round(1).reset_index().rename(columns={"area_name": "Area"})


def collected_vs_recycled(conn, start, end) -> pd.DataFrame:
    col = fetch_df(conn, """SELECT a.area_name, SUM(ci.weight_kg) AS collected_kg FROM collection_items ci
        JOIN collection_logs l ON l.log_id=ci.log_id JOIN pickup_tasks t ON t.task_id=l.task_id
        JOIN pickup_points p ON p.point_id=t.point_id JOIN areas a ON a.area_id=p.area_id
        WHERE t.task_date BETWEEN ? AND ? GROUP BY a.area_name""", (_d(start), _d(end)))
    rec = fetch_df(conn, """SELECT a.area_name, SUM(r.weight_kg) AS recycled_kg FROM recycling_records r
        JOIN areas a ON a.area_id=r.area_id WHERE r.record_date BETWEEN ? AND ? GROUP BY a.area_name""",
                   (_d(start), _d(end)))
    allareas = fetch_df(conn, "SELECT area_name FROM areas ORDER BY area_name")
    df = allareas.merge(col, on="area_name", how="left").merge(rec, on="area_name", how="left").fillna(0.0)
    df["recycling_pct"] = safe_pct(df["recycled_kg"], df["collected_kg"])
    total = {"area_name": "TOTAL", "collected_kg": df.collected_kg.sum(), "recycled_kg": df.recycled_kg.sum()}
    total["recycling_pct"] = float(safe_pct(total["recycled_kg"], total["collected_kg"]))
    return pd.concat([df, pd.DataFrame([total])], ignore_index=True).round(1)


def completion_report(conn, start, end, by="area") -> pd.DataFrame:
    """Scheduled vs completed vs missed cases, grouped by area / route / worker (scheduled worker)."""
    col = {"area": "a.area_name", "route": "r.route_code", "worker": "sw.name"}[by]
    df = fetch_df(conn, f"""SELECT {col} AS grp, COUNT(*) AS scheduled,
            SUM(CASE WHEN t.status IN ('Completed','Partial') THEN 1 ELSE 0 END) AS completed,
            SUM(CASE WHEN t.status='Pending' THEN 1 ELSE 0 END) AS pending,
            SUM(CASE WHEN m.missed_id IS NOT NULL THEN 1 ELSE 0 END) AS missed_cases
        FROM pickup_tasks t JOIN pickup_points p ON p.point_id=t.point_id JOIN areas a ON a.area_id=p.area_id
        JOIN schedules s ON s.schedule_id=t.schedule_id JOIN routes r ON r.route_id=s.route_id
        JOIN workers sw ON sw.worker_id=s.worker_id LEFT JOIN missed_pickups m ON m.task_id=t.task_id
        WHERE t.task_date BETWEEN ? AND ? GROUP BY grp ORDER BY grp""", (_d(start), _d(end)))
    df["completion_pct"] = safe_pct(df["completed"], df["scheduled"])
    return df.rename(columns={"grp": by})


def category_share(conn, start, end) -> pd.DataFrame:
    df = collection_detail_df(conn, start, end)
    if df.empty:
        return df
    return df.groupby("category_name", as_index=False)["weight_kg"].sum().sort_values("weight_kg", ascending=False)


def daily_trend(conn, start, end) -> pd.DataFrame:
    df = collection_detail_df(conn, start, end)
    if df.empty:
        return df
    return df.groupby("task_date", as_index=False)["weight_kg"].sum()


def recycling_by_partner(conn, start, end) -> pd.DataFrame:
    return fetch_df(conn, """SELECT rp.partner_name, c.category_name, ROUND(SUM(r.weight_kg),1) AS total_kg
        FROM recycling_records r JOIN recycling_partners rp ON rp.partner_id=r.partner_id
        JOIN waste_categories c ON c.category_id=r.category_id
        WHERE r.record_date BETWEEN ? AND ? GROUP BY rp.partner_name, c.category_name
        ORDER BY rp.partner_name""", (_d(start), _d(end)))


def missed_heatmap_data(conn, start, end) -> pd.DataFrame:
    df = fetch_df(conn, """SELECT a.area_name, t.task_date FROM missed_pickups m
        JOIN pickup_tasks t ON t.task_id=m.task_id JOIN pickup_points p ON p.point_id=t.point_id
        JOIN areas a ON a.area_id=p.area_id WHERE t.task_date BETWEEN ? AND ?""", (_d(start), _d(end)))
    if df.empty:
        return df
    df["weekday"] = pd.to_datetime(df["task_date"]).dt.dayofweek.map(lambda i: DAY_NAMES[i])
    pv = df.pivot_table(index="area_name", columns="weekday", values="task_date", aggfunc="count", fill_value=0)
    return pv.reindex(columns=[d for d in DAY_NAMES if d in pv.columns])


def flag_unusual_weights(conn, z_limit=2.0) -> pd.DataFrame:
    """OPTIONAL feature (NumPy): flag pickups far from that point's usual total weight."""
    df = fetch_df(conn, """SELECT t.task_date, p.point_code, l.log_id, SUM(ci.weight_kg) AS total_kg
        FROM collection_items ci JOIN collection_logs l ON l.log_id=ci.log_id
        JOIN pickup_tasks t ON t.task_id=l.task_id JOIN pickup_points p ON p.point_id=t.point_id
        GROUP BY l.log_id""")
    if df.empty:
        return df
    g = df.groupby("point_code")["total_kg"]
    mean, std, n = g.transform("mean"), g.transform("std").fillna(0), g.transform("count")
    z = np.where((std > 0) & (n >= 3), (df["total_kg"] - mean) / std.replace(0, np.nan), 0.0)
    df["z_score"] = np.round(np.nan_to_num(z), 2)
    return df[np.abs(df["z_score"]) > z_limit]


def dashboard_kpis(conn, day) -> dict:
    d = _d(day)
    t = fetch_df(conn, "SELECT status, COUNT(*) AS n FROM pickup_tasks WHERE task_date=? GROUP BY status", (d,))
    counts = dict(zip(t["status"], t["n"]))
    scheduled = int(sum(counts.values()))
    completed = counts.get("Completed", 0) + counts.get("Partial", 0)
    kg = conn.execute("""SELECT COALESCE(SUM(ci.weight_kg),0) FROM collection_items ci
        JOIN collection_logs l ON l.log_id=ci.log_id JOIN pickup_tasks t ON t.task_id=l.task_id
        WHERE t.task_date=?""", (d,)).fetchone()[0]
    month_start = _d(datetime.strptime(d, DATE_FMT).replace(day=1))
    cvr = collected_vs_recycled(conn, month_start, d).iloc[-1]
    return {
        "scheduled": scheduled, "completed": int(completed), "pending": int(counts.get("Pending", 0)),
        "missed": int(counts.get("Missed", 0)), "completion_pct": float(safe_pct(completed, scheduled)),
        "kg_today": round(kg, 1),
        "open_cases": conn.execute(f"SELECT COUNT(*) FROM missed_pickups WHERE status IN {OPEN_STATUSES}").fetchone()[0],
        "escalated": conn.execute("SELECT COUNT(*) FROM missed_pickups WHERE status='Escalated'").fetchone()[0],
        "month_collected": float(cvr["collected_kg"]), "month_recycled": float(cvr["recycled_kg"]),
        "month_recycling_pct": float(cvr["recycling_pct"]),
    }
