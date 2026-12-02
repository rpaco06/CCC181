# Week 4 report: VarsityQ

## 1. Title details

- **App:** VarsityQ (Sports Equipment Borrowing Queue)
- **Setting:** University sports equipment / gym borrowing counter (Marco as borrower, Mang Bert as gym caretaker)
- **Name:** Joexua Ross Rieck L. Paco
- **Student ID:** 2024-1423
- **Section:** CS3
- **Date:** November 4, 2026
- **Pull request:** [PR #4](https://github.com/rpaco06/CCC181/pull/4)
- **Database:** PostgreSQL in Docker (`compose.yaml`, no local PostgreSQL fallback was used)

## 2. Requirements

I documented functional and non-functional requirements with IDs, priorities, and data-storage flags in [docs/requirements.md](../requirements.md) (with data-backed requirements mapped in [docs/week4/schema.md](schema.md)).

- **MVP:** Joining the queue with name, student ID, gear category, PE class flag, and collateral; checking ticket status and waiting count ahead; viewing the queue with rack locations and gear filtering; calling next, marking issued (`served`), marking `no-show`, or leaving (`left`); preventing duplicate active tickets per student; and managing gear categories.
- **Check with a real person:** Checked with an **MSU-IIT PE student and intramural player**, who pointed out that students sometimes line up twice in two tabs to grab whichever gear opens first and also need a way to cancel if their PE professor dismisses them early. In response, I added **FR-10 ★** (block duplicate active tickets per Student ID) and **FR-09** (allow waiting students to leave the queue) in [docs/requirements.md](../requirements.md).

## 3. ERD

![ERD](erd.png)

- One user has many tickets. Each ticket belongs to one user.
- One service has many tickets. Each ticket belongs to one service.
- One collateral type has many tickets. Each ticket belongs to one collateral type.

Full schema details: [docs/week4/schema.md](schema.md).

## 4. Schema

Output of `\d` for each table (`users`, `services`, `tickets`, `collateral_types`):

```text
                                   Table "public.users"
   Column   |          Type          | Collation | Nullable |           Default            
------------+------------------------+-----------+----------+------------------------------
 id         | integer                |           | not null | generated always as identity
 student_id | character varying(9)   |           | not null | 
 name       | character varying(100) |           | not null | 
Indexes:
    "users_pkey" PRIMARY KEY, btree (id)
    "users_student_id_key" UNIQUE CONSTRAINT, btree (student_id)
Check constraints:
    "ck_users_name_not_blank" CHECK (length(TRIM(BOTH FROM name)) > 0)
    "ck_users_student_id_format" CHECK (student_id::text ~ '^[0-9]{4}-[0-9]{4}$'::text)
Referenced by:
    TABLE "tickets" CONSTRAINT "tickets_user_id_fkey" FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE RESTRICT

                                  Table "public.services"
   Column    |         Type          | Collation | Nullable |           Default            
-------------+-----------------------+-----------+----------+------------------------------
 id          | integer               |           | not null | generated always as identity
 name        | character varying(60) |           | not null | 
 rack        | character varying(30) |           | not null | 
 avg_minutes | integer               |           | not null | 
 active      | boolean               |           | not null | true
Indexes:
    "services_pkey" PRIMARY KEY, btree (id)
    "services_name_key" UNIQUE CONSTRAINT, btree (name)
Check constraints:
    "ck_services_avg_minutes" CHECK (avg_minutes > 0)
Referenced by:
    TABLE "tickets" CONSTRAINT "tickets_service_id_fkey" FOREIGN KEY (service_id) REFERENCES services(id) ON DELETE RESTRICT

                                       Table "public.tickets"
       Column       |           Type           | Collation | Nullable |           Default            
--------------------+--------------------------+-----------+----------+------------------------------
 id                 | integer                  |           | not null | generated always as identity
 user_id            | integer                  |           | not null | 
 service_id         | integer                  |           | not null | 
 collateral_type_id | integer                  |           | not null | 
 pe_class           | boolean                  |           | not null | false
 status             | character varying(20)    |           | not null | 'waiting'::character varying
 created_at         | timestamp with time zone |           | not null | now()
 called_at          | timestamp with time zone |           |          | 
Indexes:
    "tickets_pkey" PRIMARY KEY, btree (id)
    "uq_tickets_one_active_per_user" UNIQUE, btree (user_id) WHERE status::text = ANY (ARRAY['waiting'::character varying, 'called'::character varying]::text[])
Check constraints:
    "ck_tickets_called_after_created" CHECK (called_at IS NULL OR called_at >= created_at)
    "ck_tickets_status" CHECK (status::text = ANY (ARRAY['waiting'::character varying, 'called'::character varying, 'served'::character varying, 'no-show'::character varying, 'left'::character varying]::text[]))
Foreign-key constraints:
    "tickets_collateral_type_id_fkey" FOREIGN KEY (collateral_type_id) REFERENCES collateral_types(id) ON DELETE RESTRICT
    "tickets_service_id_fkey" FOREIGN KEY (service_id) REFERENCES services(id) ON DELETE RESTRICT
    "tickets_user_id_fkey" FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE RESTRICT

                           Table "public.collateral_types"
 Column |         Type          | Collation | Nullable |           Default            
--------+-----------------------+-----------+----------+------------------------------
 id     | integer               |           | not null | generated always as identity
 name   | character varying(40) |           | not null | 
Indexes:
    "collateral_types_pkey" PRIMARY KEY, btree (id)
    "collateral_types_name_key" UNIQUE CONSTRAINT, btree (name)
Referenced by:
    TABLE "tickets" CONSTRAINT "tickets_collateral_type_id_fkey" FOREIGN KEY (collateral_type_id) REFERENCES collateral_types(id) ON DELETE RESTRICT
```

## 5. Design decisions

1. **Storing `pe_class` and `collateral_type_id` on `tickets` rather than `users`.** A student's PE class flag and collateral item belong to a specific borrowing visit and can change between visits, while `users` keeps the student's `student_id` and `name`.
2. **Normalizing `collateral_types` and using `ON DELETE RESTRICT` on foreign keys.** Separating collateral options into `collateral_types` and using `ON DELETE RESTRICT` across `tickets` prevents accidental loss of borrowing history or deletion of gear categories that still have tickets attached.
3. **Using a partial unique index (`uq_tickets_one_active_per_user`) on `tickets`.** Enforcing uniqueness on `user_id` only when `status` is `'waiting'` or `'called'` prevents duplicate active tickets for the same student while still allowing historical records after a ticket finishes or is left.

## 6. Self-review

From [schema-review.md](schema-review.md), I deferred adding `services.active` to the second migration so `services` starts with its base columns (`id`, `name`, `rack`, `avg_minutes`) and then gets `active` via migration. I also widened `services.name` to `varchar(60)` to match Flask validation limits, and documented application-level rules that SQL alone cannot enforce—such as rejecting tickets for inactive (`active = false`) services and ordering ties using both `created_at` and `id`.

## 7. Migrations

- `migrations/versions/ce3fea309b6a_initial_tables.py`: creates `users`, `services`, `collateral_types`, and `tickets` along with primary keys, foreign keys, check constraints, and the partial unique index for active tickets.
- `migrations/versions/5599c340e3ba_add_services_active.py`: adds the `active` boolean column (`NOT NULL`, defaulting to `true`) to `services` for toggling gear categories without losing history.

## 8. CRUD

| Operation | Route | Requirement | Screenshot |
| --- | --- | --- | --- |
| Create | `POST /join` | FR-01, FR-05, FR-06 | ![Create](screenshots/crud-create.png) |
| Read | `GET /` and `GET /staff` | FR-02, FR-03, FR-14 | ![Read](screenshots/crud-read.png) |
| Update | `POST` queue/staff action routes | FR-04, FR-07, FR-08, FR-12 | ![Update](screenshots/crud-update.png) |
| Soft delete | `POST` leave / deactivate action | FR-09, FR-12 | ![Soft delete](screenshots/crud-soft-delete.png) |
| Hard delete | `POST` delete unused service/record | FR-13 | ![Hard delete](screenshots/crud-hard-delete.png) |

All data-changing operations use `POST` requests against PostgreSQL.

## 9. Validation

Summary of [validation.md](validation.md). Validation is split across three layers—HTML form attributes, Flask server-side checks (with `db.session.rollback()` on `IntegrityError`), and PostgreSQL constraints (`NOT NULL`, `UNIQUE`, `CHECK`, foreign keys, and partial unique indexes)—with no SQL built via f-strings.

The most useful PostgreSQL error was the partial unique index violation on `uq_tickets_one_active_per_user`, which caught duplicate active tickets for the same student at the database level and showed why unique `student_id` lookups in `users` behave the way they do when reusing an existing student ID.

## 10. Persistence

Full steps and screenshots are in [persistence.md](persistence.md).

![Dashboard before restart](screenshots/before-restart-dashboard.png)
![SQL before restart](screenshots/before-restart-sql.png)
![Dashboard after restart](screenshots/after-restart-dashboard.png)
![SQL after restart](screenshots/after-restart-sql.png)

After stopping Flask and running `docker compose down` followed by `docker compose up -d` and restarting Flask, every ticket, status, service ID, and timestamp remained identical. The rebuild from scratch (`docker compose down -v`, `docker compose up -d`, `flask --app app db upgrade`, `flask --app app seed`) also succeeded cleanly and let me join with seeded gear categories. **NFR-01 passed.**

## 11. Reflection

- **Hardest this week:** Keeping the database state, migrations, and `psql` commands aligned while testing persistence and rebuilds—especially seeing how `student_id` uniqueness in `users` ties existing names to repeat IDs during testing, and navigating `psql` pagers and multi-line prompts cleanly.
- **Requirement hardest to write testably:** Preventing duplicate active tickets across concurrent or repeated submissions (`FR-10` / active-ticket uniqueness), because clicking through the UI once does not prove the database blocks simultaneous or duplicate active tickets unless tested directly against the constraint and rollback path.
- **A report my staff persona would want:** How many borrowers left (`status = 'left'`) or were no-shows (`status = 'no-show'`) before being served, grouped by gear category (`services.name`) and day (`DATE(created_at)`). I will write that query in Week 5.

## 12. Declaration

I used AI assistance in this activity to help troubleshoot `psql` and Docker workflow steps, organize documentation, and draft sections of this report. I ran the commands and tests myself on my machine and can explain my tables, constraints, migrations, and routes.