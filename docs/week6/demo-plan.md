# Week 6 Initial Presentation Demo Plan — VarsityQ (7 Minutes)

- **Presenter:** Rieck (`rpaco06`)
- **Date:** December 2026 (Web App & REST API Initial Presentation)
- **App:** VarsityQ — MSU-IIT Gym Sports Gear Borrowing Queue

---

## 7-Minute Presentation Schedule

| Time | Part | What I Will Show |
| --- | --- | --- |
| **1 min** | **Problem** | MSU-IIT gym counter crowding between PE classes; personas **Marco** (PE student borrowing gear) and **Mang Bert** (gym caretaker); MVP scope (`FR-01`–`FR-18`, `NFR-01`–`NFR-05`) |
| **2 min** | **User flow** | Open `/join` on phone-width DevTools viewport, submit a Basketball request with PE class + Student ID Card collateral, show **My Place** (`/queue/<id>`) displaying *"Number X of Y in line"* via window function, then switch to `/staff` to filter by gear, click **Call next**, and mark **Issued** |
| **1 min** | **Data** | Show Week 4 ERD (`docs/week4/erd.png`), inspect a live ticket row in `psql` (`docker compose exec db psql -U varsityq`), and open `/staff/report` showing today by gear (including 0-ticket categories), 7-day CTE summary, and Mang Bert's collateral & peak-hour breakdown |
| **2 min** | **API** | Open `docs/api.md`, run the 29-request `VarsityQ API v1` Postman Collection Runner (`100%` passing), then manually send one request that must fail (e.g., `POST /api/v1/tickets` with invalid `student_id` -> `422` field errors, or `PATCH` from `waiting` to `served` -> `409 Conflict`) |
| **1 min** | **Code** | Walk through `Q2_STUDENT_POSITION` (window function CTE in `queries.py`) or `call_next_ticket` (`FOR UPDATE SKIP LOCKED`) and explain why the CTE and row lock are required |

---

## Failure Plan

1. **Before my turn:** Run `docker compose up -d`, verify `docker compose ps` shows `varsityq-db` as `healthy`, start `flask --app app run --debug`, and verify `GET http://127.0.0.1:5000/api/v1/gear` returns `200 OK` in Postman.
2. **Offline / Docker fallback:** Keep local screenshots in `docs/week6/screenshots/` (dashboard, My Place, Reports page, `EXPLAIN ANALYZE` results, and Postman Collection Runner) open in VS Code so the presentation continues without losing time if Docker or campus Wi-Fi stalls.
3. **Clean test state:** The Postman collection creates and cleans up its own temporary `Postman Test Frisbee` gear category and ticket, so it can be re-run cleanly on the spot.

---

## Prepared Answers to Anticipated Questions

- **Data — Why these tables and keys? What happens on delete?**
  - `users`, `services` (gear categories), `collateral_types`, and `tickets` normalize repeating student names, gear racks, and collateral labels so each fact is stored once. All foreign keys on `tickets` use `ON DELETE RESTRICT` so historical borrowing records cannot be orphaned; staff uncheck `Active` to hide retired gear, and `DELETE /api/v1/gear/{id}` returns `409 Conflict` if tickets exist.
- **Queries — Walk me through this join. Where is your index used?**
  - `Q1_ACTIVE_QUEUE` inner-joins `tickets` to `users`, `services`, and `collateral_types` in a single round trip (`2` SQL queries total per `/staff` load instead of `2 + 2N`), and adds a scalar subquery for `waiting_long`. The partial composite index `ix_tickets_active_service_order (service_id, created_at, id) WHERE status IN ('waiting', 'called')` lets PostgreSQL jump straight to active tickets for a gear category, while `ix_tickets_waiting_order` accelerates `Q2` window-function scans by 83.6%.
- **Concurrency — What if two users do this at the same moment?**
  - Two staff clicking **Call next** simultaneously both execute `SELECT ... FOR UPDATE SKIP LOCKED LIMIT 1` inside `queries.call_next_ticket`; the second transaction skips the locked row and claims the next waiting student. Two simultaneous joins by the same `student_id` hit the partial unique index `uq_tickets_one_active_per_user`, rolling back the duplicate and returning `409 Conflict`.
- **API design — Why this status code? Why `PATCH` and not `PUT`?**
  - `201 Created` (with `Location`) creates a resource, `204 No Content` deletes it, `400` means malformed JSON or bad query params, `422` means valid JSON with invalid field values, and `409` means a valid request conflicts with current state (like serving a `waiting` ticket). We use `PATCH /api/v1/tickets/{id}` because we are partially updating only the `status` field, whereas `PUT` replaces the entire resource representation.
- **Validation — What stops bad data if someone skips your form?**
  - Every web route and `/api/v1` endpoint validates inputs server-side (regex `^\d{4}-\d{4}$` for `student_id`, length/type checks, active gear check, and `NEXT_STATUSES` state machine), backed by PostgreSQL `CHECK` constraints (`ck_users_student_id_format`, `ck_tickets_status`, `ck_services_avg_minutes`) and `UNIQUE` indexes.
- **Process — Show the issue, branch, and pull request for this feature.**
  - Issue `#5` tracks the Week 6 requirements; all work lives on branch `feature/week6-api` with small atomic commits referencing `(#5)`, merged into `main` via Pull Request and tagged `week6`.
