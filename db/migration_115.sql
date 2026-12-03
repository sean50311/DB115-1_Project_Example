-- =====================================================================
-- I'm in — 115-1 schema migration
-- Apply on a database restored from the 113-1 backup (+ helper.sql).
-- Safe to run more than once.
--
--   psql -h 127.0.0.1 -U dbta -d IM_IN_115 -f db/migration_115.sql
-- =====================================================================

BEGIN;
SET LOCAL timezone = 'Asia/Taipei';   -- "today" = Taiwan date

-- ---------------------------------------------------------------------
-- 1. Soft delete: status columns instead of physical DELETE
--    (course / classroom / participation records must survive removal,
--     otherwise old study events and history would disappear)
-- ---------------------------------------------------------------------
ALTER TABLE "COURSE"
    ADD COLUMN IF NOT EXISTS status varchar(10) NOT NULL DEFAULT 'Active';
ALTER TABLE "COURSE" DROP CONSTRAINT IF EXISTS course_status_check;
ALTER TABLE "COURSE"
    ADD CONSTRAINT course_status_check CHECK (status IN ('Active', 'Removed'));

ALTER TABLE "CLASSROOM"
    ADD COLUMN IF NOT EXISTS status varchar(10) NOT NULL DEFAULT 'Active';
ALTER TABLE "CLASSROOM" DROP CONSTRAINT IF EXISTS classroom_status_check;
ALTER TABLE "CLASSROOM"
    ADD CONSTRAINT classroom_status_check CHECK (status IN ('Active', 'Removed'));

-- Leaving a study event = status 'Left' + leave_time (no DELETE).
ALTER TABLE "PARTICIPATION"
    ADD COLUMN IF NOT EXISTS status varchar(10) NOT NULL DEFAULT 'Joined',
    ADD COLUMN IF NOT EXISTS leave_time timestamp NULL;
ALTER TABLE "PARTICIPATION" DROP CONSTRAINT IF EXISTS participation_status_check;
ALTER TABLE "PARTICIPATION"
    ADD CONSTRAINT participation_status_check CHECK (status IN ('Joined', 'Left'));

-- ---------------------------------------------------------------------
-- 2. Referential triggers: no more "CASCADE everything"
--    RESTRICT: a user / course / classroom that is still referenced
--              cannot be physically deleted (use status instead).
--    CASCADE is kept only for dependent rows that have no meaning
--    without their parent (USER_ROLE, STUDY_EVENT_PERIOD.event_id).
-- ---------------------------------------------------------------------
ALTER TABLE "STUDY_EVENT" DROP CONSTRAINT IF EXISTS "STUDY_EVENT_owner_id_fkey";
ALTER TABLE "STUDY_EVENT" ADD CONSTRAINT "STUDY_EVENT_owner_id_fkey"
    FOREIGN KEY (owner_id) REFERENCES "USER"(user_id)
    ON UPDATE CASCADE ON DELETE RESTRICT;

ALTER TABLE "STUDY_EVENT" DROP CONSTRAINT IF EXISTS "STUDY_EVENT_course_id_fkey";
ALTER TABLE "STUDY_EVENT" ADD CONSTRAINT "STUDY_EVENT_course_id_fkey"
    FOREIGN KEY (course_id) REFERENCES "COURSE"(course_id)
    ON UPDATE CASCADE ON DELETE RESTRICT;

ALTER TABLE "PARTICIPATION" DROP CONSTRAINT IF EXISTS "PARTICIPATION_user_id_fkey";
ALTER TABLE "PARTICIPATION" ADD CONSTRAINT "PARTICIPATION_user_id_fkey"
    FOREIGN KEY (user_id) REFERENCES "USER"(user_id)
    ON UPDATE CASCADE ON DELETE RESTRICT;

ALTER TABLE "PARTICIPATION" DROP CONSTRAINT IF EXISTS "PARTICIPATION_event_id_fkey";
ALTER TABLE "PARTICIPATION" ADD CONSTRAINT "PARTICIPATION_event_id_fkey"
    FOREIGN KEY (event_id) REFERENCES "STUDY_EVENT"(event_id)
    ON UPDATE CASCADE ON DELETE RESTRICT;

ALTER TABLE "STUDY_EVENT_PERIOD" DROP CONSTRAINT IF EXISTS "STUDY_EVENT_PERIOD_classroom_id_fkey";
ALTER TABLE "STUDY_EVENT_PERIOD" ADD CONSTRAINT "STUDY_EVENT_PERIOD_classroom_id_fkey"
    FOREIGN KEY (classroom_id) REFERENCES "CLASSROOM"(classroom_id)
    ON UPDATE CASCADE ON DELETE RESTRICT;
-- (STUDY_EVENT_PERIOD.event_id and USER_ROLE.user_id keep CASCADE.)

