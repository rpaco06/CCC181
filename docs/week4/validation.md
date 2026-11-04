# Week 4 — Three-Layer Validation Proof

VarsityQ validates input at all three layers so bad data cannot enter the database even if a client bypasses the browser form.

---

## 1. Browser Layer (HTML5 Attributes)

In `templates/join.html`, form inputs enforce client-side constraints before submission:

| Field | HTML5 Attributes |
| --- | --- |
| `name` | `required maxlength="100"` |
| `student_id` | `required maxlength="9" pattern="\d{4}-\d{4}"` |
| `service_id` | `required` |
| `collateral` | `required` |

---

## 2. Server Layer (Flask + `curl.exe` Bypass)

Submitting malformed payloads directly to `POST /join` with `curl.exe` (skipping the browser) returns `HTTP/1.1 400 BAD REQUEST` and re-renders the form with inline field errors:

1. **Empty name, invalid student ID, nonexistent service (`name=&student_id=abc&service_id=999`)**
   - Status: `HTTP/1.1 400 BAD REQUEST`
   - Inline errors returned:
     - `Enter your full name (up to 100 characters).`
     - `Enter your student ID as 4 digits, a hyphen, then 4 digits (for example 2024-1423).`
     - `Choose the gear you want to borrow.`
     - `Choose the collateral you will leave.`

2. **Name over 100 characters (`name="A" * 120`)**
   - Status: `HTTP/1.1 400 BAD REQUEST`
   - Inline error returned: `Enter your full name (up to 100 characters).`

3. **Missing collateral (`name=Test User&student_id=2024-8888&service_id=1`)**
   - Status: `HTTP/1.1 400 BAD REQUEST`
   - Inline error returned: `Choose the collateral you will leave.`

---

## 3. Database Layer (PostgreSQL Constraints via `psql`)

Direct `psql` queries bypassing Flask are rejected by PostgreSQL constraints:

- **CHECK (`ck_users_student_id_format`)** — rejected invalid student ID format (`'abc'`).
- **CHECK (`ck_tickets_status`)** — rejected invalid ticket status value.
- **UNIQUE (`users_student_id_key`)**
  ```text
  ERROR:  duplicate key value violates unique constraint "users_student_id_key"
  DETAIL:  Key (student_id)=(2024-1423) already exists.
  ```
- **PARTIAL UNIQUE (`uq_tickets_one_active_per_user`)**
  ```text
  ERROR:  duplicate key value violates unique constraint "uq_tickets_one_active_per_user"
  DETAIL:  Key (user_id)=(1) already exists.
  ```
- **NOT NULL (`users.name`)**
  ```text
  ERROR:  null value in column "name" of relation "users" violates not-null constraint
  DETAIL:  Failing row contains (6, 2024-7777, null).
  ```
- **FOREIGN KEY / ON DELETE RESTRICT (`tickets_service_id_fkey`)**
  ```text
  ERROR:  update or delete on table "services" violates foreign key constraint "tickets_service_id_fkey" on table "tickets"
  DETAIL:  Key (id)=(3) is still referenced from table "tickets".
  ```

---

## 4. Parameterized Queries Check

Command run:
```powershell
git grep -nE "f[\"'].*(SELECT|INSERT|UPDATE|DELETE)" -- "*.py"
```
Result: **no matches** — all database queries use parameterized placeholders (`%s`).