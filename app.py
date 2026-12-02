"""VarsityQ: a queue management system for borrowing sports gear at MSU-IIT.
Run it with:
    flask --app app run --debug
then open http://127.0.0.1:5000
"""
import os
import re
from datetime import date, timedelta, timezone

from dotenv import load_dotenv
from flask import Flask, abort, flash, redirect, render_template, request, url_for
from flask_migrate import Migrate
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from api_v1 import api_v1
import queries
from models import CollateralType, Service, Ticket, User, db

load_dotenv()

app = Flask(__name__)
app.secret_key = "dev-only-change-me"  # Week 11 moves this into an environment variable
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ["DATABASE_URL"]
app.config["SQLALCHEMY_ECHO"] = os.environ.get("SQLALCHEMY_ECHO") == "1"

db.init_app(app)
migrate = Migrate(app, db)


@app.cli.command("seed")
def seed():
    """Add the starting data if it is not there yet. Safe to run more than once."""
    # ESTIMATED sample values: not measured at the counter yet. Replace them once timed.
    starting_services = [
        ("Basketball", "Rack A", 2),
        ("Volleyball", "Rack B", 2),
        ("Badminton", "Rack C", 3),
        ("Table tennis", "Rack D", 3),
    ]
    starting_collaterals = ["Student ID Card", "Other ID", "Cash deposit"]

    added_services = 0
    for name, rack, minutes in starting_services:
        exists = db.session.scalar(db.select(Service).filter_by(name=name))
        if exists is None:
            db.session.add(Service(name=name, rack=rack, avg_minutes=minutes))
            added_services += 1

    added_collaterals = 0
    for name in starting_collaterals:
        exists = db.session.scalar(db.select(CollateralType).filter_by(name=name))
        if exists is None:
            db.session.add(CollateralType(name=name))
            added_collaterals += 1

    db.session.commit()
    print(f"Added {added_services} services and {added_collaterals} collateral types.")


PH_TIME = timezone(timedelta(hours=8))  # Philippine time has no daylight saving


@app.template_filter("local")
def local_time(value):
    """Show a database time in Philippine time, e.g. Oct 26, 08:01 AM."""
    return value.astimezone(PH_TIME).strftime("%b %d, %I:%M %p") if value else ""


def people_ahead(t):
    """Count tickets still waiting that joined before t using Q2."""
    pos = queries.get_student_position(db.session, t.id)
    return pos["ahead"] if pos else 0


@app.route("/")
def index():
    return render_template("index.html")


# Student ID format: 4 digits, a hyphen, 4 digits (for example 2024-1423).
STUDENT_ID_PATTERN = re.compile(r"^\d{4}-\d{4}$")


def all_services():
    return db.session.scalars(db.select(Service).order_by(Service.name)).all()
def active_services():
    return db.session.scalars(
        db.select(Service).where(Service.active.is_(True)).order_by(Service.name)
    ).all()

def collateral_names():
    return db.session.scalars(db.select(CollateralType.name).order_by(CollateralType.id)).all()


@app.get("/join")
def join_form():
    return render_template("join.html", services=active_services(),
                           collaterals=collateral_names(), form={})