-- ---------------------------------------------------------------------
-- 3. Double-booking guard at the database level
--    One classroom can be booked by at most one event per date+period.
--    This is the last line of defence behind the row lock in the backend.
-- ---------------------------------------------------------------------
ALTER TABLE "STUDY_EVENT_PERIOD" DROP CONSTRAINT IF EXISTS uq_classroom_date_period;
ALTER TABLE "STUDY_EVENT_PERIOD" ADD CONSTRAINT uq_classroom_date_period
    UNIQUE (classroom_id, event_date, event_period);

-- ---------------------------------------------------------------------
-- 4. Move the sample data into the 115 academic year (2026-09 ~ 2027-06)
--    The 113-1 data covers 2024-09 ~ 2025-06. Shift every date by 2 years
--    once (guarded so re-running does not shift again).
-- ---------------------------------------------------------------------
DO $$
BEGIN
    IF (SELECT max(event_date) FROM "STUDY_EVENT_PERIOD") < DATE '2026-01-01' THEN
        UPDATE "STUDY_EVENT_PERIOD" SET event_date = event_date + INTERVAL '2 years';
        UPDATE "PARTICIPATION"      SET join_time  = join_time  + INTERVAL '2 years';
        RAISE NOTICE 'Shifted sample dates by 2 years.';
    END IF;
END $$;

-- ---------------------------------------------------------------------
-- 5. Event status follows the event date
-- ---------------------------------------------------------------------
-- System-level job: mark events whose last period date has passed.
CREATE OR REPLACE FUNCTION finish_past_events() RETURNS integer AS $$
DECLARE
    n integer;
BEGIN
    UPDATE "STUDY_EVENT" se
    SET status = 'Finished'
    FROM (SELECT event_id, max(event_date) AS last_date
          FROM "STUDY_EVENT_PERIOD"
          GROUP BY event_id) p
    WHERE p.event_id = se.event_id
      AND se.status = 'Ongoing'
      AND p.last_date < current_date;
    GET DIAGNOSTICS n = ROW_COUNT;
    RETURN n;
END;
$$ LANGUAGE plpgsql;

-- One-off: the 113-1 statuses were assigned at random; recompute them
-- from the (shifted) dates so that Ongoing really means "not over yet".
UPDATE "STUDY_EVENT" se
SET status = CASE WHEN p.last_date < current_date THEN 'Finished' ELSE 'Ongoing' END
FROM (SELECT event_id, max(event_date) AS last_date
      FROM "STUDY_EVENT_PERIOD"
      GROUP BY event_id) p
WHERE p.event_id = se.event_id
  AND se.status IS DISTINCT FROM
      CASE WHEN p.last_date < current_date THEN 'Finished' ELSE 'Ongoing' END;

-- ---------------------------------------------------------------------
-- 6. Fix the sample roles
--    In the 113-1 data, 1,981 users had no role at all (so they could not
--    log in) and the other 2,019 were ALL admins. Every user gets 'User';
--    only 10 users keep 'Admin' (the smallest user ids among the admins).
-- ---------------------------------------------------------------------
INSERT INTO "USER_ROLE" (user_id, role)
SELECT u.user_id, 'User' FROM "USER" u
ON CONFLICT (user_id, role) DO NOTHING;

DELETE FROM "USER_ROLE"
WHERE role = 'Admin'
  AND user_id NOT IN (SELECT user_id FROM "USER_ROLE"
                      WHERE role = 'Admin'
                      ORDER BY user_id
                      LIMIT 10);

-- ---------------------------------------------------------------------
-- 7. Identity sequences
--    The sample data was bulk-loaded with explicit ids, so the identity
--    sequences still start near 1 and new rows would collide with existing
--    primary keys. Move every sequence past the current max id.
-- ---------------------------------------------------------------------
SELECT setval(pg_get_serial_sequence('"USER"', 'user_id'),
              (SELECT max(user_id) FROM "USER"));
SELECT setval(pg_get_serial_sequence('"STUDY_EVENT"', 'event_id'),
              (SELECT max(event_id) FROM "STUDY_EVENT"));
SELECT setval(pg_get_serial_sequence('"COURSE"', 'course_id'),
              (SELECT max(course_id) FROM "COURSE"));
SELECT setval(pg_get_serial_sequence('"CLASSROOM"', 'classroom_id'),
              (SELECT max(classroom_id) FROM "CLASSROOM"));

-- ---------------------------------------------------------------------
-- 8. Indexes used by the application and the analysis queries
-- ---------------------------------------------------------------------
-- Count current participants of an event (join / list available events).
CREATE INDEX IF NOT EXISTS idx_participation_event_joined
    ON "PARTICIPATION" (event_id) WHERE status = 'Joined';
-- Events per course (course search, analysis queries).
CREATE INDEX IF NOT EXISTS idx_study_event_course
    ON "STUDY_EVENT" (course_id);

COMMIT;

ANALYZE "USER", "USER_ROLE", "COURSE", "CLASSROOM",
        "STUDY_EVENT", "STUDY_EVENT_PERIOD", "PARTICIPATION";
