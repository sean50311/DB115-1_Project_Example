"""I'm in — 115-1 example backend (Flask REST API).

    python backend/app.py

Serves the JSON API under /api/* and the web frontend (../frontend) at /.
"""
import threading
from datetime import date, datetime
from pathlib import Path

from flask import Flask, g, jsonify, request, send_from_directory
from flask.json.provider import DefaultJSONProvider

import auth
import db
import mongo
from auth import admin_required, login_required
from config import HOST, PORT
from errors import ApiError
from services import classroom_service, course_service, event_service, user_service

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


class JSONProvider(DefaultJSONProvider):
    """Dates as ISO strings (2026-12-01) instead of HTTP-date strings."""

    @staticmethod
    def default(o):
        if isinstance(o, (date, datetime)):
            return o.isoformat(sep=" ", timespec="seconds") if isinstance(o, datetime) else o.isoformat()
        return DefaultJSONProvider.default(o)


app = Flask(__name__, static_folder=None)
app.json = JSONProvider(app)


@app.errorhandler(ApiError)
def handle_api_error(e):
    return jsonify(error=e.message), e.status


def body():
    return request.get_json(silent=True) or {}


def int_arg(name, default=None):
    v = request.args.get(name)
    try:
        return int(v) if v not in (None, "") else default
    except ValueError:
        raise ApiError(400, f"{name} 必須是整數。")


# ------------------------------------------------------------- frontend
@app.get("/")
def index():
    return send_from_directory(FRONTEND_DIR, "index.html")


@app.get("/static/<path:name>")
def static_files(name):
    return send_from_directory(FRONTEND_DIR, name)


# --------------------------------------------------------- auth / account
@app.post("/api/signup")
def signup():
    d = body()
    if not all(d.get(k) for k in ("user_name", "password", "email")):
        raise ApiError(400, "請填寫使用者名稱、電子郵件與密碼。")
    user_id = user_service.sign_up(d["user_name"], d["password"], d["email"])
    return jsonify(user_id=user_id), 201


@app.post("/api/login")
def login():
    d = body()
    try:
        user_id = int(d.get("user_id"))
    except (TypeError, ValueError):
        raise ApiError(400, "User ID 必須是數字。")
    user = user_service.log_in(user_id, d.get("password", ""))
    token = auth.create_session(user["user_id"], user["is_admin"])
    return jsonify(token=token, user=user)


@app.post("/api/logout")
@login_required
def logout():
    auth.drop_session(g.token)
    return jsonify(ok=True)


@app.get("/api/me")
@login_required
def me():
    return jsonify(user_service.get_user(g.user_id))


@app.patch("/api/me")
@login_required
def update_me():
    return jsonify(user_service.update_user(g.user_id, body()))


@app.get("/api/me/history")
@login_required
def my_history():
    return jsonify(event_service.history(g.user_id))


# ---------------------------------------------------- courses / classrooms
@app.get("/api/courses")
@login_required
def courses():
    instructor = request.args.get("instructor", "").strip()
    name = request.args.get("name", "").strip()
    rows = course_service.search_courses(instructor, name)
    mongo.log_action(g.user_id, "search_course", keyword=name or None,
                     instructor=instructor or None, result_count=len(rows),
                     course_ids=[r["course_id"] for r in rows[:20]])
    return jsonify(rows)


@app.get("/api/buildings")
@login_required
def buildings():
    return jsonify(classroom_service.buildings())


@app.get("/api/classrooms")
@login_required
def classrooms():
    return jsonify(classroom_service.list_classrooms(
        request.args.get("building"), request.args.get("q")))


@app.get("/api/classrooms/<int:classroom_id>/booked")
@login_required
def classroom_booked(classroom_id):
    on = request.args.get("date") or date.today().isoformat()
    return jsonify(classroom_service.booked_periods(classroom_id, on))


@app.get("/api/reservations")
@login_required
def reservations():
    on = request.args.get("date") or date.today().isoformat()
    return jsonify(classroom_service.reservations_on(on, request.args.get("building")))


# --------------------------------------------------------- study events
@app.get("/api/events")
@login_required
def events():
    course = request.args.get("course", "").strip()
    page = max(int_arg("page", 1), 1)
    result = event_service.list_available_events(course or None, page)
    if course and page == 1:
        mongo.log_action(g.user_id, "search_event", keyword=course,
                         result_count=len(result["items"]))
    return jsonify(result)


