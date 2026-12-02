"""Versioned REST API (/api/v1) for VarsityQ (FR-17, FR-18, NFR-02)."""
import re
from datetime import date

from flask import Blueprint, jsonify, request
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

import queries
from models import CollateralType, Service, Ticket, User, db

api_v1 = Blueprint("api_v1", __name__, url_prefix="/api/v1")

STUDENT_ID_PATTERN = re.compile(r"^\d{4}-\d{4}$")


def error_response(status_code: int, code: str, message: str, details: dict | None = None):
    payload = {"error": {"code": code, "message": message}}
    if details:
        payload["error"]["details"] = details
    return jsonify(payload), status_code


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


def serialize_ticket(t: Ticket, ahead: int | None = None) -> dict:
    data = {
        "id": t.id,
        "status": t.status,
        "pe_class": t.pe_class,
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
    if ahead is not None:
        data["ahead"] = ahead
    return data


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
            return error_response(400, "VALIDATION_ERROR", "Query parameter 'active' must be true or false.")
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
    body = request.get_json(silent=True) or {}
    name = str(body.get("name", "")).strip()
    rack = str(body.get("rack", "")).strip()
    avg_minutes = body.get("avg_minutes")
    active = body.get("active", True)

    errors = {}
    if not name or len(name) > 60:
        errors["name"] = "Required string up to 60 characters."
    if not rack or len(rack) > 30:
        errors["rack"] = "Required string up to 30 characters."
    if not isinstance(avg_minutes, int) or isinstance(avg_minutes, bool) or avg_minutes < 1:
        errors["avg_minutes"] = "Must be a positive integer."
    if not isinstance(active, bool):
        errors["active"] = "Must be a boolean."
    if errors:
        return error_response(400, "VALIDATION_ERROR", "Invalid gear category payload.", errors)

    gear = Service(name=name, rack=rack, avg_minutes=avg_minutes, active=active)
    db.session.add(gear)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return error_response(409, "CONFLICT", f"Gear category '{name}' already exists.")

    return jsonify({"gear": serialize_gear(gear, waiting_count=0)}), 201


@api_v1.patch("/gear/<int:gear_id>")
def update_gear(gear_id: int):
    gear = db.session.get(Service, gear_id)
    if gear is None:
        return error_response(404, "NOT_FOUND", f"Gear category #{gear_id} not found.")

    body = request.get_json(silent=True) or {}
    errors = {}

    if "name" in body:
        name = str(body["name"]).strip()
        if not name or len(name) > 60:
            errors["name"] = "Must be 1 to 60 characters."
        else:
            gear.name = name

    if "rack" in body:
        rack = str(body["rack"]).strip()
        if not rack or len(rack) > 30:
            errors["rack"] = "Must be 1 to 30 characters."
        else:
            gear.rack = rack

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
        return error_response(400, "VALIDATION_ERROR", "Invalid update payload.", errors)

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


# --- Queue Tickets (/api/v1/tickets) ---

@api_v1.get("/tickets")
def list_tickets():
    service_id_raw = request.args.get("service_id")
    status_param = request.args.get("status")

    service_id = None
    if service_id_raw is not None:
        try:
            service_id = int(service_id_raw)
        except ValueError:
            return error_response(400, "VALIDATION_ERROR", "Query parameter 'service_id' must be an integer.")

    if status_param is not None and status_param not in ("waiting", "called"):
        return error_response(400, "VALIDATION_ERROR", "Query parameter 'status' must be 'waiting' or 'called'.")

    rows = queries.get_active_queue(db.session, service_id=service_id)
    if status_param is not None:
        rows = [r for r in rows if r["status"] == status_param]

    for r in rows:
        if r.get("created_at"):
            r["created_at"] = r["created_at"].isoformat()
        if r.get("called_at"):
            r["called_at"] = r["called_at"].isoformat()

    return jsonify({"tickets": rows})


@api_v1.post("/tickets")
def create_ticket():
    body = request.get_json(silent=True) or {}
    name = str(body.get("name", "")).strip()
    student_id = str(body.get("student_id", "")).strip()
    service_id = body.get("service_id")
    collateral_type_id = body.get("collateral_type_id")
    pe_class = body.get("pe_class", False)

    errors = {}
    if not name or len(name) > 100:
        errors["name"] = "Enter full name (1 to 100 characters)."
    if not STUDENT_ID_PATTERN.match(student_id):
        errors["student_id"] = "Format must be YYYY-NNNN (e.g. 2024-1423)."
    if not isinstance(service_id, int) or isinstance(service_id, bool):
        errors["service_id"] = "Must be an integer gear category ID."
    if not isinstance(collateral_type_id, int) or isinstance(collateral_type_id, bool):
        errors["collateral_type_id"] = "Must be an integer collateral type ID."
    if not isinstance(pe_class, bool):
        errors["pe_class"] = "Must be a boolean."
    if errors:
        return error_response(400, "VALIDATION_ERROR", "Invalid ticket payload.", errors)

    service = db.session.get(Service, service_id)
    if service is None:
        return error_response(404, "NOT_FOUND", f"Gear category #{service_id} not found.")
    if not service.active:
        return error_response(400, "VALIDATION_ERROR", f"Gear category '{service.name}' is currently inactive.")

    collateral_type = db.session.get(CollateralType, collateral_type_id)
    if collateral_type is None:
        return error_response(404, "NOT_FOUND", f"Collateral type #{collateral_type_id} not found.")

    user = db.session.scalar(db.select(User).filter_by(student_id=student_id))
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
                f"Student {student_id} already has an active ticket (#{existing_active.id}).",
            )
    else:
        user = User(student_id=student_id, name=name)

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
            f"Student {student_id} already has an active ticket.",
        )

    pos = queries.get_student_position(db.session, ticket.id)
    ahead = pos["ahead"] if pos else 0
    return jsonify({"ticket": serialize_ticket(ticket, ahead=ahead)}), 201


@api_v1.post("/tickets/call-next")
def call_next_ticket():
    body = request.get_json(silent=True) or {}
    service_id = body.get("service_id")
    if service_id is not None and (not isinstance(service_id, int) or isinstance(service_id, bool)):
        return error_response(400, "VALIDATION_ERROR", "service_id must be an integer.")

    stmt = (
        db.select(Ticket)
        .filter_by(status="waiting")
        .order_by(Ticket.created_at.asc(), Ticket.id.asc())
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if service_id is not None:
        stmt = stmt.where(Ticket.service_id == service_id)

    nxt = db.session.scalar(stmt)
    if nxt is None:
        return error_response(404, "NOT_FOUND", "No waiting tickets in the queue.")

    nxt.status = "called"
    nxt.called_at = func.now()
    db.session.commit()
    return jsonify({"ticket": serialize_ticket(nxt, ahead=0)})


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
            return error_response(400, "VALIDATION_ERROR", "Query parameter 'date' must use YYYY-MM-DD format.")
    else:
        target_date = queries.today_ph()

    by_gear = queries.get_daily_staff_report(db.session, report_date=target_date)
    breakdown = queries.get_collateral_and_peak_hours(db.session, report_date=target_date)
    return jsonify({
        "date": target_date.isoformat(),
        "gear_summary": by_gear,
        "collateral_breakdown": breakdown["collateral"],
        "peak_hours": breakdown["peak_hours"],
    })
