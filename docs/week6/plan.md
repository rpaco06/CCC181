# Week 6 Plan: VarsityQ (SQL, Concurrency, Performance & REST API)

- **Issue:** #5
- **Branch:** `feature/week6-api`
- **Personas:** Marco (MSU-IIT PE student borrowing gear) and Mang Bert (campus gym caretaker)
- **Requirements targeted this week:** `FR-17` (Daily gear summary report), `FR-18` (JSON REST API for gear categories and queue operations), `NFR-02` (Concurrency & data integrity), `NFR-03` (Query performance under load)

---

## 1. Planned SQL Queries

All queries run against the PostgreSQL schema (`users`, `services`, `collateral_types`, `tickets`) using parameterized SQL (`text()` with named parameters).

| # | Question | Who Asks | Requirement | Kind of Query |
| --- | --- | --- | --- | --- |
| Q1 | Who is waiting or called, with their name, Student ID, gear rack, collateral, and whether they have waited longer than average? | Staff (Mang Bert) | `FR-03`, `FR-14` | 4-table `INNER JOIN` + scalar subquery (`waiting_long`) + optional `:service_id` filter + `ORDER BY created_at, id` |
| Q2 | What number am I in line, and out of how many for my gear category? | Student waiting (Marco) | `FR-02`, `NFR-03` | CTE + window functions (`ROW_NUMBER() OVER`, `COUNT(*) OVER` partitioned by `service_id`) |
| Q3 | What is the live queue load and estimated wait per active gear category? | Staff (Mang Bert) | `FR-03`, `FR-17` | `LEFT JOIN`, `COUNT(*) FILTER (WHERE ...)`, `COALESCE` |
| Q4 | Which gear categories had tickets today (including ones with 0), and what was the average wait? | Staff (Mang Bert) | `FR-17` | `LEFT JOIN` (date filter in `ON`) + `GROUP BY` + `COUNT(*) FILTER` + `AVG` |
| Q5 | Which collateral items are left most often and what are the peak borrowing hours? *(Persona report)* | Staff (Mang Bert) | `FR-17` | CTE + `LEFT JOIN` + `DATE_TRUNC('hour', ...)` + `GROUP BY` |
| Q6 | How many joined, were issued, no-showed, or left each day over the last 7 days? | Staff (Mang Bert) | `FR-17` | CTE (`generate_series` + Manila timezone) + `COUNT(*) FILTER` + `100.0 * ...` percentage |

---

## 2. Concurrency & Transaction Plan (`NFR-02`, `FR-04`, `FR-10`)

- **Target Operation:** Calling the next waiting borrower (`call-next` action, shared by web and API via `queries.call_next_ticket`).
- **Race Condition Risk:** If two gym counter devices click "Call Next" at the exact same millisecond, a naive `SELECT` followed by an `UPDATE` allows both requests to claim the same oldest `waiting` ticket.
- **Database-Level Solution:**
  - Execute selection and update inside a single PostgreSQL transaction using row-level locking:
    ```sql
    SELECT id
    FROM tickets
    WHERE status = 'waiting'
    ORDER BY created_at ASC, id ASC
    LIMIT 1
    FOR UPDATE SKIP LOCKED;
    ```
  - Immediately update the locked row to `status = 'called'`, `called_at = NOW()` and commit.
  - Retain the partial unique index `uq_tickets_one_active_per_user` so concurrent duplicate joins by the same `student_id` fail cleanly with `409 Conflict`.
- **Verification:** Two-terminal `psql` test comparing `FOR UPDATE` (blocking) vs. `FOR UPDATE SKIP LOCKED` (skipping), plus a multi-threaded Python test firing simultaneous `call-next` requests asserting zero double-calls.

---

## 3. Performance & Indexing Plan (`NFR-03`)

- **Target Workload:** The auto-refreshing "My Place" screen (`Q2`) and staff queue view (`Q1`) filter `tickets` by `status IN ('waiting', 'called')` and order by `(created_at, id)`.
- **Benchmark Method:**
  1. Seed `tickets` with 15,000+ realistic historical rows (`served`, `no-show`, `left`) plus active `waiting`/`called` rows.
  2. Run `EXPLAIN (ANALYZE, BUFFERS)` on `Q1`, `Q2`, and daily `created_at` aggregation before indexing.
  3. Add partial composite indexes via Alembic migration (`42118e5b961d_add_queue_performance_indexes.py`):
     - `ix_tickets_waiting_order` on `(created_at, id) WHERE status = 'waiting'`
     - `ix_tickets_active_service_order` on `(service_id, created_at, id) WHERE status IN ('waiting', 'called')`
     - `ix_tickets_created_at` on `(created_at)`
  4. Re-run `EXPLAIN (ANALYZE, BUFFERS)` and record the reduction in execution time (ms) and shared buffer hits in `docs/week6/performance.md`.

---

## 4. REST API Design (`/api/v1`)

VarsityQ exposes a versioned JSON API centered on its custom **`gear`** resource (mapped to the `services` table) alongside paginated queue ticket operations and Mang Bert's daily report.

### Endpoints

| Method and Path | Purpose | Success | Errors | Requirement |
| --- | --- | --- | --- | --- |
| `GET /api/v1/gear` | List sports gear categories (`?active=true\|false`) | `200 OK` | `400` | `FR-01`, `FR-18` |
| `GET /api/v1/gear/{id}` | Get one gear category + live waiting count | `200 OK` | `404` | `FR-03`, `FR-18` |
| `POST /api/v1/gear` | Create a new gear category (`name`, `rack`, `avg_minutes`, `active`) | `201 Created` | `400`, `409`, `422` | `FR-11`, `FR-18` |
| `PATCH /api/v1/gear/{id}` | Update gear category fields | `200 OK` | `400`, `404`, `409`, `422` | `FR-12`, `FR-18` |
| `DELETE /api/v1/gear/{id}` | Delete an unused gear category | `204 No Content` | `404`, `409` | `FR-13`, `FR-18` |
| `POST /api/v1/gear/{id}/call-next` | Atomically call the oldest waiting ticket for a gear category | `200 OK` | `404`, `409` | `FR-04`, `NFR-02`, `FR-18` |
| `GET /api/v1/tickets` | List tickets, filtered (`status`, `service_id`) and paginated (`limit`, `offset`) | `200 OK` | `400` | `FR-03`, `FR-14`, `FR-18` |
| `GET /api/v1/tickets/{id}` | Read one ticket with live `position` and `in_line` | `200 OK` | `404` | `FR-02`, `FR-18` |
| `POST /api/v1/tickets` | Join the queue (`student_id`, `name`, `service_id`, `collateral_type_id`, `pe_class`) | `201 Created` | `400`, `409`, `422` | `FR-01`, `FR-05`, `FR-06`, `FR-10`, `FR-18` |
| `PATCH /api/v1/tickets/{id}` | Transition ticket status (`called`, `served`, `no-show`, `left`, `waiting`) | `200 OK` | `400`, `404`, `409`, `422` | `FR-04`, `FR-07`, `FR-08`, `FR-09`, `FR-18` |
| `DELETE /api/v1/tickets/{id}` | Hard-delete a mistaken ticket | `204 No Content` | `404` | `FR-18` |
| `GET /api/v1/reports/daily` | Mang Bert's daily gear summary, 7-day summary, collateral, and peak hours | `200 OK` | `400` | `FR-17`, `FR-18` |

### Standard Error Envelope

All `4xx` and `5xx` responses under `/api/v1` return consistent JSON:

```json
{
  "error": {
    "status": 409,
    "code": "CONFLICT",
    "message": "Student 2024-0001 already has an active ticket."
  }
}
```
