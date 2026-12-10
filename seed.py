"""Green Valley demo data (the same story used in the team briefing)."""
from datetime import date, datetime, timedelta

import db
import services as S

AREAS = [("Rose Gardens", "Residential"), ("Lake View Apartments", "Residential"),
         ("Market Street", "Commercial"), ("Tech Park Colony", "Mixed")]
POINTS = [  # code, name, area index, type
    ("PP-01", "Rose Gardens - Gate 1 bin cluster", 0, "Household"), ("PP-02", "Rose Gardens - Block B", 0, "Household"),
    ("PP-03", "Rose Gardens - Clubhouse", 0, "Household"), ("PP-04", "Rose Gardens - Park Corner", 0, "Household"),
    ("PP-05", "Lake View - Tower 1", 1, "Household"), ("PP-06", "Lake View - Tower 2", 1, "Household"),
    ("PP-07", "Lake View - Tower 3", 1, "Household"), ("PP-08", "Market Street - Vegetable Market", 2, "Market"),
    ("PP-09", "Market Street - Main Shops", 2, "Commercial"), ("PP-10", "Market Street - Food Court", 2, "Commercial"),
    ("PP-11", "Tech Park - Main Gate", 3, "Institutional"), ("PP-12", "Tech Park - Cafeteria", 3, "Institutional")]
WORKERS = [("W-01", "Ravi Kumar", "collector"), ("W-02", "Suresh Reddy", "collector"),
           ("W-03", "Lakshmi Devi", "collector"), ("W-04", "Anil Sharma", "collector"),
           ("W-05", "Meena Begum", "relief")]
ROUTES = [("R1", "Rose Gardens Morning", ["PP-01", "PP-02", "PP-03", "PP-04"], "W-01", "06:00", "08:00"),
          ("R2", "Lake View Morning", ["PP-05", "PP-06", "PP-07"], "W-02", "06:30", "08:30"),
          ("R3", "Market Street", ["PP-08", "PP-09", "PP-10"], "W-03", "07:00", "09:00"),
          ("R4", "Tech Park", ["PP-11", "PP-12"], "W-04", "09:00", "10:30")]
CATEGORIES = [("Wet / Organic", 1), ("Plastic", 1), ("Paper & Cardboard", 1), ("Glass & Metal", 1),
              ("E-waste", 0), ("Hazardous", 0), ("Reject", 0)]
PARTNERS = [("GreenCycle Plastics Pvt Ltd", ["Plastic"]), ("PaperMill Recyclers", ["Paper & Cardboard"]),
            ("MetalWorks Scrap", ["Glass & Metal"]), ("EcoCompost Unit", ["Wet / Organic"])]
# Monday 14 Dec 2026: point -> (time, wet kg, dry kg)
DAY_LOGS = {"PP-01": ("06:20", 42, 28), "PP-02": ("06:40", 38, 25), "PP-03": ("07:02", 20, 15),
            "PP-05": ("06:45", 65, 40), "PP-06": ("07:10", 55, 35), "PP-07": ("07:35", 48, 30),
            "PP-08": ("07:20", 120, 20), "PP-09": ("07:55", 30, 45), "PP-10": ("08:30", 90, 25),
            "PP-11": ("09:15", 50, 60), "PP-12": ("09:50", 80, 45)}
DEMO_DAY = date(2026, 12, 14)


def split_dry(dry):
    plastic, paper, gm = round(dry * .40, 1), round(dry * .35, 1), round(dry * .15, 1)
    return plastic, paper, gm, round(dry - plastic - paper - gm, 1)


