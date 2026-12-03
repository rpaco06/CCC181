"""Versioned REST API (/api/v1) for VarsityQ (FR-17, FR-18, NFR-02)."""
import re
from datetime import date

from flask import Blueprint, current_app, jsonify, request, url_for
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload
from werkzeug.exceptions import HTTPException

import queries
from models import CollateralType, Service, Ticket, User, db

api_v1 = Blueprint("api_v1", __name__, url_prefix="/api/v1")

STUDENT_ID_PATTERN = re.compile(r"^\d{4}-\d{4}$")

STATUSES = {"waiting", "called", "served", "no-show", "left"}
NEXT_STATUSES = {
    "waiting": {"called", "left"},
    "called": {"served", "no-show", "waiting"},
}


def error_response(status_code: int, code: str, message: str, details: dict | None = None):
    """Consistent JSON error envelope for all /api/v1 4xx and 5xx responses."""
    payload = {
        "error": {
            "status": status_code,
            "code": code,
            "message": message,
        }
    }
    if details:
        payload["error"]["details"] = details
    return jsonify(payload), status_code


@api_v1.errorhandler(HTTPException)
def handle_http_error(e: HTTPException):
    code = e.name.upper().replace(" ", "_")
    return error_response(e.code or 500, code, e.description or e.name)


@api_v1.app_errorhandler(404)
@api_v1.app_errorhandler(405)
def handle_routing_error(e: HTTPException):
    # Return JSON only for /api/v1 paths; keep Flask's HTML error pages for web routes.
    if request.path.startswith(api_v1.url_prefix):
        code = e.name.upper().replace(" ", "_")
        return error_response(e.code or 404, code, e.description or e.name)
    return e


@api_v1.errorhandler(Exception)
def handle_server_error(e: Exception):
    db.session.rollback()
    current_app.logger.exception(e)
    return error_response(500, "INTERNAL_SERVER_ERROR", "Something went wrong.")


def serialize_gear(s: Service, waiting_count: int | None = None) -> dict:
    data = {
        "id": s.id,
        "name": s.name,
        "rack": s.rack,
        "avg_minutes": s.avg_minutes,
        "active": s.active,
    }
    if waiting_count is not None:
        data["waiting_count"] = waiting_count
    return data


def serialize_ticket(t: Ticket, pos: dict | None = None) -> dict:
    if pos is None:
        pos = queries.get_student_position(db.session, t.id) or {}
    return {
        "id": t.id,
        "status": t.status,
        "pe_class": t.pe_class,
        "position": pos.get("position"),
        "in_line": pos.get("in_line"),
        "ahead": pos.get("ahead", 0) if t.status == "waiting" else 0,
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "called_at": t.called_at.isoformat() if t.called_at else None,
        "student": {
            "id": t.user.id,
            "student_id": t.user.student_id,
            "name": t.user.name,
        },
        "gear": {
            "id": t.service.id,
            "name": t.service.name,
            "rack": t.service.rack,
        },
        "collateral": {
            "id": t.collateral_type.id,
            "name": t.collateral_type.name,
        },
    }


def _require_json_object():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return None, error_response(400, "BAD_REQUEST", "Request body must be a JSON object.")
    return body, None


# --- Gear Categories (/api/v1/gear -> services table) ---

@api_v1.get("/gear")
def list_gear():
    active_param = request.args.get("active")
    stmt = db.select(Service).order_by(Service.name.asc())
    if active_param is not None:
        if active_param.lower() in ("true", "1"):
            stmt = stmt.where(Service.active.is_(True))
        elif active_param.lower() in ("false", "0"):
            stmt = stmt.where(Service.active.is_(False))
        else:
            return error_response(
                400,
                "BAD_REQUEST",
                "Query parameter 'active' must be true or false.",
            )
    gear_list = db.session.scalars(stmt).all()
    return jsonify({"gear": [serialize_gear(g) for g in gear_list]})


@api_v1.get("/gear/<int:gear_id>")
def get_gear(gear_id: int):
    gear = db.session.get(Service, gear_id)
    if gear is None:
        return error_response(404, "NOT_FOUND", f"Gear category #{gear_id} not found.")
    waiting_count = db.session.scalar(
        db.select(func.count())
        .select_from(Ticket)
        .where(Ticket.service_id == gear.id, Ticket.status == "waiting")
    )
    return jsonify({"gear": serialize_gear(gear, waiting_count=waiting_count or 0)})


