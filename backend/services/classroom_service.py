from datetime import date

import psycopg2

from db import query_all, transaction
from errors import ApiError

EDITABLE_CLASSROOM_FIELDS = ("building_name", "floor_number", "room_name", "capacity_size")
FIELD_LABELS = {"building_name": "建築物", "floor_number": "樓層",
                "room_name": "教室名稱", "capacity_size": "容納人數"}


def buildings():
    rows = query_all(
        """
        SELECT building_name, count(*) AS rooms
        FROM "CLASSROOM" WHERE status = 'Active'
        GROUP BY building_name ORDER BY building_name;
        """
    )
    return rows


def list_classrooms(building=None, keyword=None, include_removed=False):
    conds, params = [], []
    if building:
        conds.append("building_name = %s")
        params.append(building)
    if keyword:
        conds.append("(room_name ILIKE %s OR building_name ILIKE %s)")
        params += [f"%{keyword}%"] * 2
    if not include_removed:
        conds.append("status = 'Active'")
    where = ("WHERE " + " AND ".join(conds)) if conds else ""
    return query_all(
        f"""
        SELECT classroom_id, building_name, floor_number, room_name, capacity_size, status
        FROM "CLASSROOM" {where}
        ORDER BY building_name, room_name
        LIMIT 300;
        """,
        params,
    )


def booked_periods(classroom_id, on_date):
    rows = query_all(
        """
        SELECT event_period, event_id FROM "STUDY_EVENT_PERIOD"
        WHERE classroom_id = %s AND event_date = %s
        ORDER BY event_period;
        """,
        (classroom_id, on_date),
    )
    return rows


def reservations_on(on_date, building=None):
    """Booked classrooms on a date, one row per classroom."""
    params = [on_date]
    cond = ""
    if building:
        cond = "AND r.building_name = %s"
        params.append(building)
    return query_all(
        f"""
        SELECT r.classroom_id, r.building_name, r.room_name,
               array_agg(p.event_period ORDER BY p.event_period) AS periods
        FROM "STUDY_EVENT_PERIOD" p
        JOIN "CLASSROOM" r ON r.classroom_id = p.classroom_id
        WHERE p.event_date = %s {cond}
        GROUP BY r.classroom_id
        ORDER BY r.building_name, r.room_name;
        """,
        params,
    )


def _clean(data, partial=False):
    out = {}
    for f in EDITABLE_CLASSROOM_FIELDS:
        v = data.get(f)
        if v in (None, ""):
            continue
        if f in ("floor_number", "capacity_size"):
            try:
                v = int(v)
            except ValueError:
                raise ApiError(400, f"{FIELD_LABELS[f]}必須是整數。")
        out[f] = v
    if not partial:
        for f in ("building_name", "room_name", "capacity_size"):
            if f not in out:
                raise ApiError(400, f"請填寫{FIELD_LABELS[f]}。")
    if out.get("capacity_size", 1) <= 0:
        raise ApiError(400, "容納人數必須大於 0。")
    return out


def add_classroom(data):
    row = _clean(data)
    row.setdefault("floor_number", None)
    try:
        with transaction() as cur:
            cur.execute(
                """
                INSERT INTO "CLASSROOM" (building_name, floor_number, room_name, capacity_size)
                VALUES (%(building_name)s, %(floor_number)s, %(room_name)s, %(capacity_size)s)
                RETURNING classroom_id;
                """,
                row,
            )
            return cur.fetchone()["classroom_id"]
    except psycopg2.errors.StringDataRightTruncation:
        raise ApiError(400, "輸入內容過長。")


def update_classroom(classroom_id, changes):
    row = _clean(changes, partial=True)
    if not row:
        raise ApiError(400, "沒有要更新的欄位。")
    set_clause = ", ".join(f"{f} = %s" for f in row)
    with transaction() as cur:
        cur.execute(
            f'UPDATE "CLASSROOM" SET {set_clause} WHERE classroom_id = %s AND status = \'Active\';',
            list(row.values()) + [classroom_id],
        )
        if cur.rowcount == 0:
            raise ApiError(404, "找不到此教室。")


def remove_classroom(classroom_id):
    """Soft delete. Past bookings stay for the records; the classroom can no
    longer be booked. Returns how many future bookings still use it, so the
    admin knows whom to notify."""
    with transaction() as cur:
        cur.execute(
            """
            UPDATE "CLASSROOM" SET status = 'Removed'
            WHERE classroom_id = %s AND status = 'Active';
            """,
            (classroom_id,),
        )
        if cur.rowcount == 0:
            raise ApiError(404, "找不到此教室。")
        cur.execute(
            """
            SELECT count(DISTINCT event_id) AS n FROM "STUDY_EVENT_PERIOD"
            WHERE classroom_id = %s AND event_date >= %s;
            """,
            (classroom_id, date.today()),
        )
        return cur.fetchone()["n"]
