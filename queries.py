"""Parameterized PostgreSQL queries for VarsityQ (Week 6: Q1-Q6)."""
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select, text

from models import Ticket

PH_TIME = timezone(timedelta(hours=8))


def today_ph() -> date:
    """Return today's date in Philippine Time (UTC+8)."""
    return datetime.now(PH_TIME).date()


# Q1: Active Staff Queue View + Scalar Subquery for waiting_long (Part 2 & Part 4, FR-03, FR-14)
Q1_ACTIVE_QUEUE = text("""
    SELECT
        t.id AS ticket_id,
        t.status,
        t.pe_class,
        t.created_at,
        t.called_at,
        u.student_id,
        u.name AS student_name,
        s.id AS service_id,
        s.name AS gear_name,
        s.rack,
        c.name AS collateral_name,
        (
            t.status = 'waiting'
            AND EXTRACT(EPOCH FROM (NOW() - t.created_at)) / 60.0 > (
                SELECT AVG(EXTRACT(EPOCH FROM (called_at - created_at)) / 60.0)
                FROM tickets
                WHERE called_at IS NOT NULL
            )
        ) AS waiting_long
    FROM tickets t
    INNER JOIN users u ON u.id = t.user_id
    INNER JOIN services s ON s.id = t.service_id
    INNER JOIN collateral_types c ON c.id = t.collateral_type_id
    WHERE t.status IN ('waiting', 'called')
      AND (CAST(:service_id AS INTEGER) IS NULL OR t.service_id = CAST(:service_id AS INTEGER))
    ORDER BY t.created_at ASC, t.id ASC
""")


def get_active_queue(session, service_id: int | None = None) -> list[dict]:
    rows = session.execute(Q1_ACTIVE_QUEUE, {"service_id": service_id}).mappings().all()
    return [dict(r) for r in rows]


# Q2: Student Live Position ("My Place") using Window Functions (Part 3, FR-02, NFR-03)
Q2_STUDENT_POSITION = text("""
    WITH waiting_line AS (
        SELECT
            id,
            ROW_NUMBER() OVER (
                PARTITION BY service_id
                ORDER BY created_at ASC, id ASC
            ) AS position,
            COUNT(*) OVER (PARTITION BY service_id) AS in_line
        FROM tickets
        WHERE status = 'waiting'
    )
    SELECT
        t.id AS ticket_id,
        t.status,
        w.position,
        w.in_line,
        COALESCE(w.position - 1, 0) AS ahead
    FROM tickets t
    LEFT JOIN waiting_line w ON w.id = t.id
    WHERE t.id = :ticket_id
""")


def get_student_position(session, ticket_id: int) -> dict | None:
    row = session.execute(Q2_STUDENT_POSITION, {"ticket_id": ticket_id}).mappings().first()
    return dict(row) if row else None


# Q3: Gear Category Live Load (FR-03, FR-17)
Q3_GEAR_LIVE_LOAD = text("""
    SELECT
        s.id AS service_id,
        s.name AS gear_name,
        s.rack,
        s.avg_minutes,
        COUNT(t.id) FILTER (WHERE t.status = 'waiting') AS waiting_count,
        COUNT(t.id) FILTER (WHERE t.status = 'called') AS called_count,
        COALESCE(COUNT(t.id) FILTER (WHERE t.status = 'waiting') * s.avg_minutes, 0) AS est_wait_minutes
    FROM services s
    LEFT JOIN tickets t
        ON t.service_id = s.id
       AND t.status IN ('waiting', 'called')
    WHERE s.active = TRUE
    GROUP BY s.id, s.name, s.rack, s.avg_minutes
    ORDER BY s.name ASC
""")


def get_gear_live_load(session) -> list[dict]:
    rows = session.execute(Q3_GEAR_LIVE_LOAD).mappings().all()
    return [dict(r) for r in rows]


# Q4: Today by Gear Category — LEFT JOIN + Conditional Aggregation (Part 4, FR-17)
Q4_DAILY_STAFF_REPORT = text("""
    SELECT
        s.id AS service_id,
        s.name AS gear_name,
        s.rack,
        COUNT(t.id) AS total_tickets,
        COUNT(t.id) FILTER (WHERE t.status = 'served') AS issued_count,
        COUNT(t.id) FILTER (WHERE t.status = 'no-show') AS no_show_count,
        COUNT(t.id) FILTER (WHERE t.status = 'left') AS left_count,
        COUNT(t.id) FILTER (WHERE t.pe_class IS TRUE) AS pe_class_count,
        ROUND(
            COALESCE(
                AVG(EXTRACT(EPOCH FROM (t.called_at - t.created_at)) / 60.0)
                    FILTER (WHERE t.called_at IS NOT NULL),
                0
            )::numeric,
            2
        ) AS avg_wait_minutes
    FROM services s
    LEFT JOIN tickets t
        ON t.service_id = s.id
       AND (t.created_at AT TIME ZONE 'Asia/Manila')::date = CAST(:report_date AS DATE)
    GROUP BY s.id, s.name, s.rack
    ORDER BY s.name ASC
""")