@api_v1.post("/gear")
def create_gear():
    body, err = _require_json_object()
    if err:
        return err

    name = body.get("name")
    rack = body.get("rack")
    avg_minutes = body.get("avg_minutes")
    active = body.get("active", True)

    errors = {}
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 60:
        errors["name"] = "Required string up to 60 characters."
    if not isinstance(rack, str) or not rack.strip() or len(rack.strip()) > 30:
        errors["rack"] = "Required string up to 30 characters."
    if not isinstance(avg_minutes, int) or isinstance(avg_minutes, bool) or avg_minutes < 1:
        errors["avg_minutes"] = "Must be a positive integer."
    if not isinstance(active, bool):
        errors["active"] = "Must be a boolean."
    if errors:
        return error_response(422, "VALIDATION_ERROR", "Invalid gear category payload.", errors)

    gear = Service(name=name.strip(), rack=rack.strip(), avg_minutes=avg_minutes, active=active)
    db.session.add(gear)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return error_response(409, "CONFLICT", f"Gear category '{gear.name}' already exists.")

    return (
        jsonify({"gear": serialize_gear(gear, waiting_count=0)}),
        201,
        {"Location": url_for("api_v1.get_gear", gear_id=gear.id)},
    )


@api_v1.patch("/gear/<int:gear_id>")
def update_gear(gear_id: int):
    gear = db.session.get(Service, gear_id)
    if gear is None:
        return error_response(404, "NOT_FOUND", f"Gear category #{gear_id} not found.")

    body, err = _require_json_object()
    if err:
        return err

    errors = {}
    if "name" in body:
        name = body["name"]
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 60:
            errors["name"] = "Must be 1 to 60 characters."
        else:
            gear.name = name.strip()

    if "rack" in body:
        rack = body["rack"]
        if not isinstance(rack, str) or not rack.strip() or len(rack.strip()) > 30:
            errors["rack"] = "Must be 1 to 30 characters."
        else:
            gear.rack = rack.strip()

    if "avg_minutes" in body:
        avg_minutes = body["avg_minutes"]
        if not isinstance(avg_minutes, int) or isinstance(avg_minutes, bool) or avg_minutes < 1:
            errors["avg_minutes"] = "Must be a positive integer."
        else:
            gear.avg_minutes = avg_minutes

    if "active" in body:
        if not isinstance(body["active"], bool):
            errors["active"] = "Must be a boolean."
        else:
            gear.active = body["active"]

    if errors:
        return error_response(422, "VALIDATION_ERROR", "Invalid update payload.", errors)

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return error_response(409, "CONFLICT", f"Gear category '{gear.name}' already exists.")

    return jsonify({"gear": serialize_gear(gear)})


@api_v1.delete("/gear/<int:gear_id>")
def delete_gear(gear_id: int):
    gear = db.session.get(Service, gear_id)
    if gear is None:
        return error_response(404, "NOT_FOUND", f"Gear category #{gear_id} not found.")
    if gear.tickets:
        return error_response(
            409,
            "CONFLICT",
            f"Cannot delete '{gear.name}' because it has attached tickets.",
        )
    db.session.delete(gear)
    db.session.commit()
    return "", 204


@api_v1.post("/gear/<int:gear_id>/call-next")
def call_next_for_gear(gear_id: int):
    gear = db.session.get(Service, gear_id)
    if gear is None:
        return error_response(404, "NOT_FOUND", f"Gear category #{gear_id} not found.")

    nxt = queries.call_next_ticket(db.session, service_id=gear_id)
    if nxt is None:
        return error_response(
            409,
            "CONFLICT",
            f"No one is waiting for gear category '{gear.name}'.",
        )
    return jsonify({"ticket": serialize_ticket(nxt, pos={"position": None, "in_line": None, "ahead": 0})})


# --- Queue Tickets (/api/v1/tickets) ---

