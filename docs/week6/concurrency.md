# Week 6 — Concurrency & Transaction Safety (`NFR-02`)

## 1. The Call-Next Race Condition

At the MSU-IIT gym counter, if two staff devices press **Call next** (via `/staff/call-next` or `POST /api/v1/gear/{id}/call-next`) at the same millisecond without a row lock, both transactions can read the same oldest `waiting` ticket (for example `#17228`) before either updates it—causing two staff members to call the same student and skip the next borrower in line.

---

## 2. Solution: Shared `FOR UPDATE SKIP LOCKED` Transaction

Both the web route (`app.py`) and the REST API (`api_v1.py`) call the same helper `queries.call_next_ticket(session, service_id=...)`:

```python
def call_next_ticket(session, service_id: int | None = None) -> Ticket | None:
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
```

### Strategy Comparison

| Strategy | Concurrent Behavior | Verdict |
| :--- | :--- | :--- |
| No lock | Both counters read and call the same ticket | Unsafe |
| `FOR UPDATE` | Counter B blocks and waits until Counter A commits | Safe, but blocks Counter B |
| `FOR UPDATE NOWAIT` | Counter B immediately fails with a lock error | Safe, requires retry logic |
| **`FOR UPDATE SKIP LOCKED`** | Counter B skips the locked row and immediately claims the next waiting ticket | **Best fit for a multi-counter queue** |

---

## 3. Two-Terminal `psql` Verification

### Test A — `FOR UPDATE` (Blocking Behavior)

**Terminal 1 (Counter A):**
```sql
varsityq=# BEGIN;
BEGIN
varsityq=*# SELECT id FROM tickets
            WHERE service_id = 1 AND status = 'waiting'
            ORDER BY created_at, id LIMIT 1 FOR UPDATE;
  id
-------
 17228
(1 row)
```

**Terminal 2 (Counter B — while Terminal 1 is still open):**
```sql
varsityq=# BEGIN;
BEGIN
varsityq=*# SELECT id FROM tickets
            WHERE service_id = 1 AND status = 'waiting'
            ORDER BY created_at, id LIMIT 1 FOR UPDATE;
-- (blocks and waits until Terminal 1 runs COMMIT;)
```

Once Terminal 1 updates `#17228` to `'called'` and runs `COMMIT;`, Terminal 2 unblocks and proceeds.

### Test B — `FOR UPDATE SKIP LOCKED` (Non-Blocking Claim)

**Terminal 1 (Counter A):**
```sql
varsityq=# BEGIN;
BEGIN
varsityq=*# SELECT id FROM tickets
            WHERE service_id = 1 AND status = 'waiting'
            ORDER BY created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED;
  id
-------
 17228
(1 row)
```

**Terminal 2 (Counter B — concurrently while Terminal 1 holds the lock):**
```sql
varsityq=# BEGIN;
BEGIN
varsityq=*# SELECT id FROM tickets
            WHERE service_id = 1 AND status = 'waiting'
            ORDER BY created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED;
  id
-------
 17229
(1 row)
```

**Both terminals finish cleanly:**
```sql
varsityq=*# UPDATE tickets SET status = 'called', called_at = NOW() WHERE id = 17228; COMMIT;
UPDATE 1
COMMIT
```
```sql
varsityq=*# UPDATE tickets SET status = 'called', called_at = NOW() WHERE id = 17229; COMMIT;
UPDATE 1
COMMIT
```

Terminal 2 skipped locked ticket `#17228` without waiting and immediately claimed `#17229`. This is also verified automatically in `tests/test_week6.py` (`test_concurrent_call_next_no_double_calls`) using 4 concurrent worker threads.

---

## 4. Setting-Specific Race Condition in VarsityQ (Make It Yours)

### The Race: Concurrent Double-Join by the Same Student (`FR-10`, `NFR-02`)
At the top of a PE class hour, a student on campus mobile data may tap **Join the queue** twice (or submit from two browser tabs at once, e.g., once for Basketball and once for Volleyball) to grab whichever gear opens first. Without database-level protection, two concurrent `POST /join` or `POST /api/v1/tickets` requests both run `SELECT ... WHERE user_id = :uid AND status IN ('waiting', 'called')`, both see `0` rows, and both `INSERT` an active ticket for the same `student_id`.

### How VarsityQ Prevents It: Partial `UNIQUE` Constraint
A row lock cannot lock a ticket row that does not exist yet. Instead, PostgreSQL enforces this atomically using a **partial unique index** defined in `models.py` and committed in our Alembic migration:

```python
Index(
    "uq_tickets_one_active_per_user",
    "user_id",
    unique=True,
    postgresql_where=text("status IN ('waiting', 'called')"),
)
```

- **Why a `UNIQUE` constraint (not just a Python check):** Even if two requests pass the application-level check simultaneously, PostgreSQL's unique index guarantees only the first `INSERT` commits; the second raises `IntegrityError`, which Flask catches, rolls back cleanly, and returns `409 Conflict` (`"Student ... already has an active ticket."`).
- **Why partial (`WHERE status IN ('waiting', 'called')`):** Once a student's gear is `served`, `no-show`, or `left`, the constraint no longer applies so the same student can borrow gear again on future PE days.
