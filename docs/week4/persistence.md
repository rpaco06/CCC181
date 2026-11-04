# Week 4 — Persistence Proof

This document verifies that VarsityQ data survives a full container and server restart (**NFR-01**) and that the database can be rebuilt cleanly from scratch using migrations and seed data.

---

## 1. The Restart Test (11a)

### Steps Performed
1. Created 5 fresh tickets across multiple services via `POST /join`, then called one ticket, served one ticket, and had one student leave the queue.
2. Captured the staff dashboard (`/staff`) and ran:
   ```sql
   SELECT id, status, service_id, created_at FROM tickets ORDER BY id;
   ```
3. Stopped Flask with `Ctrl+C`, ran `docker compose down`, and confirmed with `docker compose ps` that no containers were running.
4. Started PostgreSQL again with `docker compose up -d`, waited until `docker compose ps` reported `(healthy)`, and restarted Flask.
5. Reloaded `/staff` and re-ran the exact same SQL query.

### Before Restart

![Staff dashboard before restart](screenshots/before-restart-dashboard.png)

![SQL query before restart](screenshots/before-restart-sql.png)

### After Restart

![Staff dashboard after restart](screenshots/after-restart-dashboard.png)

![SQL query after restart](screenshots/after-restart-sql.png)

### Result
**Passed (NFR-01).** Every ticket ID, status, `service_id`, and `created_at` timestamp matched identically before and after restarting both Flask and the PostgreSQL Docker container.

---

## 2. Rebuild from Scratch (11b)

To verify that all tables, constraints, and seed data are fully reproducible on any machine, the container and volume were wiped and rebuilt from migrations:

```powershell
docker compose down -v
docker compose up -d
flask --app app db upgrade
flask --app app seed
```

### Result
**Passed.** `db upgrade` applied all migrations cleanly with no errors, `seed` populated the initial services and lookup data, and starting Flask showed all services on `/join` and allowed a new student to join the queue immediately.

*(Going forward, `docker compose down` without `-v` is used so the named volume preserves data across restarts.)*