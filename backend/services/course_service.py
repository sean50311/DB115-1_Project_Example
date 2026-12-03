import io

import pandas as pd
import psycopg2

from db import query_all, transaction
from errors import ApiError

EDITABLE_COURSE_FIELDS = ("course_name", "instructor_name", "department_name", "lecture_time")
FIELD_LABELS = {"course_name": "課程名稱", "instructor_name": "授課教師",
                "department_name": "開課系所", "lecture_time": "上課時間"}
# Column names in the NTU course CSV export -> our columns
CSV_COLUMNS = {"課程名稱": "course_name", "授課教師": "instructor_name",
               "授課對象": "department_name", "時間": "lecture_time"}


def search_courses(instructor=None, name=None, include_removed=False, limit=100):
    if not instructor and not name:
        raise ApiError(400, "請輸入授課教師或課程名稱。")
    conds, params = [], []
    if instructor:
        conds.append("c.instructor_name ILIKE %s")
        params.append(f"%{instructor}%")
    if name:
        conds.append("c.course_name ILIKE %s")
        params.append(f"%{name}%")
    if not include_removed:
        conds.append("c.status = 'Active'")
    params.append(limit)
    return query_all(
        f"""
        SELECT c.course_id, c.course_name, c.instructor_name, c.department_name,
               c.lecture_time, c.status,
               (SELECT count(*) FROM "STUDY_EVENT" se
                WHERE se.course_id = c.course_id AND se.status = 'Ongoing') AS ongoing_events
        FROM "COURSE" c
        WHERE {" AND ".join(conds)}
        ORDER BY c.course_name, c.course_id
        LIMIT %s;
        """,
        params,
    )


def _text(v):
    """None / empty / NaN (empty CSV cell) -> None, otherwise stripped str."""
    if v is None or (isinstance(v, float) and v != v):
        return None
    return str(v).strip() or None


def _clean(data):
    row = {f: _text(data.get(f)) for f in EDITABLE_COURSE_FIELDS}
    for f in ("course_name", "instructor_name", "lecture_time"):
        if not row[f]:
            raise ApiError(400, f"請填寫{FIELD_LABELS[f]}。")
    return row


def _insert_course(cur, row):
    cur.execute(
        """
        INSERT INTO "COURSE" (course_name, instructor_name, department_name, lecture_time)
        VALUES (%(course_name)s, %(instructor_name)s, %(department_name)s, %(lecture_time)s)
        RETURNING course_id;
        """,
        row,
    )
    return cur.fetchone()["course_id"]


def add_course(data):
    row = _clean(data)
    try:
        with transaction() as cur:
            return _insert_course(cur, row)
    except psycopg2.errors.StringDataRightTruncation:
        raise ApiError(400, "輸入內容過長。")


def update_course(course_id, changes):
    fields = [f for f in EDITABLE_COURSE_FIELDS if changes.get(f)]
    if not fields:
        raise ApiError(400, "沒有要更新的欄位。")
    set_clause = ", ".join(f"{f} = %s" for f in fields)
    with transaction() as cur:
        cur.execute(
            f'UPDATE "COURSE" SET {set_clause} WHERE course_id = %s AND status = \'Active\';',
            [changes[f] for f in fields] + [course_id],
        )
        if cur.rowcount == 0:
            raise ApiError(404, "找不到此課程。")


def remove_course(course_id):
    """Soft delete. Existing study events of the course are kept; the
    course just can no longer be found or used for new events."""
    with transaction() as cur:
        cur.execute(
            """UPDATE "COURSE" SET status = 'Removed' WHERE course_id = %s AND status = 'Active';""",
            (course_id,),
        )
        if cur.rowcount == 0:
            raise ApiError(404, "找不到此課程。")


def upload_courses(file_bytes):
    """Batch import from a CSV — ALL rows in ONE transaction.

    If any row is invalid, the exception propagates out of transaction(),
    which rolls back every row inserted before it: either the whole file
    is imported or nothing is.
    """
    df = None
    for enc in ("utf-8-sig", "big5"):
        try:
            df = pd.read_csv(io.BytesIO(file_bytes), encoding=enc, dtype=str)
            break
        except UnicodeDecodeError:
            continue
    if df is None:
        raise ApiError(400, "無法讀取檔案（請使用 UTF-8 或 Big5 編碼的 CSV）。")
    missing = [c for c in CSV_COLUMNS if c not in df.columns]
    if missing:
        raise ApiError(400, f"CSV 缺少欄位：{'、'.join(missing)}")
    df = df[list(CSV_COLUMNS)].rename(columns=CSV_COLUMNS)

    line = 1
    try:
        with transaction() as cur:
            for line, rec in enumerate(df.to_dict("records"), start=2):  # line 1 = header
                _insert_course(cur, _clean(rec))
    except ApiError as e:
        raise ApiError(400, f"第 {line} 行：{e.message}整批匯入已取消（交易已回滾）。")
    except psycopg2.Error as e:
        raise ApiError(400, f"第 {line} 行：{e.pgerror or e}整批匯入已取消（交易已回滾）。")
    return len(df)
