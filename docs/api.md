# VarsityQ REST API Reference (`/api/v1`)

Base URL (local development): `http://127.0.0.1:5001/api/v1`

All request and response bodies use `application/json` with `snake_case` keys and ISO 8601 UTC timestamps.

## Standard Error Format

Every `4xx` and `5xx` response under `/api/v1` returns JSON in one consistent envelope (web pages outside `/api/v1` continue to return HTML error pages):

```json
{
  "error": {
    "status": 422,
    "code": "VALIDATION_ERROR",
    "message": "Invalid ticket payload.",
    "details": {
      "student_id": "Format must be YYYY-NNNN (e.g. 2024-1423)."
    }
  }
}
```

- **`400 BAD_REQUEST`**: Unreadable/non-JSON body or invalid query parameter.
- **`404 NOT_FOUND`**: Resource or `/api/v1` path does not exist.
- **`405 METHOD_NOT_ALLOWED`**: HTTP method not allowed on this endpoint.
- **`409 CONFLICT`**: Valid request that conflicts with current state (duplicate gear name, duplicate active student ticket, disallowed status transition, empty queue on call-next, or deleting gear with tickets).
- **`422 VALIDATION_ERROR`**: Valid JSON body with invalid field values (field-level messages in `error.details`).
- **`500 INTERNAL_SERVER_ERROR`**: Unexpected server error (database rolled back; stack trace logged server-side only).

---

## Endpoint Summary

| Method and Path | Purpose | Success | Errors | Requirement |
| --- | --- | --- | --- | --- |
| `GET /api/v1/gear` | List sports gear categories (`?active=true\|false`) | `200` | `400` | `FR-01`, `FR-18` |
| `GET /api/v1/gear/{id}` | Get one gear category with live waiting count | `200` | `404` | `FR-03`, `FR-18` |
| `POST /api/v1/gear` | Create a new sports gear category | `201` | `400`, `409`, `422` | `FR-11`, `FR-18` |
| `PATCH /api/v1/gear/{id}` | Update gear category fields | `200` | `400`, `404`, `409`, `422` | `FR-12`, `FR-18` |
| `DELETE /api/v1/gear/{id}` | Delete an unused gear category | `204` | `404`, `409` | `FR-13`, `FR-18` |
| `POST /api/v1/gear/{id}/call-next` | Atomically call the oldest waiting ticket for a gear category | `200` | `404`, `409` | `FR-04`, `NFR-02`, `FR-18` |
| `GET /api/v1/tickets` | List tickets, filtered and paginated | `200` | `400` | `FR-03`, `FR-14`, `FR-18` |
| `GET /api/v1/tickets/{id}` | Read one ticket with live `position` and `in_line` | `200` | `404` | `FR-02`, `FR-18` |
| `POST /api/v1/tickets` | Join the borrowing queue | `201` | `400`, `409`, `422` | `FR-01`, `FR-05`, `FR-06`, `FR-10`, `FR-18` |
| `PATCH /api/v1/tickets/{id}` | Transition ticket status (`called`, `served`, `no-show`, `left`, `waiting`) | `200` | `400`, `404`, `409`, `422` | `FR-04`, `FR-07`, `FR-08`, `FR-09`, `FR-18` |
| `DELETE /api/v1/tickets/{id}` | Hard-delete a mistaken ticket | `204` | `404` | `FR-18` |
| `GET /api/v1/reports/daily` | Mang Bert's daily gear summary, 7-day summary, collateral, and peak hours | `200` | `400` | `FR-17`, `FR-18` |

---

## Gear Categories (`/api/v1/gear`)

### `GET /api/v1/gear`

List all sports gear categories ordered alphabetically by name.

**Query parameters**
- `active` *(optional)*: `true` / `false` (or `1` / `0`).

**`200 OK`**
```json
{
  "gear": [
    { "id": 3, "name": "Badminton", "rack": "Rack C", "avg_minutes": 3, "active": true },
    { "id": 1, "name": "Basketball", "rack": "Rack A", "avg_minutes": 2, "active": true },
    { "id": 4, "name": "Table tennis", "rack": "Rack D", "avg_minutes": 3, "active": true },
    { "id": 2, "name": "Volleyball", "rack": "Rack B", "avg_minutes": 2, "active": true }
  ]
}
```

**`400 Bad Request`** (`GET /api/v1/gear?active=maybe`)
```json
{
  "error": {
    "status": 400,
    "code": "BAD_REQUEST",
    "message": "Query parameter 'active' must be true or false."
  }
}
```

---

### `GET /api/v1/gear/{id}`

Fetch a single gear category along with its current `waiting_count`.

**Path parameters**
- `id` *(integer)*: Gear category ID.

**`200 OK`**
```json
{
  "gear": {
    "id": 1,
    "name": "Basketball",
    "rack": "Rack A",
    "avg_minutes": 2,
    "active": true,
    "waiting_count": 6
  }
}
```

**`404 Not Found`**
```json
{
  "error": {
    "status": 404,
    "code": "NOT_FOUND",
    "message": "Gear category #999999 not found."
  }
}
```