def seed_daily_demo_activity(conn, start_day, end_day):
    """Idempotently add demo collection activity for every calendar day.

    Existing logs and explicitly recorded task outcomes are preserved.
    """
    categories = {r["category_name"]: int(r["category_id"]) for r in conn.execute(
        "SELECT category_id, category_name FROM waste_categories").fetchall()}
    admin = conn.execute("SELECT user_id FROM users WHERE username='admin'").fetchone()
    entered_by = int(admin["user_id"]) if admin else None
    # Demo routes run daily so even Sundays have scheduled activity.
    with conn:
        conn.execute("UPDATE schedules SET days_of_week='Mon,Tue,Wed,Thu,Fri,Sat,Sun' WHERE valid_from='2026-12-01'")
    day = start_day
    while day <= end_day:
        S.generate_tasks(conn, day)
        tasks = S.get_tasks(conn, day)
        for index, task in tasks.iterrows():
            task_id = int(task.task_id)
            # Preserve the original showcase day and any real/manual entries.
            if str(day) == "2026-12-14" or str(task.status) != "Pending":
                continue
            if conn.execute("SELECT 1 FROM collection_logs WHERE task_id=?", (task_id,)).fetchone():
                continue
            if (day.toordinal() + int(index)) % 17 == 0:
                planned = datetime.combine(day, datetime.strptime(str(task.planned_end), "%H:%M").time())
                S.report_missed(conn, task_id, "Vehicle delay / access issue", "Demo operations",
                                detected_at=planned + timedelta(minutes=15))
                continue
            factor = 1 + (int(index) % 5) * 0.12
            wet = round((24 + (int(index) % 7) * 8) * factor, 1)
            dry = round((14 + (int(index) % 6) * 6) * factor, 1)
            plastic, paper, glass_metal, reject = split_dry(dry)
            weights = {categories["Wet / Organic"]: wet, categories["Plastic"]: plastic,
                       categories["Paper & Cardboard"]: paper, categories["Glass & Metal"]: glass_metal,
                       categories["Reject"]: reject}
            status = "Partial" if (day.toordinal() + int(index)) % 9 == 0 else "Completed"
            planned_start = datetime.strptime(str(task.planned_start), "%H:%M").time()
            actual = datetime.combine(day, planned_start) + timedelta(minutes=8 + (int(index) % 18))
            S.save_collection_log(conn, task_id, int(task.worker_id), status, weights,
                                  actual_time=actual.strftime("%Y-%m-%d %H:%M"),
                                  remarks="Demo collection record", entered_by=entered_by, now=actual)
        day += timedelta(days=1)


def seed_demo_data(conn):
    S.create_user(conn, "admin", "admin123", "supervisor")
    area_ids = [S.add_area(conn, n, t) for n, t in AREAS]
    point_ids = {c: S.add_point(conn, c, n, area_ids[a], point_type=t) for c, n, a, t in POINTS}
    worker_ids = {c: S.add_worker(conn, c, n, role=r, joining_date="2026-01-01") for c, n, r in WORKERS}
    for code, name, _ in WORKERS:
        S.create_user(conn, name.split()[0].lower(), name.split()[0].lower() + "123", "worker", worker_ids[code])
    cat = {n: S.add_category(conn, n, bool(r)) for n, r in CATEGORIES}
    for pname, cats in PARTNERS:
        S.add_partner(conn, pname, category_ids=[cat[c] for c in cats])
    for lvl, role, mins in [(1, "Area Supervisor", 120), (2, "Senior Supervisor", 240), (3, "Admin / Municipal", 1440)]:
        S.update_escalation_rule(conn, lvl, role, mins)
    for code, name, pts, wcode, start, end in ROUTES:
        rid = S.create_route(conn, code, name)
        for pc in pts:
            S.add_point_to_route(conn, rid, point_ids[pc])
        S.create_schedule(conn, rid, worker_ids[wcode], ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat"],
                          start, end, "2026-12-01")
    # --- the 14 Dec story ---
    S.generate_tasks(conn, DEMO_DAY)
    tasks = S.get_tasks(conn, DEMO_DAY).set_index("point_code")
    for pc, (tm, wet, dry) in DAY_LOGS.items():
        t = tasks.loc[pc]
        pl, pa, gm, rj = (12, 10, 4, 2) if pc == "PP-01" else split_dry(dry)
        S.save_collection_log(conn, int(t.task_id), int(t.worker_id), "Completed",
                              {cat["Wet / Organic"]: wet, cat["Plastic"]: pl, cat["Paper & Cardboard"]: pa,
                               cat["Glass & Metal"]: gm, cat["Reject"]: rj},
                              actual_time=f"2026-12-14 {tm}", entered_by=1, now=datetime(2026, 12, 14, 10, 0))
    S.report_missed(conn, int(tasks.loc["PP-04"].task_id), "Road blocked by a water tanker",
                    "Ravi Kumar", detected_at=datetime(2026, 12, 14, 8, 0))
    # small recycling dispatch on 15 Dec (always below what was collected)
    areas = {n: i for (n, _), i in zip(AREAS, area_ids)}
    partner = {n: i for i, (n, _) in enumerate(PARTNERS, start=1)}
    dispatch = [("Plastic", "GreenCycle Plastics Pvt Ltd", [20, 30, 30, 30]),
                ("Paper & Cardboard", "PaperMill Recyclers", [15, 25, 25, 30]),
                ("Glass & Metal", "MetalWorks Scrap", [8, 12, 10, 12]),
                ("Wet / Organic", "EcoCompost Unit", [80, 130, 200, 100])]
    for cname, pname, kgs in dispatch:
        for (aname, _), kg in zip(AREAS, kgs):
            S.add_recycling_record(conn, "2026-12-15", partner[pname], cat[cname], areas[aname], kg,
                                   receipt_no=f"CH-{cname[:2].upper()}-{aname[:2].upper()}", entered_by=1)