def get_daily_staff_report(session, report_date: date | None = None) -> list[dict]:
    target_date = report_date or today_ph()
    rows = session.execute(Q4_DAILY_STAFF_REPORT, {"report_date": target_date}).mappings().all()
    result = []
    for r in rows:
        item = dict(r)
        item["avg_wait_minutes"] = float(item["avg_wait_minutes"])
        result.append(item)
    return result


# Q5: Mang Bert's Persona Report — Collateral & Peak-Hour Breakdown (Part 4, FR-17)
Q5_COLLATERAL_BREAKDOWN = text("""
    WITH filtered_tickets AS (
        SELECT id, collateral_type_id
        FROM tickets
        WHERE CAST(:report_date AS DATE) IS NULL
           OR (created_at AT TIME ZONE 'Asia/Manila')::date = CAST(:report_date AS DATE)
    )
    SELECT
        c.id AS collateral_type_id,
        c.name AS collateral_name,
        COUNT(ft.id) AS ticket_count
    FROM collateral_types c
    LEFT JOIN filtered_tickets ft ON ft.collateral_type_id = c.id
    GROUP BY c.id, c.name
    ORDER BY ticket_count DESC, c.name ASC
""")

Q5_PEAK_HOURS = text("""
    WITH local_tickets AS (
        SELECT
            id,
            DATE_TRUNC('hour', created_at AT TIME ZONE 'Asia/Manila') AS local_hour
        FROM tickets
        WHERE CAST(:report_date AS DATE) IS NULL
           OR (created_at AT TIME ZONE 'Asia/Manila')::date = CAST(:report_date AS DATE)
    )
    SELECT
        EXTRACT(HOUR FROM local_hour)::int AS hour_of_day,
        COUNT(id) AS ticket_count
    FROM local_tickets
    GROUP BY hour_of_day
    ORDER BY ticket_count DESC, hour_of_day ASC
""")


def get_collateral_and_peak_hours(session, report_date: date | None = None) -> dict:
    collateral = [
        dict(r)
        for r in session.execute(Q5_COLLATERAL_BREAKDOWN, {"report_date": report_date}).mappings().all()
    ]
    peak_hours = [
        dict(r)
        for r in session.execute(Q5_PEAK_HOURS, {"report_date": report_date}).mappings().all()
    ]
    return {"collateral": collateral, "peak_hours": peak_hours}


# Q6: 7-Day Daily Summary using CTE + FILTER (Part 4, FR-17)
Q6_SEVEN_DAY_SUMMARY = text("""
    WITH days AS (
        SELECT generate_series(
            CAST(:end_date AS DATE) - INTERVAL '6 days',
            CAST(:end_date AS DATE),
            INTERVAL '1 day'
        )::date AS report_day
    ),
    local_tickets AS (
        SELECT
            id,
            status,
            created_at,
            called_at,
            (created_at AT TIME ZONE 'Asia/Manila')::date AS local_day
        FROM tickets
        WHERE (created_at AT TIME ZONE 'Asia/Manila')::date
              BETWEEN CAST(:end_date AS DATE) - INTERVAL '6 days'
                  AND CAST(:end_date AS DATE)
    )
    SELECT
        d.report_day,
        COUNT(lt.id) AS total_tickets,
        COUNT(lt.id) FILTER (WHERE lt.status = 'served') AS issued_count,
        COUNT(lt.id) FILTER (WHERE lt.status = 'no-show') AS no_show_count,
        COUNT(lt.id) FILTER (WHERE lt.status = 'left') AS left_count,
        ROUND(
            COALESCE(
                100.0 * COUNT(lt.id) FILTER (WHERE lt.status = 'served')
                / NULLIF(COUNT(lt.id), 0),
                0
            )::numeric,
            1
        ) AS served_pct
    FROM days d
    LEFT JOIN local_tickets lt ON lt.local_day = d.report_day
    GROUP BY d.report_day
    ORDER BY d.report_day DESC
""")


def get_seven_day_summary(session, end_date: date | None = None) -> list[dict]:
    target_date = end_date or today_ph()
    rows = session.execute(Q6_SEVEN_DAY_SUMMARY, {"end_date": target_date}).mappings().all()
    result = []
    for r in rows:
        item = dict(r)
        item["report_day"] = item["report_day"].isoformat()
        item["served_pct"] = float(item["served_pct"])
        result.append(item)
    return result


# Part 5: Atomic Call Next with Row-Level Locking (FOR UPDATE SKIP LOCKED, FR-04, NFR-02)
def call_next_ticket(session, service_id: int | None = None) -> Ticket | None:
    """Atomically claim the oldest waiting ticket using FOR UPDATE SKIP LOCKED.

    Two concurrent staff counters calling this at the same millisecond will
    never receive the same ticket: the second transaction skips the locked row
    and claims the next waiting ticket instead.
    """
    stmt = (
        select(Ticket)
        .filter_by(status="waiting")
        .order_by(Ticket.created_at.asc(), Ticket.id.asc())
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if service_id is not None:
        stmt = stmt.where(Ticket.service_id == service_id)

    nxt = session.scalar(stmt)
    if nxt is None:
        return None

    nxt.status = "called"
    nxt.called_at = func.now()
    session.commit()
    return nxt