@app.get("/api/events/<int:event_id>")
@login_required
def event_detail(event_id):
    ev = event_service.get_event(event_id, g.user_id)
    mongo.log_action(g.user_id, "view_event", event_id=event_id, course_id=ev["course_id"])
    return jsonify(ev)


@app.post("/api/events")
@login_required
def create_event():
    event_id = event_service.create_event(g.user_id, body())
    return jsonify(event_id=event_id), 201


@app.post("/api/events/<int:event_id>/join")
@login_required
def join_event(event_id):
    event_service.join_event(g.user_id, event_id)
    return jsonify(ok=True)


@app.post("/api/events/<int:event_id>/leave")
@login_required
def leave_event(event_id):
    event_service.leave_event(g.user_id, event_id)
    return jsonify(ok=True)


# ----------------------------------------------------------------- admin
@app.get("/api/admin/courses")
@admin_required
def admin_courses():
    return jsonify(course_service.search_courses(
        request.args.get("instructor", "").strip(), request.args.get("name", "").strip(),
        include_removed=True))


@app.post("/api/admin/courses")
@admin_required
def admin_add_course():
    return jsonify(course_id=course_service.add_course(body())), 201


@app.patch("/api/admin/courses/<int:course_id>")
@admin_required
def admin_update_course(course_id):
    course_service.update_course(course_id, body())
    return jsonify(ok=True)


@app.delete("/api/admin/courses/<int:course_id>")
@admin_required
def admin_remove_course(course_id):
    course_service.remove_course(course_id)
    return jsonify(ok=True)


@app.post("/api/admin/courses/upload")
@admin_required
def admin_upload_courses():
    f = request.files.get("file")
    if f is None:
        raise ApiError(400, "請選擇要上傳的檔案。")
    n = course_service.upload_courses(f.read())
    return jsonify(imported=n)


@app.get("/api/admin/classrooms")
@admin_required
def admin_classrooms():
    return jsonify(classroom_service.list_classrooms(
        request.args.get("building"), request.args.get("q"), include_removed=True))


@app.post("/api/admin/classrooms")
@admin_required
def admin_add_classroom():
    return jsonify(classroom_id=classroom_service.add_classroom(body())), 201


@app.patch("/api/admin/classrooms/<int:classroom_id>")
@admin_required
def admin_update_classroom(classroom_id):
    classroom_service.update_classroom(classroom_id, body())
    return jsonify(ok=True)


@app.delete("/api/admin/classrooms/<int:classroom_id>")
@admin_required
def admin_remove_classroom(classroom_id):
    n = classroom_service.remove_classroom(classroom_id)
    return jsonify(ok=True, future_events_affected=n)


@app.get("/api/admin/users/<int:user_id>")
@admin_required
def admin_user(user_id):
    return jsonify(user=user_service.get_user(user_id), **event_service.history(user_id))


@app.patch("/api/admin/users/<int:user_id>")
@admin_required
def admin_update_user(user_id):
    return jsonify(user_service.update_user(user_id, body()))


@app.get("/api/admin/events")
@admin_required
def admin_events():
    course = request.args.get("course", "").strip()
    if not course:
        raise ApiError(400, "請輸入課程名稱。")
    return jsonify(event_service.search_events(course))


@app.get("/api/admin/events/<int:event_id>/participants")
@admin_required
def admin_event_participants(event_id):
    return jsonify(event_service.participants(event_id))


# ------------------------------------------------------------ system job
def finish_events_periodically(interval_sec=3600):
    """System-level job: mark past events as Finished, at start-up and hourly."""
    try:
        n = event_service.finish_past_events()
        print(f"[job] finish_past_events: {n} event(s) marked Finished.")
    except Exception as e:
        print(f"[job] finish_past_events failed: {e}")
    t = threading.Timer(interval_sec, finish_events_periodically, args=(interval_sec,))
    t.daemon = True
    t.start()


if __name__ == "__main__":
    db.init_pool()
    mongo.init_mongo()
    finish_events_periodically()
    print(f"Open http://{HOST}:{PORT}/ in your browser.")
    # threaded=True: every request runs in its own thread -> many clients at once.
    app.run(host=HOST, port=PORT, threaded=True)
