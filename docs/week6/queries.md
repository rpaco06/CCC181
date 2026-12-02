# Week 6 Queries & Reports Verification (`docs/week6/queries.md`)

## 1. Part 2: Staff Dashboard Join & N+1 Verification

### `SELECT` Statement Count Before vs. After (`GET /staff`)
- **Before (Week 4 ORM query without joins):** **4 `SELECT` statements** for 1 active ticket (`1` for `tickets`, `1` for `services` dropdown, `1` lazy-load for `users`, `1` lazy-load for `collateral_types`), scaling at $2 + 2N$ queries ($62$ queries for $30$ active borrowers).
- **After (Week 6 `Q1_ACTIVE_QUEUE` 4-table `INNER JOIN`):** **2 `SELECT` statements** total (`1` joined query across `tickets`, `users`, `services`, and `collateral_types`, plus `1` query for the `services` filter dropdown), remaining constant at $O(1)$ regardless of queue length.

### Row-Count Integrity Check
- `SELECT COUNT(*) FROM tickets WHERE status IN ('waiting', 'called');` returned **`1`** (matching the active row count rendered in `/staff` with no dropped or duplicated rows).

---

## 2. Parameterized SQL Queries (`queries.py`)

### Q1: Active Staff Queue + Scalar Subquery (`waiting_long`) — `FR-03`, `FR-14`
```sql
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
    ORDER BY t.created_at ASC, t.id ASC;
```

### Q2: Student Live Position ("My Place") — Window Functions (`FR-02`, `NFR-03`)
```sql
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
    WHERE t.id = :ticket_id;
```

### Q4: Today by Gear Category — `LEFT JOIN` & Conditional Aggregation (`FR-17`)
```sql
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
    ORDER BY s.name ASC;
```

### Q5: Mang Bert's Persona Report — Collateral & Peak Hours (`FR-17`)
```sql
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
    ORDER BY ticket_count DESC, c.name ASC;
```

```sql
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
    ORDER BY ticket_count DESC, hour_of_day ASC;
```

### Q6: 7-Day Daily Summary — CTE + `FILTER` (`FR-17`)
```sql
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
    ORDER BY d.report_day DESC;
```

---

## 3. Part 4: Hand-Checked Report Verification

Verified against PostgreSQL on **2026-12-07 (Asia/Manila)** and compared with `/staff/report`:

| Query / Report Section | Expected (Counted by Hand) | Actual (`/staff/report` & SQL) | Match? |
| --- | --- | --- | --- |
| **Today by Gear (`2026-12-07`)** | Badminton `1` (0 issued), Basketball `0`, Table tennis `0`, Volleyball `0` | Badminton `1` (0 issued), Basketball `0`, Table tennis `0`, Volleyball `0` | Yes |
| **7-Day Summary (`2026-12-07`)** | Joined `1`, Issued `0`, No-show `0`, Left `0`, Issued % `0.0%` | Joined `1`, Issued `0`, No-show `0`, Left `0`, Issued % `0.0%` | Yes |
| **7-Day Summary (`2026-12-03`)** | Joined `2`, Issued `1`, No-show `0`, Left `1`, Issued % `50.0%` | Joined `2`, Issued `1`, No-show `0`, Left `1`, Issued % `50.0%` | Yes |
| **Mang Bert's Collateral (`2026-12-07`)** | Student ID Card `1`, Cash deposit `0`, Other ID `0` | Student ID Card `1`, Cash deposit `0`, Other ID `0` | Yes |
| **Mang Bert's Peak Hours (`2026-12-07`)** | `16:00` (`4 PM PH time`): `1` ticket | `16:00`: `1` ticket | Yes |
