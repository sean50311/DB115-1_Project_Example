"""Generate realistic behaviour logs in MongoDB (collection user_actions).

    python scripts/seed_mongo_logs.py            # add ~50,000 logs
    python scripts/seed_mongo_logs.py --reset    # remove earlier seeded logs first

How the data is generated:
  * Time range: the 115-1 semester start (2026-09-01) until now. More
    activity on weekday evenings and in the weeks before midterms
    (early Nov) and finals (mid Dec).
  * Users: random existing users; a few heavy users do a lot more.
  * Course searches follow a long-tail (Zipf-like) popularity: a handful of
    big required courses (微積分, 普通物理, ...) get most of the searches.
    Popularity is NOT tied to how many study events a course has, so some
    courses end up with high search demand but few events — which is what
    the analysis in analysis/mongo_analytics.py looks for.
  * After a search, the user sometimes opens one of the course's events
    (view_event).
Seeded documents carry `seed: true` so they can be removed with --reset
without touching logs written by the running system.
"""
import argparse
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

import psycopg2
from pymongo import MongoClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from config import MONGO_DB, MONGO_URI, PG  # noqa: E402

START = datetime(2026, 9, 1)
random.seed(115)


def random_time(now):
    """Random timestamp, weighted towards exam weeks and evenings."""
    while True:
        t = START + timedelta(seconds=random.uniform(0, (now - START).total_seconds()))
        w = 1.0
        if datetime(2026, 10, 26) <= t <= datetime(2026, 11, 13):  # midterms
            w *= 2.5
        if t >= datetime(2026, 12, 7):  # finals approaching
            w *= 2.0
        if t.weekday() >= 5:
            w *= 0.6
        w *= {**{h: 0.2 for h in range(0, 8)}, **{h: 1.6 for h in range(19, 24)}}.get(t.hour, 1.0)
        if random.random() < w / 4:
            return t


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=50_000, help="number of search sessions")
    ap.add_argument("--reset", action="store_true")
    args = ap.parse_args()

    conn = psycopg2.connect(**PG)
    cur = conn.cursor()
    cur.execute('SELECT user_id FROM "USER" ORDER BY random() LIMIT 2500;')
    users = [r[0] for r in cur.fetchall()]
    # Course names with their course ids and some upcoming events to "view".
    cur.execute(
        """
        SELECT c.course_name,
               array_agg(DISTINCT c.course_id) AS course_ids,
               (array_agg(se.event_id ORDER BY random()) FILTER (WHERE se.status = 'Ongoing'))[1:5]
        FROM "COURSE" c
        LEFT JOIN "STUDY_EVENT" se ON se.course_id = c.course_id
        WHERE c.status = 'Active'
        GROUP BY c.course_name;
        """
    )
    courses = cur.fetchall()
    conn.close()

    random.shuffle(courses)
    # Zipf-like popularity: rank r gets weight 1 / r^1.1
    weights = [1 / (r ** 1.1) for r in range(1, len(courses) + 1)]
    # Big required courses are searched the most.
    hot = ("微積分", "普通物理", "普通化學", "經濟學原理", "計算機程式", "線性代數", "統計學", "會計學")
    for i, (name, _, _) in enumerate(courses):
        if name.startswith(hot):
            weights[i] = max(weights[i], 0.05)
    user_weights = [random.paretovariate(1.5) for _ in users]

    db = MongoClient(MONGO_URI)[MONGO_DB]
    if args.reset:
        n = db.user_actions.delete_many({"seed": True}).deleted_count
        print(f"Removed {n} seeded logs.")

    now = datetime.now()
    docs = []
    picks = random.choices(courses, weights=weights, k=args.n)
    who = random.choices(users, weights=user_weights, k=args.n)
    for (name, course_ids, event_ids), uid in zip(picks, who):
        ts = random_time(now)
        # Users often type only part of the name.
        keyword = name if random.random() < 0.6 else name[: max(2, len(name) // 2)]
        if random.random() < 0.15:  # search study events by course instead
            docs.append({"user_id": uid, "action": "search_event", "keyword": keyword,
                         "result_count": len(event_ids or []), "ts": ts, "seed": True})
        else:
            docs.append({"user_id": uid, "action": "search_course", "keyword": keyword,
                         "instructor": None, "result_count": len(course_ids),
                         "course_ids": course_ids[:20], "ts": ts, "seed": True})
        # 40% of searches lead to viewing an event of that course (if any).
        if event_ids and random.random() < 0.4:
            docs.append({"user_id": uid, "action": "view_event",
                         "event_id": random.choice(event_ids), "course_id": course_ids[0],
                         "ts": ts + timedelta(seconds=random.randint(5, 120)), "seed": True})

    db.user_actions.insert_many(docs)
    print(f"Inserted {len(docs)} logs. Collection now has "
          f"{db.user_actions.count_documents({})} documents.")


if __name__ == "__main__":
    main()