@api_v1.get("/tickets")
def list_tickets():
    status_param = request.args.get("status", "waiting")
    if status_param not in STATUSES:
        return error_response(
            400,
            "BAD_REQUEST",
            f"Unknown status '{status_param}'. Must be one of {sorted(STATUSES)}.",
        )

    service_id_raw = request.args.get("service_id")
    service_id = None
    if service_id_raw is not None:
        try:
            service_id = int(service_id_raw)
        except ValueError:
            return error_response(
                400,
                "BAD_REQUEST",
                "Query parameter 'service_id' must be an integer.",
            )

    limit = min(max(request.args.get("limit", 20, type=int), 1), 100)
    offset = max(request.args.get("offset", 0, type=int), 0)

    base = db.select(Ticket).filter_by(status=status_param)
    if service_id is not None:
        base = base.where(Ticket.service_id == service_id)

    total = db.session.scalar(db.select(func.count()).select_from(base.subquery())) or 0
    items_stmt = (
        base.options(
            joinedload(Ticket.user),
            joinedload(Ticket.service),
            joinedload(Ticket.collateral_type),
        )
        .order_by(Ticket.created_at.asc(), Ticket.id.asc())
        .limit(limit)
        .offset(offset)
    )
    items = db.session.scalars(items_stmt).all()

    return jsonify({
        "items": [serialize_ticket(t) for t in items],
        "total": total,
        "limit": limit,
        "offset": offset,
    })


@api_v1.get("/tickets/<int:ticket_id>")
def get_ticket(ticket_id: int):
    ticket = db.session.get(Ticket, ticket_id)
    if ticket is None:
        return error_response(404, "NOT_FOUND", f"Ticket #{ticket_id} not found.")
    return jsonify({"ticket": serialize_ticket(ticket)})


@api_v1.post("/tickets")
def create_ticket():
    body, err = _require_json_object()
    if err:
        return err

    name = body.get("name")
    student_id = body.get("student_id")
    service_id = body.get("service_id")
    collateral_type_id = body.get("collateral_type_id")
    pe_class = body.get("pe_class", False)

    errors = {}
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
        errors["name"] = "Enter full name (1 to 100 characters)."
    if not isinstance(student_id, str) or not STUDENT_ID_PATTERN.match(student_id.strip()):
        errors["student_id"] = "Format must be YYYY-NNNN (e.g. 2024-1423)."

    service = None
    if not isinstance(service_id, int) or isinstance(service_id, bool):
        errors["service_id"] = "Must be an integer gear category ID."
    else:
        service = db.session.get(Service, service_id)
        if service is None or not service.active:
            errors["service_id"] = "No active gear category with that ID."

    collateral_type = None
    if not isinstance(collateral_type_id, int) or isinstance(collateral_type_id, bool):
        errors["collateral_type_id"] = "Must be an integer collateral type ID."
    else:
        collateral_type = db.session.get(CollateralType, collateral_type_id)
        if collateral_type is None:
            errors["collateral_type_id"] = "No collateral type with that ID."

    if not isinstance(pe_class, bool):
        errors["pe_class"] = "Must be a boolean."

    if errors:
        return error_response(422, "VALIDATION_ERROR", "Invalid ticket payload.", errors)

    clean_name = name.strip()
    clean_sid = student_id.strip()

    user = db.session.scalar(db.select(User).filter_by(student_id=clean_sid))
    if user is not None:
        existing_active = db.session.scalar(
            db.select(Ticket).filter(
                Ticket.user_id == user.id,
                Ticket.status.in_(["waiting", "called"]),
            )
        )
        if existing_active is not None:
            return error_response(
                409,
                "CONFLICT",
                f"Student {clean_sid} already has an active ticket (#{existing_active.id}).",
            )
    else:
        user = User(student_id=clean_sid, name=clean_name)

    ticket = Ticket(
        user=user,
        service=service,
        collateral_type=collateral_type,
        pe_class=pe_class,
    )
    db.session.add(ticket)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return error_response(
            409,
            "CONFLICT",
            f"Student {clean_sid} already has an active ticket.",
        )

    return (
        jsonify({"ticket": serialize_ticket(ticket)}),
        201,
        {"Location": url_for("api_v1.get_ticket", ticket_id=ticket.id)},
    )


