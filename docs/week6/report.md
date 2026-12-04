# Week 6 Report: VarsityQ

## 1. Title Details

- **App Name:** VarsityQ
- **Setting:** MSU-IIT gym counter, during weekday PE classes and intramural hours
- **Full Name:** Joexua Ross Rieck L. Paco
- **Student ID:** 2024-1423
- **Section:** CS3
- **Date:** December 10, 2026
- **GitHub Handle:** `rpaco06`
- **Issue:** `#5` — *Week 6: queries, reports and REST API*
- **Branch:** `feature/week6-api`
- **Pull Request:** [PR #6](https://github.com/rpaco06/CCC181/pull/6)

---

## 2. Plan

Before implementing the queries and API, I planned the database questions, concurrency locks, indexing benchmarks, and `/api/v1` endpoints around our two personas (**Marco**, PE student borrowing gear, and **Mang Bert**, gym caretaker):

- **Full Week 6 Plan:** [docs/week6/plan.md](plan.md)
- **REST API Reference:** [docs/api.md](../api.md)

The plan targets `FR-17` (daily gear summary & Mang Bert's persona report), `FR-18` (versioned `/api/v1` REST API including our custom `gear` resource), `NFR-02` (transaction safety via `FOR UPDATE SKIP LOCKED` and partial `UNIQUE` constraint), and `NFR-03` (partial composite indexes verified with `EXPLAIN (ANALYZE, BUFFERS)`).

---

## 3. Queries

All SQL queries live in [`queries.py`](../../queries.py) using SQLAlchemy `text()` with named parameters (zero f-strings). Full query documentation is in [docs/week6/queries.md](queries.md).

### 3.1 Staff Dashboard 4-Table Join + Scalar Subquery (`Q1`, `FR-03`, `FR-14`)

Loads the entire active queue (`waiting` and `called`) with student, gear, rack, collateral, and a `waiting_long` scalar subquery flag in **1 SQL query** (reducing `/staff` from `2 + 2N` queries to a constant `2` queries):

```sql
SELECT
    t.id AS ticket_id, t.status, t.pe_class, t.created_at, t.called_at,
    u.student_id, u.name AS student_name,
    s.id AS service_id, s.name AS gear_name, s.rack,
    c.name AS collateral_name,
    (
        t.status = 'waiting'
        AND EXTRACT(EPOCH FROM (NOW() - t.created_at)) / 60.0 > (
            SELECT AVG(EXTRACT(EPOCH FROM (called_at - created_at)) / 60.0)
            FROM tickets WHERE called_at IS NOT NULL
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

![Staff dashboard with 1-query join and Waiting long badge](screenshots/staff-dashboard.png)

### 3.2 Window Function: Student Live Position ("My Place") (`Q2`, `FR-02`, `NFR-03`)

Computes exact per-gear `position` and `in_line` using `ROW_NUMBER()` and `COUNT()` window functions with `(created_at, id)` tiebreaking:

```sql
WITH waiting_line AS (
    SELECT
        id,
        ROW_NUMBER() OVER (PARTITION BY service_id ORDER BY created_at ASC, id ASC) AS position,
        COUNT(*) OVER (PARTITION BY service_id) AS in_line
    FROM tickets
    WHERE status = 'waiting'
)
SELECT t.id AS ticket_id, t.status, w.position, w.in_line, COALESCE(w.position - 1, 0) AS ahead
FROM tickets t
LEFT JOIN waiting_line w ON w.id = t.id
WHERE t.id = :ticket_id;
```

![My Place live position](screenshots/my-place.png)

### 3.3 Staff Reports: Today by Gear (`Q4`), 7-Day CTE Summary (`Q6`), & Mang Bert's Persona Report (`Q5`, `FR-17`)

- **Today by Gear (`Q4`):** `LEFT JOIN` with the Manila date condition in `ON` (preserving gear categories with `0` tickets today) and `COUNT(t.id) FILTER (WHERE ...)`.
- **7-Day Daily Summary (`Q6`):** `WITH days AS (generate_series(...))` CTE + `COUNT(...) FILTER` + `100.0 * served / NULLIF(total, 0)` to avoid integer division.
- **Mang Bert's Persona Report (`Q5`):** CTEs aggregating collateral items left at the counter (`LEFT JOIN` against `collateral_types`) and peak borrowing hours (`DATE_TRUNC('hour', created_at AT TIME ZONE 'Asia/Manila')`).

![Staff reports page](screenshots/reports.png)

---

## 4. Correctness

Hand-verified against PostgreSQL on **2026-12-07 (`Asia/Manila`)** and compared with `/staff/report` (full details in [docs/week6/queries.md](queries.md)):

| Query / Report Section | Expected (Counted by Hand) | Actual (`/staff/report` & SQL) | Match? |
| --- | --- | --- | --- |
| **Today by Gear (`2026-12-07`)** | Badminton `1` (0 issued), Basketball `0`, Table tennis `0`, Volleyball `0` | Badminton `1` (0 issued), Basketball `0`, Table tennis `0`, Volleyball `0` | Yes |
| **7-Day Summary (`2026-12-07`)** | Joined `1`, Issued `0`, No-show `0`, Left `0`, Issued % `0.0%` | Joined `1`, Issued `0`, No-show `0`, Left `0`, Issued % `0.0%` | Yes |
| **7-Day Summary (`2026-12-03`)** | Joined `2`, Issued `1`, No-show `0`, Left `1`, Issued % `50.0%` | Joined `2`, Issued `1`, No-show `0`, Left `1`, Issued % `50.0%` | Yes |
| **Mang Bert's Collateral (`2026-12-07`)** | Student ID Card `1`, Cash deposit `0`, Other ID `0` | Student ID Card `1`, Cash deposit `0`, Other ID `0` | Yes |
| **Mang Bert's Peak Hours (`2026-12-07`)** | `16:00` (`4 PM PH time`): `1` ticket | `16:00`: `1` ticket | Yes |

---

## 5. Concurrency

Both `/staff/call-next` and `POST /api/v1/gear/{id}/call-next` share `queries.call_next_ticket()`, which locks the oldest waiting row with `FOR UPDATE SKIP LOCKED`. Full terminal logs and strategy comparisons are in [docs/week6/concurrency.md](concurrency.md).

- **Two-Terminal `psql` Test:**
  - With **`FOR UPDATE`**, Terminal 2 blocked waiting for Terminal 1 to commit on ticket `#17228`.
  - With **`FOR UPDATE SKIP LOCKED`**, Terminal 2 immediately skipped locked ticket `#17228` and claimed `#17229` without blocking (`UPDATE 1` / `COMMIT` in both terminals).
- **VarsityQ's Setting-Specific Race (`FR-10`, `NFR-02`):** Two simultaneous queue joins by the same `student_id` cannot be prevented by a row lock on a non-existent row; PostgreSQL's partial unique index `uq_tickets_one_active_per_user (user_id) WHERE status IN ('waiting', 'called')` rejects the duplicate atomically with `409 Conflict`.

---

## 6. Performance

Benchmarked against **15,028 seeded rows** in PostgreSQL 17 using migration [`42118e5b961d_add_queue_performance_indexes.py`](../../migrations/versions/42118e5b961d_add_queue_performance_indexes.py) (`ix_tickets_waiting_order`, `ix_tickets_active_service_order`, `ix_tickets_created_at`). Full `EXPLAIN (ANALYZE, BUFFERS)` plans are recorded in [docs/week6/performance.md](performance.md).

| Workload | Index Used | Before Plan & Time | After Plan & Time | Improvement |
| --- | --- | --- | --- | --- |
| **Q2: Student Live Position** | `ix_tickets_waiting_order` | `Seq Scan` (15,004 filtered), `0.912 ms`, `123` scan buffer hits | `Index Scan` (24 rows), `0.150 ms`, `2` scan buffer hits | **-83.6% time**, **-98.4% scan hits** |
| **Q1: Active Staff Queue** (`service_id = 1`) | `ix_tickets_active_service_order` | `Bitmap Index Scan` on `uq_tickets_one_active_per_user` (20 filtered, cost `72.85`) | `Bitmap Index Scan` on `ix_tickets_active_service_order` (0 filtered, cost `24.30`) | **-66.6% scan cost**, 0 filtered rows |
| **Daily Range Aggregation** | `ix_tickets_created_at` | `Seq Scan` (14,526 filtered), `2.612 ms`, `123` buffer hits | `Index Scan` (502 rows), `0.168 ms`, `24` buffer hits | **-93.6% time (15.5x faster)** |

---

## 7. API

The `/api/v1` blueprint in [`api_v1.py`](../../api_v1.py) exposes 12 documented endpoints with one consistent JSON error format (`400`, `404`, `405`, `409`, `422`, `500`), dedicated serializers (`serialize_gear`, `serialize_ticket`), `Location` headers on `201 Created`, and paginated ticket lists (`limit`, `offset`, `total`). Full examples live in [docs/api.md](../api.md).

| Method and Path | Purpose | Success | Errors | Requirement |
| --- | --- | --- | --- | --- |
| `GET /api/v1/gear` | List sports gear categories | `200` | `400` | `FR-01`, `FR-18` |
| `GET /api/v1/gear/{id}` | Get one gear category + waiting count | `200` | `404` | `FR-03`, `FR-18` |
| `POST /api/v1/gear` | Create a gear category | `201` | `400`, `409`, `422` | `FR-11`, `FR-18` |
| `PATCH /api/v1/gear/{id}` | Update a gear category | `200` | `400`, `404`, `409`, `422` | `FR-12`, `FR-18` |
| `DELETE /api/v1/gear/{id}` | Delete an unused gear category | `204` | `404`, `409` | `FR-13`, `FR-18` |
| `POST /api/v1/gear/{id}/call-next` | Call oldest waiting ticket (`SKIP LOCKED`) | `200` | `404`, `409` | `FR-04`, `NFR-02`, `FR-18` |
| `GET /api/v1/tickets` | List tickets (filtered & paginated) | `200` | `400` | `FR-03`, `FR-14`, `FR-18` |
| `GET /api/v1/tickets/{id}` | Read one ticket with `position` & `in_line` | `200` | `404` | `FR-02`, `FR-18` |
| `POST /api/v1/tickets` | Join the borrowing queue | `201` | `400`, `409`, `422` | `FR-01`, `FR-05`, `FR-06`, `FR-10`, `FR-18` |
| `PATCH /api/v1/tickets/{id}` | Transition ticket status (state machine) | `200` | `400`, `404`, `409`, `422` | `FR-04`, `FR-07`, `FR-08`, `FR-09`, `FR-18` |
| `DELETE /api/v1/tickets/{id}` | Hard-delete a mistaken ticket | `204` | `404` | `FR-18` |
| `GET /api/v1/reports/daily` | Mang Bert's daily & 7-day report | `200` | `400` | `FR-17`, `FR-18` |

![API success response example](screenshots/api-success.png)
![API error response example](screenshots/api-error.png)

---

## 8. Tests

- **Postman Collection:** [docs/week6/varsityq.postman_collection.json](varsityq.postman_collection.json) — 29 ordered requests covering at least one success and one failure case for every endpoint, with post-response `pm.test(...)` assertions verifying status codes, `Location` headers, and response bodies, plus automatic cleanup of test data.
- **Automated Integration & Concurrency Suite:** [`tests/test_week6.py`](../../tests/test_week6.py) — all 4 test groups (`test_error_handlers_json_vs_html`, `test_gear_crud_and_validation`, `test_ticket_crud_patch_pagination_and_daily_report`, `test_concurrent_call_next_no_double_calls`) pass against live PostgreSQL 17 (`Ran 4 tests in 0.408s — OK`).

![Postman Collection Runner results](screenshots/postman-runner.jpg)

---

## 9. Reflection

- **What was hardest:** Designing `EXPLAIN (ANALYZE, BUFFERS)` benchmarks that actually reflected production bottlenecks—the `Q1` benchmark revealed that even after `ix_tickets_active_service_order` cut active-row scan cost by 66.6%, over 90% of total query time still came from the `InitPlan 1` historical `AVG` subquery scanning 9,000+ rows. Keeping `400` vs. `422` vs. `409` error semantics strictly consistent across every endpoint and ensuring `/api/v1` never leaks Flask HTML error pages also required careful blueprint error handler wiring.
- **One thing to improve before the Flutter app uses the API:** Add a lightweight `GET /api/v1/collateral-types` endpoint (and optional `wait_minutes_estimate` field on `GET /api/v1/tickets/{id}`) so the Flutter mobile client can dynamically populate the collateral dropdown without hardcoding IDs `1–3` and display an estimated wait time directly from the server.

---

## 10. Declaration

- **AI Assistance:** Used an AI coding assistant to audit Week 6 deliverables against the rubric, refactor the shared `call_next_ticket` helper, expand `api_v1.py` error handlers/pagination/ticket CRUD, generate the Postman v2.1 collection structure, and draft documentation. All code, SQL queries, migrations, and test runs were reviewed and verified locally against PostgreSQL 17.
