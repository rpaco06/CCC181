"""VarsityQ: a queue management system for borrowing sports gear at MSU-IIT.
Run it with:
    flask --app app run --debug
then open http://127.0.0.1:5000
"""
import os
import re

from dotenv import load_dotenv
from flask import Flask, abort, flash, redirect, render_template, request, url_for
from flask_migrate import Migrate
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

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



def get_service(service_id):
    """Return the gear category with this id, or None."""
    for service in SERVICES:
        if service["id"] == service_id:
            return service
    return None


def people_ahead(t):
    """People still waiting who arrived before this ticket.

    Staff call the next person in order of arrival, so everyone at the counter
    counts, whatever gear they asked for.
    """
    return sum(1 for x in TICKETS if x["status"] == "waiting" and x["number"] < t["number"])

def get_ticket(number):
    """Return the ticket with this number, or None."""
    for t in TICKETS:
        if t["number"] == number:
            return t
    return None


@app.route("/")
def index():
    return render_template("index.html")


# Student ID format: 4 digits, a hyphen, 4 digits (for example 2024-1423).
STUDENT_ID_PATTERN = re.compile(r"^\d{4}-\d{4}$")


def all_services():
    return db.session.scalars(db.select(Service).order_by(Service.name)).all()


def collateral_names():
    return db.session.scalars(db.select(CollateralType.name).order_by(CollateralType.id)).all()


@app.get("/join")
def join_form():
    return render_template("join.html", services=all_services(),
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
    if service is None:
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
        return render_template("join.html", services=all_services(),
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
        return render_template("join.html", services=all_services(),
                               collaterals=collateral_names(), form=form,
                               errors={}), 409

    flash(f"You joined the queue. Your ticket is #{ticket.id}.", "success")
    return redirect(url_for("ticket", ticket_id=ticket.id))


@app.get("/staff")
def staff_dashboard():
    service_id = request.args.get("service_id", type=int)
    queue = [t for t in TICKETS if t["status"] in ("waiting", "called")]
    if service_id:
        queue = [t for t in queue if t["service_id"] == service_id]
    queue.sort(key=lambda t: t["number"])  # order of arrival
    waiting = sum(1 for t in queue if t["status"] == "waiting")
    by_id = {s["id"]: s for s in SERVICES}
    return render_template("staff.html", queue=queue, services=SERVICES,
                           by_id=by_id, selected=service_id, waiting=waiting)


@app.post("/staff/call-next")
def staff_call_next():
    # Staff actions change data, so they use POST and never a plain link.
    service_id = request.form.get("service_id", type=int)
    waiting = [t for t in TICKETS
               if t["status"] == "waiting"
               and (not service_id or t["service_id"] == service_id)]
    if waiting:
        nxt = min(waiting, key=lambda t: t["number"])
        nxt["status"] = "called"
        flash(f"Ticket #{nxt['number']} ({nxt['name']}) called.", "info")
    else:
        flash("No one is waiting.", "warning")
    return redirect(url_for("staff_dashboard", service_id=service_id))


# action -> (status the ticket must have now, new status, words for the message)
STAFF_ACTIONS = {
    "serve": ("called", "served", "issued"),
    "no-show": ("called", "no-show", "no-show"),
}


@app.post("/staff/tickets/<int:ticket_id>/<action>")
def staff_action(ticket_id, action):
    t = get_ticket(ticket_id)
    rule = STAFF_ACTIONS.get(action)
    if t is None or rule is None:
        abort(404)
    required, new_status, words = rule
    if t["status"] != required:
        flash(f"Ticket #{ticket_id} must be called first.", "warning")
    else:
        t["status"] = new_status
        flash(f"Ticket #{ticket_id} marked {words}.", "info")
    return redirect(url_for("staff_dashboard", service_id=request.form.get("service_id", type=int)))


@app.get("/queue/<int:ticket_id>")
def ticket(ticket_id):
    # <int:ticket_id> only matches numbers, so /queue/abc returns 404.
    t = get_ticket(ticket_id)
    if t is None:
        abort(404)
    ahead = people_ahead(t)
    return render_template("ticket.html", ticket=t, service=get_service(t["service_id"]),
                           ahead=ahead)


@app.get("/queue/<int:ticket_id>/status.json")
def ticket_status(ticket_id):
    t = get_ticket(ticket_id)
    if t is None:
        abort(404)
    return {"status": t["status"], "ahead": people_ahead(t)}


@app.post("/queue/<int:ticket_id>/leave")
def leave_queue(ticket_id):
    t = get_ticket(ticket_id)
    if t is None:
        abort(404)
    if t["status"] != "waiting":
        flash("This ticket can no longer be cancelled.", "warning")
        return redirect(url_for("ticket", ticket_id=ticket_id))
    t["status"] = "no-show"
    flash(f"You left the queue. Ticket #{ticket_id} was cancelled.", "info")
    return redirect(url_for("index"))

if __name__ == "__main__":
    # Lets you also start the app with: python app.py
    app.run(debug=True)