import psycopg2

from db import query_one, transaction
from errors import ApiError

# Columns a user may change. Column names cannot be passed as SQL
# parameters, so only names from this whitelist are put into the SQL text.
EDITABLE_USER_FIELDS = ("user_name", "password", "email")


def sign_up(user_name, password, email):
    """Create USER + USER_ROLE('User') in ONE transaction."""
    try:
        with transaction() as cur:
            cur.execute(
                """
                INSERT INTO "USER" (user_name, password, email)
                VALUES (%s, %s, %s)
                RETURNING user_id;
                """,
                (user_name, password, email),
            )
            user_id = cur.fetchone()["user_id"]
            cur.execute(
                """INSERT INTO "USER_ROLE" (user_id, role) VALUES (%s, 'User');""",
                (user_id,),
            )
    except psycopg2.errors.UniqueViolation:
        raise ApiError(409, "此電子郵件已被註冊。")
    return user_id


def log_in(user_id, password):
    """Return the user row with an is_admin flag, or raise 401."""
    row = query_one(
        """
        SELECT u.user_id, u.user_name, u.email, u.password,
               bool_or(r.role = 'Admin') AS is_admin
        FROM "USER" u
        JOIN "USER_ROLE" r ON r.user_id = u.user_id
        WHERE u.user_id = %s
        GROUP BY u.user_id;
        """,
        (user_id,),
    )
    if row is None or row["password"] != password:
        raise ApiError(401, "User ID 或密碼錯誤。")
    row.pop("password")
    return row


def get_user(user_id):
    row = query_one(
        """
        SELECT u.user_id, u.user_name, u.email,
               array_agg(r.role ORDER BY r.role) AS roles
        FROM "USER" u
        JOIN "USER_ROLE" r ON r.user_id = u.user_id
        WHERE u.user_id = %s
        GROUP BY u.user_id;
        """,
        (user_id,),
    )
    if row is None:
        raise ApiError(404, "找不到此使用者。")
    return row


def update_user(user_id, changes):
    """UPDATE only the whitelisted columns present in `changes`."""
    fields = [f for f in EDITABLE_USER_FIELDS if changes.get(f)]
    if not fields:
        raise ApiError(400, "沒有要更新的欄位。")
    set_clause = ", ".join(f"{f} = %s" for f in fields)
    try:
        with transaction() as cur:
            cur.execute(
                f'UPDATE "USER" SET {set_clause} WHERE user_id = %s;',
                [changes[f] for f in fields] + [user_id],
            )
            if cur.rowcount == 0:
                raise ApiError(404, "找不到此使用者。")
    except psycopg2.errors.UniqueViolation:
        raise ApiError(409, "此電子郵件已被其他使用者使用。")
    except psycopg2.errors.StringDataRightTruncation:
        raise ApiError(400, "輸入內容過長。")
    return get_user(user_id)
