"""Leave requests, balances and approvals."""
from __future__ import annotations

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import get_db
from .security import admin_required, login_required
from .services import (
    cancel_leave_request,
    create_leave_request,
    format_days,
    get_leave_balance_for_type,
    get_leave_balances,
    get_leave_requests,
    get_upcoming_leaves,
    leave_balance_totals,
    leave_status_counts,
    review_leave_request,
)
from .utils import datefmt, safe_next, today

bp = Blueprint("leave", __name__, url_prefix="/leave")

STATUS_FILTERS = ("all", "pending", "approved", "rejected", "cancelled")


@bp.get("")
@login_required
def index():
    db = get_db()
    status_filter = request.args.get("status", "all")
    if status_filter not in STATUS_FILTERS:
        status_filter = "all"

    if g.user["role"] == "admin":
        requests = get_leave_requests(db, status=status_filter)
        year = today().year
        for req in requests:
            if req["status"] == "pending":
                start_year = int(req["start_date"][:4])
                balance = get_leave_balance_for_type(db, req["employee_id"], req["leave_type_id"], start_year)
                req["balance_remaining"] = balance["remaining"] if balance else 0
                req["balance_allocated"] = balance["allocated"] if balance else 0
                req["balance_year"] = start_year
        counts = leave_status_counts(db)
        upcoming = get_upcoming_leaves(db, 6)
        policy = db.execute("SELECT * FROM leave_types ORDER BY id").fetchall()
        return render_template(
            "leave/admin.html",
            active_nav="leave",
            requests=requests,
            counts=counts,
            status_filter=status_filter,
            upcoming=upcoming,
            policy=policy,
            pending_count=counts["pending"],
        )

    if g.user["employee_id"] is None:
        abort(403)
    employee_id = g.user["employee_id"]
    balances = get_leave_balances(db, employee_id)
    totals = leave_balance_totals(balances)
    counts = leave_status_counts(db, employee_id=employee_id)
    requests = get_leave_requests(db, status=status_filter, employee_id=employee_id)
    upcoming = get_upcoming_leaves(db, 6, exclude_employee_id=employee_id)
    leave_types = db.execute("SELECT * FROM leave_types ORDER BY id").fetchall()
    min_date = today().isoformat()
    return render_template(
        "leave/me.html",
        active_nav="leave",
        balances=balances,
        totals=totals,
        counts=counts,
        requests=requests,
        status_filter=status_filter,
        upcoming=upcoming,
        leave_types=leave_types,
        min_date=min_date,
        year=today().year,
    )


@bp.post("/request")
@login_required
def request_leave():
    if g.user["employee_id"] is None:
        abort(403)
    leave_type_raw = request.form.get("leave_type_id", "")
    start_date = request.form.get("start_date", "")
    end_date = request.form.get("end_date", "")
    reason = request.form.get("reason", "")
    if not leave_type_raw.isdigit():
        flash("Please choose a leave type.", "error")
        return redirect(url_for("leave.index"))
    ok, message, _request_id = create_leave_request(
        get_db(), g.user["employee_id"], int(leave_type_raw), start_date, end_date, reason
    )
    flash(message, "success" if ok else "error")
    return redirect(url_for("leave.index"))


@bp.post("/<int:request_id>/cancel")
@login_required
def cancel(request_id):
    ok, message = cancel_leave_request(get_db(), request_id, dict(g.user))
    flash(message, "success" if ok else "error")
    return redirect(safe_next(request.form.get("next"), url_for("leave.index")))


@bp.post("/<int:request_id>/review")
@admin_required
def review(request_id):
    action = request.form.get("action", "")
    note = request.form.get("note", "")
    ok, message = review_leave_request(get_db(), request_id, g.user["employee_id"], action, note)
    flash(message, "success" if ok else "error")
    return redirect(safe_next(request.form.get("next"), url_for("leave.index", status="pending")))
