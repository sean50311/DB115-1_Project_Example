"""Concurrency-control demo: many clients hit the API at the same moment.

    python scripts/concurrency_demo.py [--users 10]

Scenario A  N users book the SAME classroom / date / period at once.
            Expected: exactly 1 succeeds, the rest get 409.
Scenario B  An event with exactly 1 seat left; N users join at once.
            Expected: exactly 1 succeeds, the rest get "full".
Scenario C  After the conflicts above, a normal booking still works
            (no lock was left behind -> no deadlock, unlike the 113-1 code).

The script logs in as existing sample users (it reads their passwords from
the database, which is fine for a local demo) and creates a few demo events
about 60 days from today.
"""
import argparse
import sys
import threading
from datetime import date, timedelta
from pathlib import Path

import psycopg2
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from config import PG, PORT  # noqa: E402

API = f"http://127.0.0.1:{PORT}/api"


def login(user_id, password):
    r = requests.post(f"{API}/login", json={"user_id": user_id, "password": password})
    r.raise_for_status()
    return {"Authorization": "Bearer " + r.json()["token"]}


def fire_at_once(fns):
    """Start all functions together (barrier) and collect their responses."""
    barrier = threading.Barrier(len(fns))
    results = [None] * len(fns)

    def run(i, fn):
        barrier.wait()
        results[i] = fn()

    threads = [threading.Thread(target=run, args=(i, fn)) for i, fn in enumerate(fns)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def summary(title, responses):
    ok = [r for r in responses if r.status_code in (200, 201)]
    print(f"\n== {title}")
    for i, r in enumerate(responses):
        print(f"  client {i:2d}: {r.status_code} {r.json()}")
    print(f"  -> {len(ok)} succeeded, {len(responses) - len(ok)} rejected")
    return len(ok)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--users", type=int, default=10)
    n = ap.parse_args().users

    conn = psycopg2.connect(**PG)
    cur = conn.cursor()
    cur.execute(
        """
        SELECT u.user_id, u.password FROM "USER" u
        JOIN "USER_ROLE" r ON r.user_id = u.user_id AND r.role = 'User'
        ORDER BY u.user_id LIMIT %s;
        """,
        (n + 1,),
    )
    users = cur.fetchall()
    cur.execute("""SELECT course_id FROM "COURSE" WHERE status = 'Active' ORDER BY course_id LIMIT 1;""")
    course_id = cur.fetchone()[0]

    # A classroom with no booking at all on the chosen date.
    day = date.today() + timedelta(days=60)
    cur.execute(
        """
        SELECT classroom_id FROM "CLASSROOM" c
        WHERE status = 'Active' AND capacity_size >= 20
          AND NOT EXISTS (SELECT 1 FROM "STUDY_EVENT_PERIOD" p
                          WHERE p.classroom_id = c.classroom_id AND p.event_date = %s)
        ORDER BY classroom_id LIMIT 1;
        """,
        (day,),
    )
    room = cur.fetchone()[0]
    conn.close()

    heads = [login(uid, pw) for uid, pw in users]
    print(f"Logged in {len(heads)} users. Classroom {room}, date {day}.")

    # ---------------------------------------------------------- Scenario A
    booking = {"course_id": course_id, "classroom_id": room, "user_max": 5,
               "event_date": day.isoformat(), "start_period": 10, "duration": 2,
               "content": "concurrency demo A"}
    res = fire_at_once([
        (lambda h=h: requests.post(f"{API}/events", json=booking, headers=h))
        for h in heads[:n]
    ])
    a_ok = summary(f"A. {n} users book classroom {room} on {day}, periods 10-11", res)

    # ---------------------------------------------------------- Scenario B
    owner, first, *others = heads
    r = requests.post(f"{API}/events", headers=owner, json={
        **booking, "user_max": 2, "start_period": 14, "duration": 1,
        "content": "concurrency demo B"})
    event_id = r.json()["event_id"]
    requests.post(f"{API}/events/{event_id}/join", headers=first)  # 1 of 2 seats taken
    res = fire_at_once([
        (lambda h=h: requests.post(f"{API}/events/{event_id}/join", headers=h))
        for h in others
    ])
    b_ok = summary(f"B. {len(others)} users join event {event_id} (1 seat left)", res)

    # ---------------------------------------------------------- Scenario C
    r = requests.post(f"{API}/events", headers=heads[-1], json={
        **booking, "start_period": 18, "duration": 1, "content": "concurrency demo C"})
    print(f"\n== C. booking after the conflicts: {r.status_code} {r.json()}")

    passed = a_ok == 1 and b_ok == 1 and r.status_code == 201
    print("\nRESULT:", "PASS" if passed else "FAIL")
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
