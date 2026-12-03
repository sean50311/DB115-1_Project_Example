"""MongoDB: behaviour logs (searches and event views).

These records are append-only, high-volume and schema-flexible (each action
carries different fields), and they are never joined in transactions, so they
live in MongoDB instead of PostgreSQL.

Collection `user_actions`, one document per action:
    {user_id, action: 'search_course' | 'search_event' | 'view_event',
     keyword?, instructor?, course_id?, event_id?, result_count?, ts}
"""
from datetime import datetime

from pymongo import ASCENDING, DESCENDING, MongoClient

from config import MONGO_DB, MONGO_URI

_client = None
_db = None


def init_mongo():
    global _client, _db
    _client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=2000)
    _db = _client[MONGO_DB]
    try:
        _db.user_actions.create_index([("action", ASCENDING), ("ts", DESCENDING)])
        _db.user_actions.create_index([("course_id", ASCENDING)])
        print("Connected to MongoDB.")
    except Exception as e:  # the app still works without logs
        print(f"[WARN] MongoDB not available: {e}")


def log_action(user_id, action, **fields):
    """Write one behaviour log. A logging failure never breaks the request."""
    if _db is None:
        return
    doc = {"user_id": int(user_id), "action": action, "ts": datetime.now(), **fields}
    try:
        _db.user_actions.insert_one(doc)
    except Exception as e:
        print(f"[WARN] log_action failed: {e}")
