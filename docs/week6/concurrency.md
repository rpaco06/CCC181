# Week 6 - Concurrency & Transaction Safety (`call-next`)

## 1. The Race Condition
Multiple counters triggering `POST /api/v1/tickets/call-next` simultaneously without locking can read the same `waiting` ticket (`#17228`) and double-call it.

## 2. Solution: `FOR UPDATE SKIP LOCKED`
- **`FOR UPDATE`**: Acquires an exclusive row lock on the selected `waiting` ticket until `COMMIT` or `ROLLBACK`.
- **`SKIP LOCKED`**: Skips rows already locked by another transaction so concurrent counters immediately claim the next ticket without blocking.

### Implementation (`api_v1.py`)
```python
stmt = (
    db.select(Ticket)
    .filter_by(status="waiting")
    .order_by(Ticket.created_at.asc(), Ticket.id.asc())
    .with_for_update(skip_locked=True)
    .limit(1)
)
nxt = db.session.scalar(stmt)
nxt.status = "called"
nxt.called_at = func.now()
db.session.commit()
```

### Strategy Comparison
| Strategy | Concurrent Behavior | Verdict |
| :--- | :--- | :--- |
| No lock | Both counters call same ticket | Unsafe |
| `FOR UPDATE` | Counter B blocks until commit | Safe, slower |
| `FOR UPDATE NOWAIT` | Counter B throws lock error | Safe, needs retry |
| **`FOR UPDATE SKIP LOCKED`** | Skips locked row, claims next | **Best fit** |

## 3. Two-Terminal `psql` Verification Evidence
- **Terminal 1 (Counter A)**: Ran `BEGIN;` + `SELECT ... FOR UPDATE SKIP LOCKED LIMIT 1;` -> locked ticket **`#17228`** (held open).
- **Terminal 2 (Counter B)**: Ran the same query concurrently -> immediately skipped `#17228` and locked **`#17229`** without blocking.
- **Result**: Both terminals ran `UPDATE tickets SET status = 'called', called_at = NOW() ...; COMMIT;` (`UPDATE 1` / `COMMIT`), confirming zero double-calls.