@api_v1.patch("/tickets/<int:ticket_id>")
def update_ticket(ticket_id: int):
    ticket = db.session.get(Ticket, ticket_id)
    if ticket is None:
        return error_response(404, "NOT_FOUND", f"Ticket #{ticket_id} not found.")

    body, err = _require_json_object()
    if err:
        return err

    if "status" not in body:
        return error_response(422, "VALIDATION_ERROR", "Invalid change.", {"status": "Required."})

    new_status = body["status"]
    if not isinstance(new_status, str) or new_status not in STATUSES:
        return error_response(
            422,
            "VALIDATION_ERROR",
            "Invalid change.",
            {"status": f"Must be one of {sorted(STATUSES)}."},
        )

    if new_status not in NEXT_STATUSES.get(ticket.status, set()):
        return error_response(
            409,
            "CONFLICT",
            f"Cannot transition ticket #{ticket_id} from '{ticket.status}' to '{new_status}'.",
        )

    ticket.status = new_status
    if new_status == "called":
        ticket.called_at = func.now()
    db.session.commit()
    return jsonify({"ticket": serialize_ticket(ticket)})


@api_v1.delete("/tickets/<int:ticket_id>")
def delete_ticket(ticket_id: int):
    ticket = db.session.get(Ticket, ticket_id)
    if ticket is None:
        return error_response(404, "NOT_FOUND", f"Ticket #{ticket_id} not found.")
    db.session.delete(ticket)
    db.session.commit()
    return "", 204


@api_v1.post("/tickets/call-next")
def call_next_ticket():
    body = request.get_json(silent=True)
    if body is None:
        body = {}
    elif not isinstance(body, dict):
        return error_response(400, "BAD_REQUEST", "Request body must be a JSON object.")

    service_id = body.get("service_id")
    if service_id is not None and (not isinstance(service_id, int) or isinstance(service_id, bool)):
        return error_response(422, "VALIDATION_ERROR", "Invalid payload.", {"service_id": "Must be an integer."})

    nxt = queries.call_next_ticket(db.session, service_id=service_id)
    if nxt is None:
        return error_response(409, "CONFLICT", "No waiting tickets in the queue.")

    return jsonify({"ticket": serialize_ticket(nxt, pos={"position": None, "in_line": None, "ahead": 0})})


def _transition_ticket(ticket_id: int, required_status: str, next_status: str):
    ticket = db.session.get(Ticket, ticket_id)
    if ticket is None:
        return error_response(404, "NOT_FOUND", f"Ticket #{ticket_id} not found.")
    if ticket.status != required_status:
        return error_response(
            409,
            "CONFLICT",
            f"Ticket #{ticket_id} cannot transition from '{ticket.status}' to '{next_status}'.",
        )
    ticket.status = next_status
    db.session.commit()
    return jsonify({"ticket": serialize_ticket(ticket)})


@api_v1.post("/tickets/<int:ticket_id>/serve")
def serve_ticket(ticket_id: int):
    return _transition_ticket(ticket_id, "called", "served")


@api_v1.post("/tickets/<int:ticket_id>/no-show")
def no_show_ticket(ticket_id: int):
    return _transition_ticket(ticket_id, "called", "no-show")


@api_v1.post("/tickets/<int:ticket_id>/cancel")
def cancel_ticket(ticket_id: int):
    return _transition_ticket(ticket_id, "waiting", "left")


# --- Mang Bert's Daily Report (/api/v1/reports/daily) ---

@api_v1.get("/reports/daily")
def daily_report():
    date_str = request.args.get("date")
    if date_str:
        try:
            target_date = date.fromisoformat(date_str)
        except ValueError:
            return error_response(
                400,
                "BAD_REQUEST",
                "Query parameter 'date' must use YYYY-MM-DD format.",
            )
    else:
        target_date = queries.today_ph()

    by_gear = queries.get_daily_staff_report(db.session, report_date=target_date)
    seven_day = queries.get_seven_day_summary(db.session, end_date=target_date)
    breakdown = queries.get_collateral_and_peak_hours(db.session, report_date=target_date)
    return jsonify({
        "date": target_date.isoformat(),
        "gear_summary": by_gear,
        "seven_day_summary": seven_day,
        "collateral_breakdown": breakdown["collateral"],
        "peak_hours": breakdown["peak_hours"],
    })
