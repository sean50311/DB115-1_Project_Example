"""Study events: list / create / join / leave / history.

Concurrency control lives in create_event() and join_event().
"""
import time
from datetime import date

import psycopg2

from config import DEMO_TX_DELAY, PAGE_SIZE
from db import query_all, query_one, transaction
from errors import ApiError

FIRST_PERIOD, LAST_PERIOD, MAX_DURATION = 8, 21, 3

# One row per event with its date / periods / room / current participants.
# An event's periods are always on one date in one classroom, so min/max
# over STUDY_EVENT_PERIOD gives date, start and end period.
EVENT_SUMMARY = """
SELECT se.event_id, se.owner_id, u.user_name AS owner_name,
       se.course_id, c.course_name, c.instructor_name,
       se.content, se.user_max, se.status,
       p.event_date, p.start_period, p.end_period,
       p.classroom_id, r.building_name, r.room_name,
       (SELECT count(*) FROM "PARTICIPATION" pa
        WHERE pa.event_id = se.event_id AND pa.status = 'Joined') AS joined
       {extra_cols}
FROM "STUDY_EVENT" se
JOIN "COURSE" c ON c.course_id = se.course_id
JOIN "USER" u ON u.user_id = se.owner_id
LEFT JOIN LATERAL (
    SELECT min(event_date) AS event_date,
           min(event_period) AS start_period,
           max(event_period) AS end_period,
           min(classroom_id) AS classroom_id
    FROM "STUDY_EVENT_PERIOD"
    WHERE event_id = se.event_id
) p ON true
LEFT JOIN "CLASSROOM" r ON r.classroom_id = p.classroom_id
{extra_join}
"""


def _summary(extra_cols="", extra_join=""):
    return EVENT_SUMMARY.format(extra_cols=extra_cols, extra_join=extra_join)


# ------------------------------------------------------------------ read
def list_available_events(course_keyword=None, page=1):
    """Ongoing, not-yet-held, not-full events, ordered by time.

    Written to walk idx_event_date_classroom in date order and stop after
    one page (see analysis/perf_list_events.sql for the comparison with the
    GROUP BY version: ~0.7-1.4 s -> ~20-40 ms on 788k period rows).
    """
    params = []
    course_filter = ""
    if course_keyword:
        course_filter = "AND c.course_name ILIKE %s"
        params.append(f"%{course_keyword}%")
    params += [PAGE_SIZE + 1, (page - 1) * PAGE_SIZE]

    rows = query_all(
        f"""
        SELECT se.event_id, se.course_id, c.course_name, c.instructor_name,
               se.content, se.user_max, p.event_date,
               p.event_period AS start_period,
               p.event_period + (SELECT count(*) FROM "STUDY_EVENT_PERIOD" x
                                 WHERE x.event_id = se.event_id) - 1 AS end_period,
               r.building_name, r.room_name, j.joined
        FROM "STUDY_EVENT_PERIOD" p
        JOIN "STUDY_EVENT" se ON se.event_id = p.event_id AND se.status = 'Ongoing'
        JOIN "COURSE" c ON c.course_id = se.course_id
        JOIN "CLASSROOM" r ON r.classroom_id = p.classroom_id
        CROSS JOIN LATERAL (
            SELECT count(*) AS joined FROM "PARTICIPATION" pa
            WHERE pa.event_id = se.event_id AND pa.status = 'Joined'
        ) j
        WHERE p.event_date >= current_date
          -- keep only the first period row of each event
          AND NOT EXISTS (SELECT 1 FROM "STUDY_EVENT_PERIOD" q
                          WHERE q.event_id = p.event_id
                            AND q.event_period < p.event_period)
          AND j.joined < se.user_max
          {course_filter}
        ORDER BY p.event_date, p.event_period, se.event_id
        LIMIT %s OFFSET %s;
        """,
        params,
    )
    return {"items": rows[:PAGE_SIZE], "page": page, "has_more": len(rows) > PAGE_SIZE}


