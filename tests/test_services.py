import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import db
import excel_utils as X
import services as S
from seed import seed_demo_data


@pytest.fixture()
def conn():
    c = db.get_connection(":memory:")
    db.init_db(c)
    seed_demo_data(c)
    yield c
    c.close()


def _cat(conn, name):
    return conn.execute("SELECT category_id FROM waste_categories WHERE category_name=?", (name,)).fetchone()[0]


def test_generate_tasks_no_duplicates(conn):
    assert S.generate_tasks(conn, date(2026, 12, 15)) == 12          # Tuesday
    assert S.generate_tasks(conn, date(2026, 12, 15)) == 0           # second press
    assert S.generate_tasks(conn, date(2026, 12, 20)) == 0           # Sunday: nothing scheduled


def test_demo_day_totals_match_briefing(conn):
    df = S.collection_detail_df(conn, "2026-12-14", "2026-12-14")
    by_area = df.groupby("area_name").weight_kg.sum().round(1).to_dict()
    assert by_area == {"Rose Gardens": 168.0, "Lake View Apartments": 273.0,
                       "Market Street": 330.0, "Tech Park Colony": 235.0}
    assert round(df.weight_kg.sum(), 1) == 1006.0
    k = S.dashboard_kpis(conn, "2026-12-14")
    assert (k["scheduled"], k["completed"], k["missed"]) == (12, 11, 1)
    assert k["completion_pct"] == 91.7


def test_duplicate_log_and_bad_weights_rejected(conn):
    S.generate_tasks(conn, date(2026, 12, 15))
    t = S.get_tasks(conn, date(2026, 12, 15)).iloc[0]
    wet = _cat(conn, "Wet / Organic")
    with pytest.raises(S.ValidationError):
        S.save_collection_log(conn, int(t.task_id), int(t.worker_id), "Completed", {wet: 0})
    with pytest.raises(S.ValidationError):
        S.save_collection_log(conn, int(t.task_id), int(t.worker_id), "Completed", {wet: -5})
    with pytest.raises(S.ValidationError):
        S.save_collection_log(conn, int(t.task_id), int(t.worker_id), "Completed", {wet: 900})
    S.save_collection_log(conn, int(t.task_id), int(t.worker_id), "Completed", {wet: 10})
    with pytest.raises(S.ValidationError):
        S.save_collection_log(conn, int(t.task_id), int(t.worker_id), "Completed", {wet: 10})


def test_detect_missed_is_idempotent(conn):
    S.generate_tasks(conn, date(2026, 12, 15))
    now = datetime(2026, 12, 15, 8, 31)       # R1 deadline 08:30, R2 09:00 ...
    assert S.detect_missed_pickups(conn, now) == 4   # only R1's 4 points are overdue
    assert S.detect_missed_pickups(conn, now) == 0


def test_escalation_levels_and_resolution(conn):
    # PP-04 case from the seed: detected 14-Dec 08:00, L1 limit 120 min, L2 240 min
    S.check_escalations(conn, datetime(2026, 12, 14, 9, 59))
    assert conn.execute("SELECT current_level FROM missed_pickups").fetchone()[0] == 1
    S.check_escalations(conn, datetime(2026, 12, 14, 10, 1))
    assert conn.execute("SELECT current_level FROM missed_pickups").fetchone()[0] == 2
    S.check_escalations(conn, datetime(2026, 12, 14, 14, 1))
    row = conn.execute("SELECT current_level,status FROM missed_pickups").fetchone()
    assert (row[0], row[1]) == (3, "Escalated")
    assert len(S.escalation_history_df(conn, 1)) == 2
    # relief worker fixes it
    meena = conn.execute("SELECT worker_id FROM workers WHERE worker_code='W-05'").fetchone()[0]
    S.assign_relief(conn, 1, meena)
    task = S.get_tasks(conn, date(2026, 12, 14)).query("point_code=='PP-04'").iloc[0]
    S.save_collection_log(conn, int(task.task_id), meena, "Completed",
                          {_cat(conn, "Wet / Organic"): 28, _cat(conn, "Plastic"): 17},
                          now=datetime(2026, 12, 14, 15, 0))
    case = conn.execute("SELECT status, resolved_log_id FROM missed_pickups").fetchone()
    assert case["status"] == "Resolved" and case["resolved_log_id"] is not None
    S.check_escalations(conn, datetime(2026, 12, 20, 0, 0))   # must not escalate resolved cases
    assert conn.execute("SELECT current_level FROM missed_pickups").fetchone()[0] == 3


def test_recycling_rules(conn):
    wet = _cat(conn, "Wet / Organic")
    plastic_partner = conn.execute("SELECT partner_id FROM recycling_partners WHERE partner_name LIKE 'GreenCycle%'").fetchone()[0]
    area = conn.execute("SELECT area_id FROM areas WHERE area_name='Rose Gardens'").fetchone()[0]
    with pytest.raises(S.ValidationError):                       # partner does not accept wet waste
        S.add_recycling_record(conn, "2026-12-16", plastic_partner, wet, area, 10)
    plastic = _cat(conn, "Plastic")
    _, warn = S.add_recycling_record(conn, "2026-12-16", plastic_partner, plastic, area, 500)
    assert warn is not None                                      # more than collected -> warning only


def test_collected_vs_recycled_no_divide_by_zero(conn):
    df = S.collected_vs_recycled(conn, "2026-01-01", "2026-01-31")   # no data in January
    assert (df["recycling_pct"] == 0).all()
    df = S.collected_vs_recycled(conn, "2026-12-14", "2026-12-15")
    assert df.iloc[-1]["area_name"] == "TOTAL" and df.iloc[-1]["recycled_kg"] > 0


def test_route_rule_one_active_route_per_point(conn):
    rid = S.create_route(conn, "R9", "Test route")
    p = conn.execute("SELECT point_id FROM pickup_points WHERE point_code='PP-01'").fetchone()[0]
    with pytest.raises(S.ValidationError):
        S.add_point_to_route(conn, rid, p)


def test_excel_validation_reports_errors(conn):
    df = pd.DataFrame([
        {"point_code": "PP-01", "point_name": "Dup", "area_name": "Rose Gardens"},       # exists in DB
        {"point_code": "PP-20", "point_name": "Nowhere", "area_name": "Unknown Area"},   # unknown area
        {"point_code": "PP-21", "point_name": "", "area_name": "Rose Gardens"},          # blank name
        {"point_code": "PP-22", "point_name": "Good", "area_name": "Rose Gardens"}])
    valid, errors = X.validate("pickup_points", df, conn)
    assert len(errors) == 3 and len(valid) == 1
    assert X.import_rows("pickup_points", valid, conn) == 1


def test_login_and_hashing(conn):
    assert S.authenticate(conn, "admin", "admin123") is not None
    assert S.authenticate(conn, "admin", "wrong") is None
    assert "admin123" not in conn.execute("SELECT password_hash FROM users WHERE username='admin'").fetchone()[0]


def test_unusual_weight_flag(conn):
    assert isinstance(S.flag_unusual_weights(conn), pd.DataFrame)
