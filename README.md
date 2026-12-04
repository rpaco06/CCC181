# VarsityQ

VarsityQ is a queue management system for borrowing sports gear at Mindanao State University – Iligan Institute of Technology (MSU-IIT). Students join a queue for a sports gear category (such as Basketball or Badminton), leave a collateral item, and track their live position in line from their phone, while gym staff call the next borrower, issue gear, manage gear categories, and inspect daily reports.

## Documentation

- [Requirements (`docs/requirements.md`)](docs/requirements.md)
- [REST API Reference (`docs/api.md`)](docs/api.md)
- [Week 6 Plan (`docs/week6/plan.md`)](docs/week6/plan.md)
- [Week 6 Queries & Verification (`docs/week6/queries.md`)](docs/week6/queries.md)
- [Week 6 Concurrency (`docs/week6/concurrency.md`)](docs/week6/concurrency.md)
- [Week 6 Performance Benchmarks (`docs/week6/performance.md`)](docs/week6/performance.md)
- [Week 6 Demo Plan (`docs/week6/demo-plan.md`)](docs/week6/demo-plan.md)
- [Week 6 Report (`docs/week6/report.md`)](docs/week6/report.md)

## Project Structure

```text
CCC181/
├── app.py                  # Flask web routes, validation, CLI seed command
├── api_v1.py               # Versioned REST API blueprint (/api/v1)
├── queries.py              # Parameterized PostgreSQL queries (Q1–Q6) & call_next_ticket
├── models.py               # SQLAlchemy models, constraints, and partial indexes
├── compose.yaml            # PostgreSQL 17 Docker Compose service (port 5433)
├── migrations/             # Alembic database migrations (flask db)
├── templates/              # Jinja2 HTML templates (join, ticket, staff, services, report)
├── static/                 # CSS, JS, and SVG assets
├── tests/                  # Automated integration & concurrency tests
└── docs/                   # Requirements, API reference, and weekly reports
```

## Quick Start

```powershell
# 1. Start PostgreSQL 17 in Docker
docker compose up -d

# 2. Create & activate the Python virtual environment
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 3. Apply migrations and seed starting gear & collateral types
flask --app app db upgrade
flask --app app seed

# 4. Run the web app and /api/v1 REST API
flask --app app run --debug --port 5001
```

Open `http://127.0.0.1:5001` for the web app or `http://127.0.0.1:5001/api/v1/gear` for the JSON API.

## Running Automated Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

You can also import [varsityq.postman_collection.json](docs/week6/varsityq.postman_collection.json) into Postman and run the Collection Runner against `http://127.0.0.1:5001`.

## Web Routes

| URL | Method | What it does |
| --- | --- | --- |
| `/` | `GET` | Home page with "Borrow gear" and "Staff" navigation |
| `/join` | `GET`, `POST` | Borrow-gear form with server-side validation and duplicate-ticket protection |
| `/queue/<id>` | `GET` | My Place: ticket number, live status, and window-function position in line |
| `/queue/<id>/status.json` | `GET` | Live polling JSON for My Place (`position`, `in_line`, `ahead`) |
| `/queue/<id>/leave` | `POST` | Waiting student leaves the queue (soft delete) |
| `/staff` | `GET` | Staff queue dashboard loaded in 1 SQL join query + `waiting_long` indicator |
| `/staff/call-next` | `POST` | Atomically calls the next waiting borrower (`FOR UPDATE SKIP LOCKED`) |
| `/staff/tickets/<id>/<action>` | `POST` | Marks a called ticket as `serve` (issued) or `no-show` |
| `/staff/tickets/<id>/delete` | `POST` | Hard-deletes a mistaken ticket |
| `/staff/services` | `GET`, `POST` | Manage sports gear categories (CRUD) |
| `/staff/report` | `GET` | Mang Bert's daily gear summary, 7-day CTE report, collateral, and peak hours |

See [docs/api.md](docs/api.md) for all `/api/v1` REST API endpoints.

> **Note:** The staff dashboard (`/staff`) is open without authentication for now; staff login comes in a later week.
