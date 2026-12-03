-- =====================================================================
-- Performance comparison material for the report (§4.2.3).
--
--   psql -h 127.0.0.1 -U dbta -d IM_IN_115 -f analysis/perf_list_events.sql
--
-- Measured on: 300,000 STUDY_EVENT, 788,845 STUDY_EVENT_PERIOD,
-- 874,705 PARTICIPATION rows (PostgreSQL 16, laptop).
-- =====================================================================
\timing on
\pset pager off
SET timezone = 'Asia/Taipei';

-- ---------------------------------------------------------------------
-- Case 1. "List available study events" (the most frequently used and the
--         heaviest user-facing query; the 113-1 version returned all rows
--         and took ~30 s to transfer)
-- ---------------------------------------------------------------------

-- 1-A. Straightforward version: aggregate every period row into one row per
--      event, THEN filter / sort / take one page.
--      Measured: ~0.7-1.4 s (warm-cold cache). The GROUP BY must read all ~550k future period
--      rows before it can sort, even though we only need 20 rows.
\echo '== 1-A GROUP BY first, then LIMIT'
EXPLAIN (ANALYZE, COSTS OFF, SUMMARY ON)
SELECT se.event_id, c.course_name, se.content, se.user_max,
       p.event_date, p.start_period, p.end_period, r.building_name, r.room_name
FROM (SELECT event_id, min(event_date) AS event_date, min(classroom_id) AS classroom_id,
             min(event_period) AS start_period, max(event_period) AS end_period
      FROM "STUDY_EVENT_PERIOD"
      WHERE event_date >= current_date
      GROUP BY event_id) p
JOIN "STUDY_EVENT" se ON se.event_id = p.event_id AND se.status = 'Ongoing'
JOIN "COURSE" c ON c.course_id = se.course_id
JOIN "CLASSROOM" r ON r.classroom_id = p.classroom_id
WHERE (SELECT count(*) FROM "PARTICIPATION" pa
       WHERE pa.event_id = se.event_id AND pa.status = 'Joined') < se.user_max
ORDER BY p.event_date, p.start_period, se.event_id
LIMIT 20;

-- 1-B. Rewritten version (used in backend/services/event_service.py):
--      take each event's FIRST period row directly (NOT EXISTS an earlier
--      period), so rows come out of idx_event_date_classroom already in
--      date order and the executor can stop after 20 qualifying rows.
--      Measured: ~20-40 ms (30-35x faster).
\echo '== 1-B walk the date index and stop after one page'
EXPLAIN (ANALYZE, COSTS OFF, SUMMARY ON)
SELECT se.event_id, c.course_name, se.content, se.user_max, p.event_date,
       p.event_period AS start_period, r.building_name, r.room_name, j.joined
FROM "STUDY_EVENT_PERIOD" p
JOIN "STUDY_EVENT" se ON se.event_id = p.event_id AND se.status = 'Ongoing'
JOIN "COURSE" c ON c.course_id = se.course_id
JOIN "CLASSROOM" r ON r.classroom_id = p.classroom_id
CROSS JOIN LATERAL (SELECT count(*) AS joined FROM "PARTICIPATION" pa
                    WHERE pa.event_id = se.event_id AND pa.status = 'Joined') j
WHERE p.event_date >= current_date
  AND NOT EXISTS (SELECT 1 FROM "STUDY_EVENT_PERIOD" q
                  WHERE q.event_id = p.event_id AND q.event_period < p.event_period)
  AND j.joined < se.user_max
ORDER BY p.event_date, p.event_period, se.event_id
LIMIT 20;

-- ---------------------------------------------------------------------
-- Case 2. Effect of the partial index idx_participation_event_joined
--         (count current participants of one event — run for every row
--         of the list above and inside "join study event")
-- ---------------------------------------------------------------------
\echo '== 2-A without the partial index'
BEGIN;
DROP INDEX idx_participation_event_joined;
EXPLAIN (ANALYZE, COSTS OFF, SUMMARY ON)
SELECT count(*) FROM "PARTICIPATION" WHERE event_id = 123456 AND status = 'Joined';
ROLLBACK;   -- DDL is transactional in PostgreSQL: the index comes back

\echo '== 2-B with the partial index'
EXPLAIN (ANALYZE, COSTS OFF, SUMMARY ON)
SELECT count(*) FROM "PARTICIPATION" WHERE event_id = 123456 AND status = 'Joined';
-- Without the index: parallel sequential scan of 874k rows (~25 ms).
-- With the index: index scan of a few entries (<0.1 ms).

-- ---------------------------------------------------------------------
-- Case 3. Analysis Q5 (user engagement): correlated sub-queries vs GROUP BY
-- ---------------------------------------------------------------------
\echo '== 3-A correlated sub-queries per user (~32 s)'
\echo '   (skipped by default; uncomment to measure)'
-- SELECT u.user_id,
--        (SELECT count(*) FROM "PARTICIPATION" pa
--         WHERE pa.user_id = u.user_id AND pa.status = 'Joined') AS joins,
--        (SELECT count(*) FROM "STUDY_EVENT" se
--         WHERE se.owner_id = u.user_id) AS held      -- no index on owner_id
-- FROM "USER" u;

\echo '== 3-B aggregate once, then join (~0.1 s)'
EXPLAIN (ANALYZE, COSTS OFF, SUMMARY ON)
WITH joins AS (SELECT user_id, count(*) AS joins FROM "PARTICIPATION"
               WHERE status = 'Joined' GROUP BY user_id),
     held  AS (SELECT owner_id AS user_id, count(*) AS held FROM "STUDY_EVENT"
               GROUP BY owner_id)
SELECT u.user_id, coalesce(j.joins, 0), coalesce(h.held, 0)
FROM "USER" u
LEFT JOIN joins j ON j.user_id = u.user_id
LEFT JOIN held  h ON h.user_id = u.user_id;