@app.post("/join")
def join():
    form = request.form
    name = form.get("name", "").strip()
    student_id = form.get("student_id", "").strip()
    service_id = form.get("service_id", type=int)
    collateral = form.get("collateral", "")
    pe_class = form.get("pe_class") == "on"

    service = db.session.get(Service, service_id) if service_id else None
    collateral_type = db.session.scalar(
        db.select(CollateralType).filter_by(name=collateral))

    # Never trust form input: the server checks every field.
    errors = {}
    if not name or len(name) > 100:
        errors["name"] = "Enter your full name (up to 100 characters)."
    if not STUDENT_ID_PATTERN.match(student_id):
        errors["student_id"] = "Enter your student ID as 4 digits, a hyphen, then 4 digits (for example 2024-1423)."
    if service is None or not service.active:
        errors["service_id"] = "Choose the gear you want to borrow."
    if collateral_type is None:
        errors["collateral"] = "Choose the collateral you will leave."

    # Reuse the student's record if the ID is already known (the first name stays).
    user = None
    if not errors:
        user = db.session.scalar(db.select(User).filter_by(student_id=student_id))
        if user is not None:
            active = db.session.scalar(
                db.select(Ticket).filter(Ticket.user_id == user.id,
                                         Ticket.status.in_(["waiting", "called"])))
            if active is not None:
                errors["student_id"] = (f"This student ID already has an active ticket "
                                        f"(#{active.id}). Leave the queue first to join again.")

    if errors:
        flash("Please fix the highlighted fields.", "danger")
        return render_template("join.html", services=active_services(),
                               collaterals=collateral_names(), form=form,
                               errors=errors), 400

    if user is None:
        user = User(student_id=student_id, name=name)
    ticket = Ticket(user=user, service=service, collateral_type=collateral_type,
                    pe_class=pe_class)
    db.session.add(ticket)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("Something went wrong saving your ticket. Please try again.", "danger")
        return render_template("join.html", services=active_services(),
                               collaterals=collateral_names(), form=form,
                               errors={}), 409

    flash(f"You joined the queue. Your ticket is #{ticket.id}.", "success")
    return redirect(url_for("ticket", ticket_id=ticket.id))


@app.get("/staff")
def staff_dashboard():
    service_id = request.args.get("service_id", type=int)
    queue = queries.get_active_queue(db.session, service_id=service_id)
    waiting = sum(1 for t in queue if t["status"] == "waiting")
    return render_template("staff.html", queue=queue, services=all_services(),
                           selected=service_id, waiting=waiting)


@app.post("/staff/call-next")
def staff_call_next():
    # Staff actions change data, so they use POST and never a plain link.
    service_id = request.form.get("service_id", type=int)
    stmt = (db.select(Ticket).filter_by(status="waiting")
            .order_by(Ticket.created_at, Ticket.id).with_for_update(skip_locked=True).limit(1))
    if service_id:
        stmt = stmt.where(Ticket.service_id == service_id)
    nxt = db.session.scalar(stmt)
    if nxt is None:
        flash("No one is waiting.", "warning")
    else:
        nxt.status = "called"
        nxt.called_at = func.now()  # the database fills in the time
        db.session.commit()
        flash(f"Ticket #{nxt.id} ({nxt.user.name}) called.", "info")
    return redirect(url_for("staff_dashboard", service_id=service_id))


# action -> (status the ticket must have now, new status, words for the message)
STAFF_ACTIONS = {
    "serve": ("called", "served", "issued"),
    "no-show": ("called", "no-show", "no-show"),
}


@app.post("/staff/tickets/<int:ticket_id>/<action>")
def staff_action(ticket_id, action):
    rule = STAFF_ACTIONS.get(action)
    if rule is None:
        abort(404)
    t = db.get_or_404(Ticket, ticket_id)
    required, new_status, words = rule
    if t.status != required:
        flash(f"Ticket #{ticket_id} must be called first.", "warning")
    else:
        t.status = new_status
        db.session.commit()
        flash(f"Ticket #{ticket_id} marked {words}.", "info")
    return redirect(url_for("staff_dashboard", service_id=request.form.get("service_id", type=int)))


@app.post("/staff/tickets/<int:ticket_id>/delete")
def delete_ticket(ticket_id):
    t = db.get_or_404(Ticket, ticket_id)
    db.session.delete(t)  # hard delete: the row is gone for good
    db.session.commit()
    flash(f"Ticket #{ticket_id} was deleted.", "warning")
    return redirect(url_for("staff_dashboard", service_id=request.form.get("service_id", type=int)))


@app.get("/queue/<int:ticket_id>")
def ticket(ticket_id):
    t = db.get_or_404(Ticket, ticket_id)
    pos = queries.get_student_position(db.session, t.id) or {}
    return render_template(
        "ticket.html",
        ticket=t,
        service=t.service,
        position=pos.get("position"),
        in_line=pos.get("in_line"),
        ahead=pos.get("ahead", 0),
    )


