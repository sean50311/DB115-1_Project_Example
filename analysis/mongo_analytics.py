"""NoSQL analysis on the MongoDB behaviour logs (collection user_actions).

    python analysis/mongo_analytics.py [--days 30]

N1. Unmet demand: course keywords that students search a lot (MongoDB)
    but that have few upcoming study events (PostgreSQL).
    -> the operator can invite TAs / promote study groups for these courses.
N2. When do students use the platform: actions by weekday and hour (MongoDB).

MongoDB shell equivalent of the N1 aggregation:

    db.user_actions.aggregate([
      { $match: { action: { $in: ["search_course", "search_event"] },
                  ts: { $gte: ISODate("<now - days>") } } },
      { $group: { _id: "$keyword",
                  searches: { $sum: 1 },
                  users: { $addToSet: "$user_id" } } },
      { $project: { searches: 1, distinct_users: { $size: "$users" } } },
      { $sort: { searches: -1 } },
      { $limit: 50 }
    ])
"""
import argparse
import sys
from datetime import datetime, timedelta
from pathlib import Path

import psycopg2
from pymongo import MongoClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from config import MONGO_DB, MONGO_URI, PG  # noqa: E402


def ljust(text, width):
    """ljust that counts CJK characters as 2 columns, so tables line up."""
    import unicodedata
    w = sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)
    return text + " " * max(width - w, 0)


def top_searched_keywords(db, since, limit=50):
    pipeline = [
        {"$match": {"action": {"$in": ["search_course", "search_event"]},
                    "keyword": {"$ne": None},
                    "ts": {"$gte": since}}},
        {"$group": {"_id": "$keyword",
                    "searches": {"$sum": 1},
                    "users": {"$addToSet": "$user_id"}}},
        {"$project": {"_id": 0, "keyword": "$_id", "searches": 1,
                      "distinct_users": {"$size": "$users"}}},
        {"$sort": {"searches": -1}},
        {"$limit": limit},
    ]
    return list(db.user_actions.aggregate(pipeline))


def upcoming_events_for(cur, keyword):
    """How many upcoming (Ongoing) study events match this course keyword."""
    cur.execute(
        """
        SELECT count(*)
        FROM "STUDY_EVENT" se
        JOIN "COURSE" c ON c.course_id = se.course_id
        WHERE c.course_name ILIKE %s AND se.status = 'Ongoing';
        """,
        (f"%{keyword}%",),
    )
    return cur.fetchone()[0]


def activity_by_weekday_hour(db, since):
    pipeline = [
        {"$match": {"ts": {"$gte": since}}},
        {"$group": {"_id": {"dow": {"$isoDayOfWeek": "$ts"}, "hour": {"$hour": "$ts"}},
                    "n": {"$sum": 1}}},
    ]
    grid = {}
    for row in db.user_actions.aggregate(pipeline):
        grid[(row["_id"]["dow"], row["_id"]["hour"])] = row["n"]
    return grid


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    days = ap.parse_args().days
    since = datetime.now() - timedelta(days=days)

    db = MongoClient(MONGO_URI)[MONGO_DB]
    conn = psycopg2.connect(**PG)
    cur = conn.cursor()

    # ------------------------------------------------------------- N1
    print(f"== N1 unmet demand: most searched keywords in the last {days} days")
    rows = []
    for r in top_searched_keywords(db, since):
        events = upcoming_events_for(cur, r["keyword"])
        rows.append({**r, "upcoming_events": events,
                     "searches_per_event": round(r["searches"] / (events + 1), 1)})
    rows.sort(key=lambda r: r["searches_per_event"], reverse=True)
    print(f"{'keyword':<26}{'searches':>9}{'users':>7}{'events':>8}{'search/event':>14}")
    for r in rows[:15]:
        print(f"{ljust(r['keyword'], 26)}{r['searches']:>9}{r['distinct_users']:>7}"
              f"{r['upcoming_events']:>8}{r['searches_per_event']:>14}")

    # ------------------------------------------------------------- N2
    print(f"\n== N2 actions by weekday (rows) and hour block (columns), last {days} days")
    grid = activity_by_weekday_hour(db, since)
    blocks = [(0, 8), (8, 12), (12, 16), (16, 19), (19, 24)]
    print("     " + "".join(f"{f'{a:02d}-{b:02d}':>9}" for a, b in blocks))
    for dow, name in enumerate(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"], start=1):
        cells = [sum(grid.get((dow, h), 0) for h in range(a, b)) for a, b in blocks]
        print(f"{name:<5}" + "".join(f"{c:>9}" for c in cells))

    conn.close()


if __name__ == "__main__":
    main()
