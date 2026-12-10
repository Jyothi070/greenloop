"""Excel import (with validation + preview) and export, using Pandas + openpyxl."""
from io import BytesIO

import pandas as pd

import services as S

TEMPLATES = {
    "pickup_points": pd.DataFrame([{"point_code": "PP-13", "point_name": "Example Gate", "area_name": "Rose Gardens",
                                    "point_type": "Household", "address": "Near main gate",
                                    "expected_volume": "medium", "contact_person": "Mr. Rao"}]),
    "workers": pd.DataFrame([{"worker_code": "W-06", "name": "Example Worker", "phone": "9000000000",
                              "role": "collector", "joining_date": "2026-12-01"}]),
}
REQUIRED = {"pickup_points": ["point_code", "point_name", "area_name"], "workers": ["worker_code", "name"]}


def to_excel_bytes(sheets: dict) -> bytes:
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        for name, df in sheets.items():
            df.to_excel(xw, sheet_name=str(name)[:31], index=False)
    return buf.getvalue()


def template_bytes(kind: str) -> bytes:
    return to_excel_bytes({kind: TEMPLATES[kind]})


def read_upload(file) -> pd.DataFrame:
    df = pd.read_excel(file, dtype=str).fillna("")
    df.columns = [str(c).strip().lower() for c in df.columns]
    return df.apply(lambda col: col.str.strip())


def validate(kind: str, df: pd.DataFrame, conn):
    """Returns (valid_rows_df, errors_df). Row numbers match Excel (header = row 1)."""
    errors, ok_idx = [], []
    missing_cols = [c for c in REQUIRED[kind] if c not in df.columns]
    if missing_cols:
        return df.iloc[0:0], pd.DataFrame([{"row": 1, "problem": f"Missing column(s): {', '.join(missing_cols)}"}])
    key = "point_code" if kind == "pickup_points" else "worker_code"
    table = "pickup_points" if kind == "pickup_points" else "workers"
    existing = {r[0].upper() for r in conn.execute(f"SELECT {key} FROM {table}")}
    areas = {r["area_name"].lower() for r in conn.execute("SELECT area_name FROM areas")}
    seen = set()
    for i, row in df.iterrows():
        n, probs = i + 2, []
        for col in REQUIRED[kind]:
            if not row[col]:
                probs.append(f"'{col}' is blank")
        code = row[key].upper()
        if code:
            if code in existing:
                probs.append(f"{key} '{code}' already exists in the database")
            if code in seen:
                probs.append(f"{key} '{code}' is duplicated in the file")
            seen.add(code)
        if kind == "pickup_points" and row["area_name"] and row["area_name"].lower() not in areas:
            probs.append(f"area '{row['area_name']}' does not exist")
        if kind == "pickup_points" and row.get("expected_volume", "") not in ("", "low", "medium", "high"):
            probs.append("expected_volume must be low, medium or high")
        if probs:
            errors.append({"row": n, "problem": "; ".join(probs)})
        else:
            ok_idx.append(i)
    return df.loc[ok_idx], pd.DataFrame(errors, columns=["row", "problem"])


def import_rows(kind: str, df: pd.DataFrame, conn) -> int:
    count = 0
    for _, r in df.iterrows():
        if kind == "pickup_points":
            area = conn.execute("SELECT area_id FROM areas WHERE lower(area_name)=?", (r["area_name"].lower(),)).fetchone()
            S.add_point(conn, r["point_code"], r["point_name"], area["area_id"], r.get("address", ""),
                        r.get("point_type", "") or "Household", r.get("expected_volume", "") or "medium",
                        r.get("contact_person", ""))
        else:
            S.add_worker(conn, r["worker_code"], r["name"], r.get("phone", ""), r.get("role", "") or "collector",
                         r.get("joining_date", "") or None)
        count += 1
    return count
