"""Settings. Every value can be overridden with an environment variable."""
import os

PG = {
    "dbname": os.getenv("PG_DB", "IM_IN_115"),
    "user": os.getenv("PG_USER", "dbta"),
    "password": os.getenv("PG_PASSWORD", "1234"),
    "host": os.getenv("PG_HOST", "127.0.0.1"),
    "port": int(os.getenv("PG_PORT", "5432")),
    # current_date / now() in SQL follow the session time zone; use Taiwan
    # time so SQL and Python agree on what "today" is.
    "options": "-c timezone=" + os.getenv("PG_TIMEZONE", "Asia/Taipei"),
}

MONGO_URI = os.getenv("MONGO_URI", "mongodb://127.0.0.1:27017")
MONGO_DB = os.getenv("MONGO_DB", "im_in")

HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "8000"))

# For the concurrency demo only: sleep this many seconds inside the
# "create study event" / "join study event" transactions after the row
# lock is taken, so that two browsers clicking at the same time clearly
# show one request waiting for the other. Keep 0 in normal use.
DEMO_TX_DELAY = float(os.getenv("DEMO_TX_DELAY", "0"))

PAGE_SIZE = 20