---

### `POST /api/v1/gear`

Create a new sports gear category.

**Request body**
```json
{
  "name": "Frisbee Disc",
  "rack": "Rack E",
  "avg_minutes": 2,
  "active": true
}
```

**`201 Created`** · `Location: /api/v1/gear/5`
```json
{
  "gear": {
    "id": 5,
    "name": "Frisbee Disc",
    "rack": "Rack E",
    "avg_minutes": 2,
    "active": true,
    "waiting_count": 0
  }
}
```

**`422 Unprocessable Entity`**
```json
{
  "error": {
    "status": 422,
    "code": "VALIDATION_ERROR",
    "message": "Invalid gear category payload.",
    "details": {
      "name": "Required string up to 60 characters.",
      "avg_minutes": "Must be a positive integer."
    }
  }
}
```

---

### `PATCH /api/v1/gear/{id}`

Partially update a gear category's `name`, `rack`, `avg_minutes`, or `active` flag.

**Request body**
```json
{
  "rack": "Rack E2",
  "active": false
}
```

**`200 OK`**
```json
{
  "gear": {
    "id": 5,
    "name": "Frisbee Disc",
    "rack": "Rack E2",
    "avg_minutes": 2,
    "active": false
  }
}
```

**`409 Conflict`** (duplicate gear name)
```json
{
  "error": {
    "status": 409,
    "code": "CONFLICT",
    "message": "Gear category 'Basketball' already exists."
  }
}
```

---

### `DELETE /api/v1/gear/{id}`

Delete a gear category that has no tickets attached.

**`204 No Content`** *(empty body)*

**`409 Conflict`** (gear has attached tickets)
```json
{
  "error": {
    "status": 409,
    "code": "CONFLICT",
    "message": "Cannot delete 'Basketball' because it has attached tickets."
  }
}
```

---

### `POST /api/v1/gear/{id}/call-next`

Atomically call the oldest waiting ticket for a gear category using `FOR UPDATE SKIP LOCKED` so concurrent counters never double-call the same borrower.

**Path parameters**
- `id` *(integer)*: Gear category ID.

**`200 OK`**
```json
{
  "ticket": {
    "id": 32230,
    "status": "called",
    "pe_class": false,
    "position": null,
    "in_line": null,
    "ahead": 0,
    "created_at": "2026-12-09T16:44:04.506762+00:00",
    "called_at": "2026-12-10T08:45:12.114201+00:00",
    "student": { "id": 1, "student_id": "2024-1423", "name": "rieck" },
    "gear": { "id": 1, "name": "Basketball", "rack": "Rack A" },
    "collateral": { "id": 1, "name": "Student ID Card" }
  }
}
```

**`409 Conflict`** (no waiting tickets for that gear category)
```json
{
  "error": {
    "status": 409,
    "code": "CONFLICT",
    "message": "No one is waiting for gear category 'Frisbee Disc'."
  }
}
```

---

## Queue Tickets (`/api/v1/tickets`)

### `GET /api/v1/tickets`

List tickets in stable arrival order (`ORDER BY created_at ASC, id ASC`), filtered by `status` and optional `service_id`, with pagination.

**Query parameters**
- `status` *(optional, default `waiting`)*: one of `waiting`, `called`, `served`, `no-show`, `left`.
- `service_id` *(optional integer)*: filter by gear category ID.
- `limit` *(optional integer, default `20`, max `100`)*: page size.
- `offset` *(optional integer, default `0`)*: starting row offset.

**`200 OK`** (`GET /api/v1/tickets?status=waiting&limit=1&offset=0`)
```json
{
  "items": [
    {
      "id": 32230,
      "status": "waiting",
      "pe_class": false,
      "position": 1,
      "in_line": 6,
      "ahead": 0,
      "created_at": "2026-12-09T16:44:04.506762+00:00",
      "called_at": null,
      "student": { "id": 1, "student_id": "2024-1423", "name": "rieck" },
      "gear": { "id": 1, "name": "Basketball", "rack": "Rack A" },
      "collateral": { "id": 1, "name": "Student ID Card" }
    }
  ],
  "total": 24,
  "limit": 1,
  "offset": 0
}
```

**`400 Bad Request`** (`GET /api/v1/tickets?status=bogus`)
```json
{
  "error": {
    "status": 400,
    "code": "BAD_REQUEST",
    "message": "Unknown status 'bogus'. Must be one of ['called', 'left', 'no-show', 'served', 'waiting']."
  }
}
```

---

### `GET /api/v1/tickets/{id}`

Fetch a single ticket with its live per-service `position` and `in_line` computed by the window function (`Q2`).

**`200 OK`**
```json
{
  "ticket": {
    "id": 32230,
    "status": "waiting",
    "pe_class": false,
    "position": 1,
    "in_line": 6,
    "ahead": 0,
    "created_at": "2026-12-09T16:44:04.506762+00:00",
    "called_at": null,
    "student": { "id": 1, "student_id": "2024-1423", "name": "rieck" },
    "gear": { "id": 1, "name": "Basketball", "rack": "Rack A" },
    "collateral": { "id": 1, "name": "Student ID Card" }
  }
}
```

