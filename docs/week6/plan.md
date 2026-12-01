@'
# Week 6 Plan: VarsityQ (SQL, Concurrency, Performance & REST API)

- **Issue:** #5
- **Branch:** `feature/week6-api`
- **Personas:** Marco (MSU-IIT PE student borrowing gear) and Mang Bert (campus gym caretaker)
- **Requirements targeted this week:** `FR-17` (Daily gear summary report), `FR-18` (JSON REST API for gear categories and queue operations), `NFR-02` (Concurrency & data integrity), `NFR-03` (Query performance under load)

---

## 1. Planned SQL Queries

All queries run against the PostgreSQL schema (`users`, `services`, `collateral_types`, `tickets`) using parameterized SQL.

| # | Query Name | Requirement | SQL Features | Purpose |
| --- | --- | --- | --- | --- |
| Q1 | Active Staff Queue View | `FR-03`, `FR-14` | 4-table `INNER JOIN`, optional `service_id` filter, `ORDER BY` | Lists all `waiting` and `called` tickets with student name/ID, gear name, rack location, collateral item, and PE-class flag in arrival order. |
| Q2 | Student Live Position ("My Place") | `FR-02`, `NFR-03` | CTE + `ROW_NUMBER() OVER (ORDER BY created_at, id)` | Calculates the exact number of waiting borrowers ahead of a student's active ticket without loading the full table into Python. |
| Q3 | Gear Category Live Load | `FR-03`, `FR-17` | `LEFT JOIN`, `COUNT(*) FILTER (WHERE ...)`, `COALESCE` | Shows every active sports gear category (`services`), its rack, current waiting/called counts, and estimated wait minutes (`waiting * avg_minutes`), including categories with 0 active tickets. |
| Q4 | Mang Bert's Daily Staff Report | `FR-17` | `GROUP BY`, `COUNT(*) FILTER`, `AVG(EXTRACT(EPOCH FROM ...))` | Summarizes daily `served` (issued), `no-show`, `left` (early departures), PE-class count, and average wait time in minutes per gear category for a chosen date. |
| Q5 | Collateral & Peak-Hour Breakdown | `FR-17` | CTE + `JOIN` + `DATE_TRUNC('hour', created_at)` + `GROUP BY` | Identifies which collateral items (`collateral_types`) are most commonly left at the counter and which weekday hours have the highest queue volume. |

---

## 2. Concurrency & Transaction Plan (`NFR-02`, `FR-04`, `FR-10`)

- **Target Operation:** Calling the next waiting borrower (`call-next` action).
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
  - Retain the existing partial unique index `uq_tickets_one_active_per_user` so concurrent duplicate joins by the same `student_id` fail cleanly with a `409 Conflict`.
- **Verification:** Run a multi-threaded Python test firing simultaneous `call-next` requests against separate database connections and assert that each worker claims a distinct ticket ID with zero double-calls.

---

## 3. Performance & Indexing Plan (`NFR-03`)

- **Target Workload:** The auto-refreshing "My Place" screen (`Q2`) and staff queue view (`Q1`) filter `tickets` by `status IN ('waiting', 'called')` and order by `(created_at, id)`. Currently, `tickets` has no index on `status` or `created_at`.
- **Benchmark Method:**
  1. Seed `tickets` with 10,000+ realistic historical rows (`served`, `no-show`, `left`) plus active `waiting`/`called` rows.
  2. Run `EXPLAIN (ANALYZE, BUFFERS)` on `Q1` and `Q2` before indexing (expecting a `Seq Scan` + `Sort` across all historical rows).
  3. Add a partial composite index:
     ```sql
     CREATE INDEX ix_tickets_active_queue
     ON tickets (created_at, id)
     WHERE status IN ('waiting', 'called');
     ```
     and a supporting index for daily reporting (`ix_tickets_created_service` on `(created_at, service_id)`).
  4. Re-run `EXPLAIN (ANALYZE, BUFFERS)` and record the reduction in execution time (ms) and shared buffer hits.

---

## 4. REST API Design (`/api/v1`)

VarsityQ exposes a versioned JSON API centered on its custom **`gear`** resource (mapped to the `services` table) alongside queue ticket operations and Mang Bert's daily report.

### Endpoints

| Method | Endpoint | Purpose | Success Code | Error Codes |
| --- | --- | --- | --- | --- |
| `GET` | `/api/v1/gear` | List sports gear categories (optional `?active=true`) | `200 OK` | `400` |
| `GET` | `/api/v1/gear/<id>` | Get a single gear category + live waiting count | `200 OK` | `404` |
| `POST` | `/api/v1/gear` | Create a new gear category (`name`, `rack`, `avg_minutes`, `active`) | `201 Created` | `400`, `409` |
| `PATCH` | `/api/v1/gear/<id>` | Update gear fields (`name`, `rack`, `avg_minutes`, `active`) | `200 OK` | `400`, `404`, `409` |
| `DELETE` | `/api/v1/gear/<id>` | Delete an unused gear category (`FR-13`) | `204 No Content` | `404`, `409` |
| `GET` | `/api/v1/tickets` | List active queue tickets (optional `?service_id=<id>&status=waiting`) | `200 OK` | `400` |
| `POST` | `/api/v1/tickets` | Join the queue (`student_id`, `name`, `service_id`, `collateral_type_id`, `pe_class`) | `201 Created` | `400`, `404`, `409` |
| `POST` | `/api/v1/tickets/call-next` | Atomically call the next waiting ticket (`FOR UPDATE SKIP LOCKED`) | `200 OK` | `404` |
| `GET` | `/api/v1/reports/daily` | Mang Bert's daily gear summary (optional `?date=YYYY-MM-DD`) | `200 OK` | `400` |

### Standard Error Envelope

All `4xx` responses return consistent JSON:

```json
{
  "error": {
    "code": "CONFLICT",
    "message": "Student 2024-0001 already has an active ticket."
  }
}