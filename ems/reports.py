"""Workforce reports and CSV exports for HR admins."""
from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, url_for

from .db import get_db
from .security import admin_required
from .services import (
    ATTENDANCE_LABELS,
    get_leave_requests,
    get_payroll_run,
    get_payroll_runs,
    get_payslips_for_run,
    get_reports_data,
)
from .utils import csv_response, datefmt, hours_between, month_bounds, today, valid_month

bp = Blueprint("reports", __name__, url_prefix="/reports")


@bp.get("")
@admin_required
def index():
    db = get_db()
    data = get_reports_data(db)
    runs = get_payroll_runs(db)
    return render_template(
        "reports/index.html",
        active_nav="reports",
        runs=runs,
        **data,
    )


@bp.get("/export/employees.csv")
@admin_required
def export_employees():
    db = get_db()
    rows = db.execute(
        """SELECT e.*, d.name AS department_name, m.first_name || ' ' || m.last_name AS manager_name
           FROM employees e
           LEFT JOIN departments d ON d.id = e.department_id
           LEFT JOIN employees m ON m.id = e.manager_id
           ORDER BY e.emp_code"""
    ).fetchall()
    headers = [
        "Employee ID", "Name", "Work Email", "Phone", "Department", "Job Title", "Manager",
        "Employment Type", "Work Mode", "Status", "Join Date", "Exit Date", "Annual CTC (INR)", "Location",
    ]
    data = []
    for r in rows:
        data.append([
            r["emp_code"], f"{r['first_name']} {r['last_name']}", r["email"], r["phone"] or "",
            r["department_name"] or "", r["designation"], r["manager_name"] or "", r["employment_type"],
            r["work_mode"], r["status"].title(), r["join_date"], r["exit_date"] or "",
            f"{r['annual_ctc']:.0f}", r["location"] or "",
        ])
    return csv_response(f"employees-{today().isoformat()}.csv", headers, data)


@bp.get("/export/attendance.csv")
@admin_required
def export_attendance():
    db = get_db()
    ym = valid_month(request.args.get("month"))
    start, end = month_bounds(ym)
    rows = db.execute(
        """SELECT a.*, e.emp_code, e.first_name, e.last_name, d.name AS department_name
           FROM attendance a
           JOIN employees e ON e.id = a.employee_id
           LEFT JOIN departments d ON d.id = e.department_id
           WHERE a.work_date >= ? AND a.work_date <= ?
           ORDER BY a.work_date DESC, e.first_name COLLATE NOCASE""",
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    headers = ["Date", "Employee ID", "Employee", "Department", "Status", "Check In", "Check Out", "Hours", "Notes"]
    data = []
    for r in rows:
        hours = hours_between(r["check_in"], r["check_out"])
        data.append([
            r["work_date"], r["emp_code"], f"{r['first_name']} {r['last_name']}", r["department_name"] or "",
            ATTENDANCE_LABELS.get(r["status"], r["status"]), r["check_in"] or "", r["check_out"] or "",
            f"{hours:.2f}" if hours is not None else "", r["notes"] or "",
        ])
    return csv_response(f"attendance-{ym}.csv", headers, data)


@bp.get("/export/leave.csv")
@admin_required
def export_leave():
    db = get_db()
    requests = get_leave_requests(db)
    headers = [
        "Request ID", "Employee ID", "Employee", "Department", "Leave Type", "Start Date", "End Date",
        "Working Days", "Reason", "Status", "Reviewed By", "Reviewed At", "Created At",
    ]
    data = []
    for r in requests:
        data.append([
            r["id"], r["emp_code"], r["full_name"], r["department_name"] or "", r["leave_type_name"],
            r["start_date"], r["end_date"], f"{r['days']:g}", r["reason"], r["status"],
            r["reviewer_name"] or "", r["reviewed_at"] or "", r["created_at"],
        ])
    return csv_response(f"leave-requests-{today().isoformat()}.csv", headers, data)


@bp.get("/export/payroll.csv")
@admin_required
def export_payroll():
    db = get_db()
    run_id = request.args.get("run", "").strip()
    run = None
    if run_id.isdigit():
        run = get_payroll_run(db, int(run_id))
    if run is None:
        runs = get_payroll_runs(db)
        if not runs:
            flash("There are no payroll runs to export yet. Run payroll first.", "error")
            return redirect(url_for("reports.index"))
        run = get_payroll_run(db, runs[0]["id"])
    headers = [
        "Month", "Employee ID", "Employee", "Department", "Basic", "HRA", "Allowances", "Gross",
        "PF", "TDS", "Professional Tax", "Leave Deduction", "Other Deductions", "Total Deductions",
        "Net Pay", "Unpaid Leave Days", "Run Status",
    ]
    data = []
    for slip in get_payslips_for_run(db, run["id"]):
        deductions = (
            slip["pf"] + slip["tax"] + slip["professional_tax"] + slip["leave_deduction"] + slip["other_deductions"]
        )
        data.append([
            run["month"], slip["emp_code"], slip["full_name"], slip["department_name"] or "",
            f"{slip['basic']:.2f}", f"{slip['hra']:.2f}", f"{slip['allowances']:.2f}", f"{slip['gross']:.2f}",
            f"{slip['pf']:.2f}", f"{slip['tax']:.2f}", f"{slip['professional_tax']:.2f}",
            f"{slip['leave_deduction']:.2f}", f"{slip['other_deductions']:.2f}", f"{deductions:.2f}",
            f"{slip['net_pay']:.2f}", f"{slip['unpaid_leave_days']:g}", run["status"],
        ])
    return csv_response(f"payroll-{run['month']}.csv", headers, data)
