"""Attendance register for admins and self-service for employees."""
from __future__ import annotations

from datetime import timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import get_db
from .security import admin_required, login_required
from .services import (
    ATTENDANCE_LABELS,
    clock_in,
    clock_out,
    get_effective_attendance,
    get_employee_day,
    get_employee_month,
    summarize_attendance,
    update_attendance_admin,
)
from .utils import csv_response, datefmt, parse_date, safe_next, today, valid_month

bp = Blueprint("attendance", __name__, url_prefix="/attendance")

FILTERABLE = ("present", "remote", "late", "on_leave", "absent", "half_day", "not_marked")


@bp.get("")
@login_required
def index():
    db = get_db()
    if g.user["role"] != "admin":
        if g.user["employee_id"] is None:
            abort(403)
        current_ym = today().strftime("%Y-%m")
        ym = valid_month(request.args.get("month"))
        if ym > current_ym:
            ym = current_ym
        month = get_employee_month(db, g.user["employee_id"], ym)
        today_row = get_employee_day(db, g.user["employee_id"], today().isoformat())
        return render_template(
            "attendance/me.html",
            active_nav="attendance",
            month=month,
            today_row=today_row,
            today_label=datefmt(today(), "weekday"),
            is_today_month=(ym == current_ym),
        )

    today_date = today()
    selected = parse_date(request.args.get("date"))
    if selected is None or selected > today_date:
        selected = today_date
    date_iso = selected.isoformat()
    all_rows = get_effective_attendance(db, date_iso)
    summary = summarize_attendance(all_rows)
    status_filter = request.args.get("status", "all")
    if status_filter not in FILTERABLE and status_filter != "all":
        status_filter = "all"
    rows = all_rows if status_filter == "all" else [r for r in all_rows if r["status"] == status_filter]
    employees = db.execute(
        """SELECT id, first_name, last_name, emp_code FROM employees
           WHERE status IN ('active', 'probation') ORDER BY first_name COLLATE NOCASE"""
    ).fetchall()
    delta_label = "Today" if selected == today_date else (
        "Yesterday" if selected == today_date - timedelta(days=1) else datefmt(selected, "weekday")
    )
    return render_template(
        "attendance/admin.html",
        active_nav="attendance",
        rows=rows,
        all_count=len(all_rows),
        summary=summary,
        status_filter=status_filter,
        filterable=FILTERABLE,
        labels=ATTENDANCE_LABELS,
        selected_iso=date_iso,
        selected_label=datefmt(selected, "weekday"),
        selected_short=datefmt(selected, "medium"),
        delta_label=delta_label,
        prev_iso=(selected - timedelta(days=1)).isoformat(),
        next_iso=(selected + timedelta(days=1)).isoformat(),
        is_today=selected == today_date,
        employees=employees,
    )


@bp.post("/clock-in")
@login_required
def clock_in_route():
    if g.user["employee_id"] is None:
        abort(403)
    mode = request.form.get("mode", "office")
    if mode not in ("office", "remote"):
        mode = "office"
    ok, message = clock_in(get_db(), g.user["employee_id"], mode)
    flash(message, "success" if ok else "error")
    return redirect(safe_next(request.form.get("next"), url_for("attendance.index")))


@bp.post("/clock-out")
@login_required
def clock_out_route():
    if g.user["employee_id"] is None:
        abort(403)
    ok, message = clock_out(get_db(), g.user["employee_id"])
    flash(message, "success" if ok else "error")
    return redirect(safe_next(request.form.get("next"), url_for("attendance.index")))


@bp.post("/update")
@admin_required
def update():
    db = get_db()
    employee_raw = request.form.get("employee_id", "")
    work_date = request.form.get("work_date", "")
    status = request.form.get("status", "")
    check_in_val = request.form.get("check_in", "")
    check_out_val = request.form.get("check_out", "")
    notes = request.form.get("notes", "")
    if not employee_raw.isdigit() or parse_date(work_date) is None:
        flash("Please choose an employee and a valid date.", "error")
        return redirect(url_for("attendance.index"))
    ok, message = update_attendance_admin(
        db, int(employee_raw), work_date, status, check_in_val, check_out_val, notes, g.user["employee_id"]
    )
    flash(message, "success" if ok else "error")
    return redirect(url_for("attendance.index", date=work_date))


@bp.get("/export")
@admin_required
def export():
    db = get_db()
    selected = parse_date(request.args.get("date")) or today()
    if selected > today():
        selected = today()
    date_iso = selected.isoformat()
    headers = ["Date", "Employee ID", "Employee", "Department", "Status", "Check In", "Check Out", "Hours", "Notes"]
    data = []
    for row in get_effective_attendance(db, date_iso):
        note = row.get("notes") or row.get("derived_leave_type") or ""
        data.append([
            date_iso, row["emp_code"], row["full_name"], row["department_name"] or "",
            ATTENDANCE_LABELS.get(row["status"], row["status"]), row["check_in"] or "",
            row["check_out"] or "", f"{row['hours']:.2f}" if row["hours"] is not None else "", note,
        ])
    return csv_response(f"attendance-{date_iso}.csv", headers, data)