**`404 Not Found`**
```json
{
  "error": {
    "status": 404,
    "code": "NOT_FOUND",
    "message": "Ticket #999999 not found."
  }
}
```

---

### `POST /api/v1/tickets`

Join the borrowing queue for an active gear category. Enforces one active ticket (`waiting` or `called`) per student ID (`FR-10`, `NFR-02`).

**Request body**
```json
{
  "name": "Marco Dela Cruz",
  "student_id": "2024-1501",
  "service_id": 1,
  "collateral_type_id": 1,
  "pe_class": true
}
```

**`201 Created`** · `Location: /api/v1/tickets/32255`
```json
{
  "ticket": {
    "id": 32255,
    "status": "waiting",
    "pe_class": true,
    "position": 7,
    "in_line": 7,
    "ahead": 6,
    "created_at": "2026-12-10T08:46:01.102344+00:00",
    "called_at": null,
    "student": { "id": 205, "student_id": "2024-1501", "name": "Marco Dela Cruz" },
    "gear": { "id": 1, "name": "Basketball", "rack": "Rack A" },
    "collateral": { "id": 1, "name": "Student ID Card" }
  }
}
```

**`422 Unprocessable Entity`**
```json
{
  "error": {
    "status": 422,
    "code": "VALIDATION_ERROR",
    "message": "Invalid ticket payload.",
    "details": {
      "student_id": "Format must be YYYY-NNNN (e.g. 2024-1423).",
      "service_id": "No active gear category with that ID."
    }
  }
}
```

**`409 Conflict`** (student already has an active ticket)
```json
{
  "error": {
    "status": 409,
    "code": "CONFLICT",
    "message": "Student 2024-1501 already has an active ticket (#32255)."
  }
}
```

---

### `PATCH /api/v1/tickets/{id}`

Transition a ticket's status according to the server-enforced state machine:
- `waiting` -> `called`, `left`
- `called` -> `served`, `no-show`, `waiting`

**Request body**
```json
{
  "status": "served"
}
```

**`200 OK`**
```json
{
  "ticket": {
    "id": 32255,
    "status": "served",
    "pe_class": true,
    "position": null,
    "in_line": null,
    "ahead": 0,
    "created_at": "2026-12-10T08:46:01.102344+00:00",
    "called_at": "2026-12-10T08:47:10.004122+00:00",
    "student": { "id": 205, "student_id": "2024-1501", "name": "Marco Dela Cruz" },
    "gear": { "id": 1, "name": "Basketball", "rack": "Rack A" },
    "collateral": { "id": 1, "name": "Student ID Card" }
  }
}
```

**`409 Conflict`** (disallowed transition, e.g. `waiting` -> `served`)
```json
{
  "error": {
    "status": 409,
    "code": "CONFLICT",
    "message": "Cannot transition ticket #32255 from 'waiting' to 'served'."
  }
}
```

---

### `DELETE /api/v1/tickets/{id}`

Hard-delete a mistaken ticket from the database.

**`204 No Content`** *(empty body)*

**`404 Not Found`**
```json
{
  "error": {
    "status": 404,
    "code": "NOT_FOUND",
    "message": "Ticket #32255 not found."
  }
}
```

---

## Staff Reports (`/api/v1/reports`)

### `GET /api/v1/reports/daily`

Returns Mang Bert's daily gear summary (`Q4`), 7-day rolling summary (`Q6`), collateral breakdown (`Q5`), and peak-hour counts (`Q5`) in Philippine Time (`Asia/Manila`).

**Query parameters**
- `date` *(optional, default today in `Asia/Manila`)*: `YYYY-MM-DD`.

**`200 OK`**
```json
{
  "date": "2026-12-10",
  "gear_summary": [
    {
      "service_id": 3,
      "gear_name": "Badminton",
      "rack": "Rack C",
      "total_tickets": 12,
      "issued_count": 8,
      "no_show_count": 2,
      "left_count": 2,
      "pe_class_count": 5,
      "avg_wait_minutes": 4.25
    }
  ],
  "seven_day_summary": [
    {
      "report_day": "2026-12-10",
      "total_tickets": 48,
      "issued_count": 30,
      "no_show_count": 9,
      "left_count": 9,
      "served_pct": 62.5
    }
  ],
  "collateral_breakdown": [
    { "collateral_type_id": 1, "collateral_name": "Student ID Card", "ticket_count": 32 }
  ],
  "peak_hours": [
    { "hour_of_day": 14, "ticket_count": 11 }
  ]
}
```

**`400 Bad Request`** (`GET /api/v1/reports/daily?date=12-10-2026`)
```json
{
  "error": {
    "status": 400,
    "code": "BAD_REQUEST",
    "message": "Query parameter 'date' must use YYYY-MM-DD format."
  }
}
```
