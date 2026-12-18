"""Payroll processing for admins and payslips for employees."""
from __future__ import annotations

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import get_db
from .security import admin_required, login_required
from .services import (
    create_payroll_run,
    estimate_payroll,
    get_payroll_run,
    get_payroll_runs,
    get_payslip,
    get_payslips_for_employee,
    get_payslips_for_run,
    get_run_for_month,
    mark_payroll_paid,
)
from .utils import csv_response, today

bp = Blueprint("payroll", __name__)


@bp.get("/payroll")
@admin_required
def index():
    db = get_db()
    current_ym = today().strftime("%Y-%m")
    current_run = get_run_for_month(db, current_ym)
    estimate = estimate_payroll(db, current_ym)
    runs = get_payroll_runs(db)
    active_employees = estimate["employee_count"]
    return render_template(
        "payroll/index.html",
        active_nav="payroll",
        current_ym=current_ym,
        current_run=current_run,
        current_run_summary=get_payroll_run(db, current_run["id"]) if current_run else None,
        estimate=estimate,
        runs=runs,
        active_employees=active_employees,
    )


@bp.post("/payroll/run")
@admin_required
def run():
    month = request.form.get("month", "").strip() or today().strftime("%Y-%m")
    ok, message, run_id = create_payroll_run(get_db(), month, g.user["employee_id"])
    flash(message, "success" if ok else "error")
    if ok:
        return redirect(url_for("payroll.run_detail", run_id=run_id))
    return redirect(url_for("payroll.index"))


@bp.get("/payroll/<int:run_id>")
@admin_required
def run_detail(run_id):
    db = get_db()
    run = get_payroll_run(db, run_id)
    if run is None:
        abort(404)
    payslips = get_payslips_for_run(db, run_id)
    return render_template(
        "payroll/run.html",
        active_nav="payroll",
        run=run,
        payslips=payslips,
    )


@bp.post("/payroll/<int:run_id>/pay")
@admin_required
def mark_paid(run_id):
    ok, message = mark_payroll_paid(get_db(), run_id, g.user["employee_id"])
    flash(message, "success" if ok else "error")
    return redirect(url_for("payroll.run_detail", run_id=run_id))


@bp.get("/payroll/<int:run_id>/export")
@admin_required
def export(run_id):
    db = get_db()
    run = get_payroll_run(db, run_id)
    if run is None:
        abort(404)
    headers = [
        "Month", "Employee ID", "Employee", "Department", "Basic", "HRA", "Allowances", "Gross",
        "PF", "TDS", "Professional Tax", "Leave Deduction", "Other Deductions", "Total Deductions",
        "Net Pay", "Unpaid Leave Days", "Status",
    ]
    rows = []
    for slip in get_payslips_for_run(db, run_id):
        total_deductions = (
            slip["pf"] + slip["tax"] + slip["professional_tax"] + slip["leave_deduction"] + slip["other_deductions"]
        )
        rows.append([
            run["month"], slip["emp_code"], slip["full_name"], slip["department_name"] or "",
            f"{slip['basic']:.2f}", f"{slip['hra']:.2f}", f"{slip['allowances']:.2f}", f"{slip['gross']:.2f}",
            f"{slip['pf']:.2f}", f"{slip['tax']:.2f}", f"{slip['professional_tax']:.2f}",
            f"{slip['leave_deduction']:.2f}", f"{slip['other_deductions']:.2f}", f"{total_deductions:.2f}",
            f"{slip['net_pay']:.2f}", f"{slip['unpaid_leave_days']:g}", run["status"],
        ])
    return csv_response(f"payroll-{run['month']}.csv", headers, rows)


@bp.get("/payslips")
@login_required
def payslips():
    if g.user["role"] == "admin":
        return redirect(url_for("payroll.index"))
    if g.user["employee_id"] is None:
        abort(403)
    slips = get_payslips_for_employee(get_db(), g.user["employee_id"])
    return render_template(
        "payroll/payslips.html",
        active_nav="payslips",
        payslips=slips,
        latest=slips[0] if slips else None,
    )


@bp.get("/payslips/<int:payslip_id>")
@login_required
def payslip(payslip_id):
    slip = get_payslip(get_db(), payslip_id)
    if slip is None:
        abort(404)
    is_admin = g.user["role"] == "admin"
    if not is_admin and slip["employee_id"] != g.user["employee_id"]:
        abort(403)
    return render_template(
        "payroll/payslip.html",
        active_nav="payroll" if is_admin else "payslips",
        slip=slip,
        is_admin=is_admin,
    )