def get_event(event_id, viewer_id=None):
    extra_cols, extra_join, params = "", "", [event_id]
    if viewer_id is not None:
        extra_cols = ", (me.status = 'Joined') AS i_joined"
        extra_join = ('LEFT JOIN "PARTICIPATION" me '
                      'ON me.event_id = se.event_id AND me.user_id = %s')
        params = [viewer_id, event_id]
    row = query_one(_summary(extra_cols, extra_join) + "WHERE se.event_id = %s;", params)
    if row is None:
        raise ApiError(404, "找不到此讀書會。")
    return row


def history(user_id):
    """Events I hold + events I joined (including ones I left)."""
    held = query_all(
        _summary() + "WHERE se.owner_id = %s ORDER BY p.event_date DESC NULLS LAST;",
        (user_id,),
    )
    joined = query_all(
        _summary(
            ", my.status AS my_status, my.join_time, my.leave_time",
            'JOIN "PARTICIPATION" my ON my.event_id = se.event_id',
        )
        + "WHERE my.user_id = %s ORDER BY p.event_date DESC NULLS LAST;",
        (user_id,),
    )
    return {"held": held, "joined": joined}


def search_events(course_keyword, limit=100):
    """Admin: all events (any status) of courses matching a keyword."""
    return query_all(
        _summary()
        + "WHERE c.course_name ILIKE %s ORDER BY p.event_date DESC NULLS LAST LIMIT %s;",
        (f"%{course_keyword}%", limit),
    )


def participants(event_id):
    return query_all(
        """
        SELECT u.user_id, u.user_name, pa.status, pa.join_time, pa.leave_time
        FROM "PARTICIPATION" pa
        JOIN "USER" u ON u.user_id = pa.user_id
        WHERE pa.event_id = %s
        ORDER BY pa.join_time;
        """,
        (event_id,),
    )


# ----------------------------------------------------------------- write
def _validate_new_event(data):
    try:
        course_id = int(data["course_id"])
        classroom_id = int(data["classroom_id"])
        user_max = int(data["user_max"])
        event_date = date.fromisoformat(data["event_date"])
        start = int(data["start_period"])
        duration = int(data["duration"])
    except (KeyError, TypeError, ValueError):
        raise ApiError(400, "欄位缺漏或格式錯誤。")
    if event_date < date.today():
        raise ApiError(400, "這個日期已經過了。")
    if not 1 <= duration <= MAX_DURATION:
        raise ApiError(400, f"時間長度必須是 1 到 {MAX_DURATION} 節。")
    if start < FIRST_PERIOD or start + duration - 1 > LAST_PERIOD:
        raise ApiError(400, f"節次必須介於第 {FIRST_PERIOD} 到第 {LAST_PERIOD} 節之間。")
    if user_max < 2:
        raise ApiError(400, "人數上限至少為 2 人。")
    content = (data.get("content") or "").strip()[:100] or None
    return course_id, classroom_id, user_max, event_date, start, duration, content


def create_event(owner_id, data):
    """Create a study event and book the classroom — ONE transaction.

    Concurrency control:
      1. SELECT ... FOR UPDATE on the CLASSROOM row. Two requests booking the
         same classroom are serialized: the second one waits here until the
         first commits, and then sees the first one's booking.
      2. Check that none of the requested periods is booked.
      3. Insert STUDY_EVENT + STUDY_EVENT_PERIOD rows (Create_Study_Group).
      4. The UNIQUE (classroom_id, event_date, event_period) constraint is the
         last line of defence if any code path forgets step 1.
    """
    course_id, classroom_id, user_max, event_date, start, duration, content = \
        _validate_new_event(data)
    end = start + duration - 1

    try:
        with transaction() as cur:
            cur.execute(
                """
                SELECT capacity_size FROM "CLASSROOM"
                WHERE classroom_id = %s AND status = 'Active'
                FOR UPDATE;
                """,
                (classroom_id,),
            )
            room = cur.fetchone()
            if room is None:
                raise ApiError(404, "找不到此教室。")
            if user_max > room["capacity_size"]:
                raise ApiError(400, f"此教室最多只能容納 {room['capacity_size']} 人。")

            cur.execute(
                """SELECT 1 FROM "COURSE" WHERE course_id = %s AND status = 'Active';""",
                (course_id,),
            )
            if cur.fetchone() is None:
                raise ApiError(404, "找不到此課程。")

            if DEMO_TX_DELAY:
                time.sleep(DEMO_TX_DELAY)

            cur.execute(
                """
                SELECT event_period FROM "STUDY_EVENT_PERIOD"
                WHERE classroom_id = %s AND event_date = %s
                  AND event_period BETWEEN %s AND %s
                ORDER BY event_period;
                """,
                (classroom_id, event_date, start, end),
            )
            taken = [r["event_period"] for r in cur.fetchall()]
            if taken:
                raise ApiError(409, f"此教室的第 {'、'.join(map(str, taken))} 節已被借用。")

            cur.execute(
                "SELECT create_study_group(%s, %s, %s, %s, %s, %s, %s, %s) AS event_id;",
                (content, user_max, course_id, owner_id,
                 event_date, start, duration, classroom_id),
            )
            return cur.fetchone()["event_id"]
    except psycopg2.errors.UniqueViolation as e:
        if e.diag.constraint_name == "uq_classroom_date_period":
            raise ApiError(409, "此教室的這個時段剛被其他人借走了。")
        raise


