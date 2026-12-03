-- =====================================================================
-- I'm in — analysis queries for the data analyst (run directly on the DB;
-- analysts do not use the application).
--
--   psql -h 127.0.0.1 -U dbta -d IM_IN_115 -f analysis/analytics.sql
--
-- The NoSQL analysis is in analysis/mongo_analytics.py.
-- =====================================================================
\timing on
\pset pager off

-- ---------------------------------------------------------------------
-- Q1. Classroom utilisation by building
--     Share of bookable slots (room x day x 14 periods) that were booked,
--     over the 115 academic year. Low-use buildings can be dropped from the
--     platform; high-use ones may need more rooms opened.
-- ---------------------------------------------------------------------
\echo '== Q1 classroom utilisation by building'
WITH span AS (
    SELECT DATE '2026-09-01' AS d_from, DATE '2027-06-30' AS d_to
),
booked AS (
    SELECT r.building_name, count(*) AS booked_slots
    FROM "STUDY_EVENT_PERIOD" p
    JOIN "CLASSROOM" r ON r.classroom_id = p.classroom_id
    CROSS JOIN span
    WHERE p.event_date BETWEEN span.d_from AND span.d_to
    GROUP BY r.building_name
),
capacity AS (
    SELECT building_name,
           count(*) AS rooms,
           count(*) * ((SELECT d_to - d_from + 1 FROM span) * 14) AS total_slots
    FROM "CLASSROOM"
    WHERE status = 'Active'
    GROUP BY building_name
)
SELECT c.building_name, c.rooms,
       coalesce(b.booked_slots, 0) AS booked_slots,
       round(100.0 * coalesce(b.booked_slots, 0) / c.total_slots, 2) AS utilisation_pct
FROM capacity c
LEFT JOIN booked b ON b.building_name = c.building_name
ORDER BY utilisation_pct DESC;

-- ---------------------------------------------------------------------
-- Q2. Top 20 courses by study-group activity
--     Number of events and distinct participants per course. Tells the
--     operator which courses students need the most help with (e.g. to
--     invite TAs to those study groups).
-- ---------------------------------------------------------------------
\echo '== Q2 top 20 courses by study events and participants'
SELECT c.course_name, c.instructor_name,
       count(DISTINCT se.event_id) AS events,
       count(DISTINCT pa.user_id)  AS distinct_participants,
       round(count(pa.user_id)::numeric / count(DISTINCT se.event_id), 2) AS avg_people_per_event
FROM "STUDY_EVENT" se
JOIN "COURSE" c ON c.course_id = se.course_id
LEFT JOIN "PARTICIPATION" pa ON pa.event_id = se.event_id AND pa.status = 'Joined'
GROUP BY c.course_id, c.course_name, c.instructor_name
ORDER BY events DESC, distinct_participants DESC
LIMIT 20;

-- ---------------------------------------------------------------------
-- Q3. Fill rate of finished events by department
--     fill rate = participants / user_max. Departments whose events stay
--     half-empty may be setting user_max too high or need promotion.
--     Courses without a department are general-education courses.
-- ---------------------------------------------------------------------
\echo '== Q3 fill rate of finished events by department'
WITH ev AS (
    SELECT se.event_id, se.user_max,
           coalesce(c.department_name, '(General education)') AS department,
           (SELECT count(*) FROM "PARTICIPATION" pa
            WHERE pa.event_id = se.event_id AND pa.status = 'Joined') AS joined
    FROM "STUDY_EVENT" se
    JOIN "COURSE" c ON c.course_id = se.course_id
    WHERE se.status = 'Finished'
)
SELECT department,
       count(*) AS finished_events,
       round(avg(joined::numeric / user_max) * 100, 1) AS avg_fill_pct,
       round(100.0 * count(*) FILTER (WHERE joined = 0) / count(*), 1) AS empty_event_pct,
       round(100.0 * count(*) FILTER (WHERE joined >= user_max) / count(*), 1) AS full_event_pct
FROM ev
GROUP BY department
HAVING count(*) >= 200          -- skip departments with too few events
ORDER BY avg_fill_pct
LIMIT 15;                        -- the 15 departments with the emptiest events

-- ---------------------------------------------------------------------
-- Q4. When do students study? weekday x period booking heat map
--     Peak slots tell the operator when to open more classrooms.
-- ---------------------------------------------------------------------
\echo '== Q4 bookings by period (rows) and weekday (columns)'
SELECT event_period AS period,
       count(*) FILTER (WHERE extract(isodow FROM event_date) = 1) AS mon,
       count(*) FILTER (WHERE extract(isodow FROM event_date) = 2) AS tue,
       count(*) FILTER (WHERE extract(isodow FROM event_date) = 3) AS wed,
       count(*) FILTER (WHERE extract(isodow FROM event_date) = 4) AS thu,
       count(*) FILTER (WHERE extract(isodow FROM event_date) = 5) AS fri,
       count(*) FILTER (WHERE extract(isodow FROM event_date) = 6) AS sat,
       count(*) FILTER (WHERE extract(isodow FROM event_date) = 7) AS sun,
       count(*) AS total
FROM "STUDY_EVENT_PERIOD"
GROUP BY event_period
ORDER BY event_period;

-- ---------------------------------------------------------------------
-- Q5. User engagement by activity quartile
--     Split users into 4 groups by how many study events they joined and
--     show each group's share of all participations and events held.
--     Shows how much the platform depends on its most active users, and
--     how large the least active group to re-engage is.
--
--     Note: an earlier version used correlated sub-queries per user
--     ((SELECT count(*) ... WHERE pa.user_id = u.user_id) for each of the
--     4,000 users) and took ~32 s; aggregating each table once with
--     GROUP BY and joining the results takes ~0.1 s.
--     (see analysis/perf_list_events.sql)
-- ---------------------------------------------------------------------
\echo '== Q5 user engagement by activity quartile'
WITH joins AS (
    SELECT user_id, count(*) AS joins
    FROM "PARTICIPATION"
    WHERE status = 'Joined'
    GROUP BY user_id
),
held AS (
    SELECT owner_id AS user_id, count(*) AS held
    FROM "STUDY_EVENT"
    GROUP BY owner_id
),
per_user AS (
    SELECT u.user_id,
           coalesce(j.joins, 0) AS joins,
           coalesce(h.held, 0)  AS held,
           ntile(4) OVER (ORDER BY coalesce(j.joins, 0) DESC) AS quartile
    FROM "USER" u
    LEFT JOIN joins j ON j.user_id = u.user_id
    LEFT JOIN held  h ON h.user_id = u.user_id
)
SELECT quartile,
       count(*) AS users,
       min(joins) AS min_joins,
       max(joins) AS max_joins,
       round(avg(joins), 1) AS avg_joins,
       round(100.0 * sum(joins) / sum(sum(joins)) OVER (), 1) AS pct_of_all_joins,
       round(avg(held), 1) AS avg_events_held
FROM per_user
GROUP BY quartile
ORDER BY quartile;