@app.get("/queue/<int:ticket_id>/status.json")
def ticket_status(ticket_id):
    t = db.get_or_404(Ticket, ticket_id)
    pos = queries.get_student_position(db.session, t.id) or {}
    return {
        "status": t.status,
        "position": pos.get("position"),
        "in_line": pos.get("in_line"),
        "ahead": pos.get("ahead", 0),
    }


@app.post("/queue/<int:ticket_id>/leave")
def leave_queue(ticket_id):
    t = db.get_or_404(Ticket, ticket_id)
    if t.status != "waiting":
        flash("This ticket can no longer be cancelled.", "warning")
        return redirect(url_for("ticket", ticket_id=ticket_id))
    t.status = "left"  # soft delete: the row stays for reports
    db.session.commit()
    flash(f"You left the queue. Ticket #{ticket_id} was cancelled.", "info")
    return redirect(url_for("index"))


@app.get("/staff/services")
def services_list():
    return render_template("services.html", services=all_services())


@app.post("/staff/services")
def service_create():
    name = request.form.get("name", "").strip()
    rack = request.form.get("rack", "").strip()
    avg_minutes = request.form.get("avg_minutes", type=int)

    if not name or len(name) > 60 or not rack or len(rack) > 30 or not avg_minutes or avg_minutes < 1:
        flash("Enter a gear name (max 60), rack (max 30), and average minutes above 0.", "danger")
        return redirect(url_for("services_list"))

    db.session.add(Service(name=name, rack=rack, avg_minutes=avg_minutes))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash(f"A gear category named '{name}' already exists.", "danger")
        return redirect(url_for("services_list"))

    flash(f"Added gear category '{name}'.", "success")
    return redirect(url_for("services_list"))


@app.post("/staff/services/<int:service_id>/edit")
def service_edit(service_id):
    s = db.get_or_404(Service, service_id)
    name = request.form.get("name", "").strip()
    rack = request.form.get("rack", "").strip()
    avg_minutes = request.form.get("avg_minutes", type=int)
    active = "active" in request.form

    if not name or len(name) > 60 or not rack or len(rack) > 30 or not avg_minutes or avg_minutes < 1:
        flash("Enter a valid gear name, rack, and average minutes above 0.", "danger")
        return redirect(url_for("services_list"))

    s.name = name
    s.rack = rack
    s.avg_minutes = avg_minutes
    s.active = active
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash(f"A gear category named '{name}' already exists.", "danger")
        return redirect(url_for("services_list"))

    flash(f"Updated '{s.name}'.", "info")
    return redirect(url_for("services_list"))


@app.post("/staff/services/<int:service_id>/delete")
def service_delete(service_id):
    s = db.get_or_404(Service, service_id)
    if s.tickets:
        flash(f"Cannot delete '{s.name}' because it has existing tickets. Uncheck Active to hide it instead.", "warning")
        return redirect(url_for("services_list"))
    db.session.delete(s)
    db.session.commit()
    flash(f"Deleted gear category '{s.name}'.", "warning")
    return redirect(url_for("services_list"))

app.register_blueprint(api_v1)


@app.get("/staff/report")
def staff_report():
    date_str = request.args.get("date")
    try:
        target_date = date.fromisoformat(date_str) if date_str else queries.today_ph()
    except ValueError:
        flash("Invalid date format; showing today's summary.", "warning")
        target_date = queries.today_ph()
    summary = queries.get_daily_staff_report(db.session, report_date=target_date)
    seven_day = queries.get_seven_day_summary(db.session, end_date=target_date)
    breakdown = queries.get_collateral_and_peak_hours(db.session, report_date=target_date)
    return render_template(
        "report.html",
        report_date=target_date.isoformat(),
        summary=summary,
        seven_day=seven_day,
        collateral=breakdown["collateral"],
        peak_hours=breakdown["peak_hours"],
    )




if __name__ == "__main__":
    # Lets you also start the app with: python app.py
    app.run(debug=True, port=5001)