def join_event(user_id, event_id):
    """Join a study event — ONE transaction.

    Concurrency control: SELECT ... FOR UPDATE on the STUDY_EVENT row, so
    that joins to the same event run one at a time. Without the lock two
    users could both read "1 seat left" and both join (lost update).
    """
    with transaction() as cur:
        cur.execute(
            """
            SELECT se.user_max, se.owner_id
            FROM "STUDY_EVENT" se
            WHERE se.event_id = %s AND se.status = 'Ongoing'
            FOR UPDATE;
            """,
            (event_id,),
        )
        event = cur.fetchone()
        if event is None:
            raise ApiError(404, "找不到此讀書會，或讀書會已結束。")

        cur.execute(
            """SELECT min(event_date) AS d FROM "STUDY_EVENT_PERIOD" WHERE event_id = %s;""",
            (event_id,),
        )
        d = cur.fetchone()["d"]
        if d is None or d < date.today():
            raise ApiError(409, "此讀書會已經舉行過了。")

        if DEMO_TX_DELAY:
            time.sleep(DEMO_TX_DELAY)

        cur.execute(
            """
            SELECT status FROM "PARTICIPATION"
            WHERE user_id = %s AND event_id = %s;
            """,
            (user_id, event_id),
        )
        mine = cur.fetchone()
        if mine and mine["status"] == "Joined":
            raise ApiError(409, "你已經加入此讀書會了。")

        cur.execute(
            """
            SELECT count(*) AS n FROM "PARTICIPATION"
            WHERE event_id = %s AND status = 'Joined';
            """,
            (event_id,),
        )
        if cur.fetchone()["n"] >= event["user_max"]:
            raise ApiError(409, "此讀書會已額滿。")

        # A user who left before re-joins by updating the same row.
        cur.execute(
            """
            INSERT INTO "PARTICIPATION" (user_id, event_id, join_time, status)
            VALUES (%s, %s, now(), 'Joined')
            ON CONFLICT (user_id, event_id)
            DO UPDATE SET status = 'Joined', join_time = now(), leave_time = NULL;
            """,
            (user_id, event_id),
        )


def leave_event(user_id, event_id):
    """Soft delete: mark the participation as Left (no DELETE)."""
    with transaction() as cur:
        cur.execute(
            """
            UPDATE "PARTICIPATION" pa
            SET status = 'Left', leave_time = now()
            FROM "STUDY_EVENT" se
            WHERE pa.event_id = se.event_id
              AND pa.user_id = %s AND pa.event_id = %s
              AND pa.status = 'Joined' AND se.status = 'Ongoing';
            """,
            (user_id, event_id),
        )
        if cur.rowcount == 0:
            raise ApiError(404, "你沒有參加這場進行中的讀書會。")


def finish_past_events():
    """System job: mark past events as Finished (SQL function in migration)."""
    row = query_one("SELECT finish_past_events() AS n;")
    return row["n"]
