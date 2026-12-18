"""Employee directory, profiles and admin CRUD."""
from __future__ import annotations

import math
import re
from datetime import date, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from werkzeug.security import generate_password_hash

from .db import get_db
from .security import admin_required, login_required
from .seed import DEFAULT_EMPLOYEE_PASSWORD
from .services import (
    ATTENDANCE_LABELS,
    ensure_leave_balances,
    get_employee,
    get_leave_balances,
    get_leave_requests,
    list_departments,
    log_activity,
    next_emp_code,
    serialize_employee,
)
from .utils import (
    csv_response,
    datefmt,
    format_hours,
    hours_between,
    parse_date,
    today,
)

bp = Blueprint("employees", __name__, url_prefix="/employees")

PER_PAGE = 9
EMPLOYMENT_TYPES = ["Full-time", "Part-time", "Contract", "Intern"]
WORK_MODES = ["On-site", "Hybrid", "Remote"]
STATUSES = ["active", "probation", "inactive"]
STATUS_LABELS = {"active": "Active", "probation": "Probation", "inactive": "Inactive"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _tenure_label(join_value, end_value=None):
    start = parse_date(join_value)
    if start is None:
        return "—"
    end = parse_date(end_value) or today()
    if end < start:
        return "—"
    months = (end.year - start.year) * 12 + (end.month - start.month)
    if end.day < start.day:
        months -= 1
    months = max(months, 0)
    years, rem = divmod(months, 12)
    parts = []
    if years:
        parts.append(f"{years} yr{'s' if years != 1 else ''}")
    if rem or not years:
        parts.append(f"{rem} mo{'s' if rem != 1 else ''}")
    return " ".join(parts)


def _empty_form():
    return {
        "first_name": "", "last_name": "", "email": "", "phone": "", "date_of_birth": "",
        "address": "", "department_id": "", "designation": "", "manager_id": "",
        "employment_type": "Full-time", "work_mode": "On-site", "status": "active",
        "join_date": today().isoformat(), "exit_date": "", "annual_ctc": "",
        "location": "", "bio": "", "emergency_name": "", "emergency_phone": "",
        "give_admin": False,
    }


def _form_from_employee(emp):
    return {
        "first_name": emp["first_name"],
        "last_name": emp["last_name"],
        "email": emp["email"],
        "phone": emp["phone"] or "",
        "date_of_birth": emp["date_of_birth"] or "",
        "address": emp["address"] or "",
        "department_id": str(emp["department_id"] or ""),
        "designation": emp["designation"],
        "manager_id": str(emp["manager_id"] or ""),
        "employment_type": emp["employment_type"],
        "work_mode": emp["work_mode"],
        "status": emp["status"],
        "join_date": emp["join_date"],
        "exit_date": emp["exit_date"] or "",
        "annual_ctc": f"{emp['annual_ctc']:.0f}",
        "location": emp["location"] or "",
        "bio": emp["bio"] or "",
        "emergency_name": emp["emergency_name"] or "",
        "emergency_phone": emp["emergency_phone"] or "",
        "give_admin": emp["login_role"] == "admin",
    }


def _form_from_request():
    return {
        "first_name": request.form.get("first_name", "").strip(),
        "last_name": request.form.get("last_name", "").strip(),
        "email": request.form.get("email", "").strip().lower(),
        "phone": request.form.get("phone", "").strip(),
        "date_of_birth": request.form.get("date_of_birth", "").strip(),
        "address": request.form.get("address", "").strip(),
        "department_id": request.form.get("department_id", "").strip(),
        "designation": request.form.get("designation", "").strip(),
        "manager_id": request.form.get("manager_id", "").strip(),
        "employment_type": request.form.get("employment_type", "Full-time"),
        "work_mode": request.form.get("work_mode", "On-site"),
        "status": request.form.get("status", "active"),
        "join_date": request.form.get("join_date", "").strip(),
        "exit_date": request.form.get("exit_date", "").strip(),
        "annual_ctc": request.form.get("annual_ctc", "").strip(),
        "location": request.form.get("location", "").strip(),
        "bio": request.form.get("bio", "").strip(),
        "emergency_name": request.form.get("emergency_name", "").strip(),
        "emergency_phone": request.form.get("emergency_phone", "").strip(),
        "give_admin": request.form.get("give_admin") == "1",
    }


def _validate_form(db, form, existing=None):
    errors = []
    employee_id = existing["id"] if existing else None

    if not form["first_name"] or len(form["first_name"]) > 60:
        errors.append("First name is required (up to 60 characters).")
    if not form["last_name"] or len(form["last_name"]) > 60:
        errors.append("Last name is required (up to 60 characters).")
    if not EMAIL_RE.match(form["email"]) or len(form["email"]) > 120:
        errors.append("Enter a valid work email address.")
    else:
        clash = db.execute(
            "SELECT id FROM employees WHERE email = ? COLLATE NOCASE AND id != COALESCE(?, -1)",
            (form["email"], employee_id),
        ).fetchone()
        if clash:
            errors.append("Another employee already uses that work email.")
        linked_user_id = None
        if existing is not None:
            row = db.execute("SELECT id FROM users WHERE employee_id = ?", (existing["id"],)).fetchone()
            linked_user_id = row["id"] if row else None
        user_clash = db.execute(
            "SELECT id FROM users WHERE email = ? COLLATE NOCASE AND id != COALESCE(?, -1)",
            (form["email"], linked_user_id),
        ).fetchone()
        if user_clash:
            errors.append("That email is already tied to another login account.")
    if form["phone"] and len(form["phone"]) > 30:
        errors.append("Phone number is too long.")
    if form["date_of_birth"]:
        dob = parse_date(form["date_of_birth"])
        if dob is None or dob >= today() or dob.year < 1940:
            errors.append("Date of birth must be a valid past date.")
    try:
        dept_id = int(form["department_id"])
        if db.execute("SELECT 1 FROM departments WHERE id = ?", (dept_id,)).fetchone() is None:
            raise ValueError
    except (ValueError, TypeError):
        errors.append("Choose a department.")
    if not form["designation"] or len(form["designation"]) > 100:
        errors.append("Job title is required (up to 100 characters).")
    if form["manager_id"]:
        try:
            manager_id = int(form["manager_id"])
            if employee_id is not None and manager_id == employee_id:
                errors.append("An employee can't be their own manager.")
            elif db.execute(
                "SELECT 1 FROM employees WHERE id = ? AND status IN ('active', 'probation')", (manager_id,)
            ).fetchone() is None:
                errors.append("Choose a valid manager.")
        except (ValueError, TypeError):
            errors.append("Choose a valid manager.")
    if form["employment_type"] not in EMPLOYMENT_TYPES:
        errors.append("Choose a valid employment type.")
    if form["work_mode"] not in WORK_MODES:
        errors.append("Choose a valid work mode.")
    if form["status"] not in STATUSES:
        errors.append("Choose a valid employee status.")
    if existing is None and form["status"] == "inactive":
        errors.append("New employees should start as Active or Probation.")
    join = parse_date(form["join_date"])
    if join is None:
        errors.append("Join date is required.")
    elif join > today() + timedelta(days=180):
        errors.append("Join date can't be more than six months in the future.")
    elif join < date(1950, 1, 1):
        errors.append("Enter a realistic join date.")
    exit_d = parse_date(form["exit_date"]) if form["exit_date"] else None
    if form["exit_date"] and exit_d is None:
        errors.append("Exit date must be a valid date.")
    elif exit_d is not None:
        if exit_d > today():
            errors.append("Exit date can't be in the future.")
        if join is not None and exit_d < join:
            errors.append("Exit date can't be earlier than the join date.")
    elif form["status"] == "inactive":
        form["exit_date"] = today().isoformat()
    raw_ctc = re.sub(r"[₹,\s]", "", form["annual_ctc"] or "0")
    try:
        ctc = float(raw_ctc or 0)
        if ctc < 0 or ctc > 1_000_000_000:
            raise ValueError
    except ValueError:
        errors.append("Annual CTC must be a valid non-negative number.")
    if len(form["bio"]) > 600:
        errors.append("Keep the bio under 600 characters.")
    if len(form["address"]) > 250:
        errors.append("Keep the address under 250 characters.")
    if len(form["location"]) > 80:
        errors.append("Keep the location under 80 characters.")
    return errors


def _form_payload(form):
    raw_ctc = re.sub(r"[₹,\s]", "", form["annual_ctc"] or "0")
    return {
        "first_name": form["first_name"],
        "last_name": form["last_name"],
        "email": form["email"],
        "phone": form["phone"] or None,
        "date_of_birth": form["date_of_birth"] or None,
        "address": form["address"] or None,
        "department_id": int(form["department_id"]),
        "designation": form["designation"],
        "manager_id": int(form["manager_id"]) if form["manager_id"] else None,
        "employment_type": form["employment_type"],
        "work_mode": form["work_mode"],
        "status": form["status"],
        "join_date": form["join_date"],
        "exit_date": (form["exit_date"] or None) if form["status"] == "inactive" else None,
        "annual_ctc": float(raw_ctc or 0),
        "location": form["location"] or None,
        "bio": form["bio"] or None,
        "emergency_name": form["emergency_name"] or None,
        "emergency_phone": form["emergency_phone"] or None,
    }


def _form_context(db, form, errors, mode, employee=None):
    departments = db.execute("SELECT id, name FROM departments ORDER BY name COLLATE NOCASE").fetchall()
    managers = db.execute(
        """SELECT id, first_name, last_name, designation FROM employees
           WHERE status IN ('active', 'probation') ORDER BY first_name COLLATE NOCASE"""
    ).fetchall()
    return {
        "form": form,
        "errors": errors,
        "mode": mode,
        "employee": employee,
        "departments": departments,
        "managers": managers,
        "employment_types": EMPLOYMENT_TYPES,
        "work_modes": WORK_MODES,
        "statuses": STATUSES,
        "status_labels": STATUS_LABELS,
        "today_iso": today().isoformat(),
        "next_code": next_emp_code(db),
        "active_nav": "employees",
    }


# ---------------------------------------------------------------------------
# Directory
# ---------------------------------------------------------------------------


@bp.get("")
@login_required
def index():
    db = get_db()
    q = request.args.get("q", "").strip()[:80]
    dept_raw = request.args.get("department", "").strip()
    dept_filter = int(dept_raw) if dept_raw.isdigit() else None
    status_filter = request.args.get("status", "").strip()
    if status_filter not in STATUSES:
        status_filter = ""

    where = []
    params = []
    if q:
        like = f"%{q}%"
        where.append(
            """((e.first_name || ' ' || e.last_name) LIKE ? COLLATE NOCASE
                OR e.email LIKE ? COLLATE NOCASE OR e.emp_code LIKE ? COLLATE NOCASE
                OR e.designation LIKE ? COLLATE NOCASE OR e.phone LIKE ? COLLATE NOCASE
                OR e.location LIKE ? COLLATE NOCASE)"""
        )
        params.extend([like] * 6)
    if dept_filter:
        where.append("e.department_id = ?")
        params.append(dept_filter)
    if status_filter:
        where.append("e.status = ?")
        params.append(status_filter)
    where_sql = ("WHERE " + " AND ".join(where)) if where else ""

    total = db.execute(f"SELECT COUNT(*) FROM employees e {where_sql}", params).fetchone()[0]
    total_pages = max(1, math.ceil(total / PER_PAGE))
    try:
        page = int(request.args.get("page", 1))
    except (ValueError, TypeError):
        page = 1
    page = min(max(page, 1), total_pages)
    offset = (page - 1) * PER_PAGE

    rows = db.execute(
        f"""SELECT e.*, d.name AS department_name, d.color AS department_color,
                   m.first_name || ' ' || m.last_name AS manager_name,
                   u.role AS login_role
            FROM employees e
            LEFT JOIN departments d ON d.id = e.department_id
            LEFT JOIN employees m ON m.id = e.manager_id
            LEFT JOIN users u ON u.employee_id = e.id
            {where_sql}
            ORDER BY CASE e.status WHEN 'active' THEN 0 WHEN 'probation' THEN 1 ELSE 2 END,
                     e.first_name COLLATE NOCASE, e.last_name COLLATE NOCASE
            LIMIT ? OFFSET ?""",
        params + [PER_PAGE, offset],
    ).fetchall()
    people = []
    for row in rows:
        item = serialize_employee(row)
        item["joined_label"] = datefmt(row["join_date"], "medium")
        people.append(item)

    status_counts = {"all": 0, "active": 0, "probation": 0, "inactive": 0}
    for row in db.execute("SELECT status, COUNT(*) AS cnt FROM employees GROUP BY status").fetchall():
        if row["status"] in status_counts:
            status_counts[row["status"]] = row["cnt"]
        status_counts["all"] += row["cnt"]

    departments = list_departments(db, with_stats=False)
    active_dept = next((d for d in departments if d["id"] == dept_filter), None)

    page_numbers = list(range(max(1, page - 2), min(total_pages, page + 2) + 1))
    pagination = {
        "page": page,
        "total_pages": total_pages,
        "total": total,
        "start": offset + 1 if total else 0,
        "end": min(offset + PER_PAGE, total),
        "has_prev": page > 1,
        "has_next": page < total_pages,
        "pages": page_numbers,
    }
    return render_template(
        "employees/list.html",
        active_nav="employees",
        people=people,
        q=q,
        dept_filter=dept_filter,
        status_filter=status_filter,
        departments=departments,
        active_dept=active_dept,
        status_counts=status_counts,
        pagination=pagination,
    )


# ---------------------------------------------------------------------------
# Create / edit
# ---------------------------------------------------------------------------


@bp.route("/new", methods=["GET", "POST"])
@admin_required
def new():
    db = get_db()
    if request.method == "POST":
        form = _form_from_request()
        errors = _validate_form(db, form)
        if errors:
            return render_template(
                "employees/form.html", **_form_context(db, form, errors, "new")
            ), 422
        payload = _form_payload(form)
        emp_code = next_emp_code(db)
        cursor = db.execute(
            """INSERT INTO employees (emp_code, first_name, last_name, email, phone, date_of_birth, address,
                                      department_id, designation, manager_id, employment_type, work_mode, status,
                                      join_date, exit_date, annual_ctc, location, bio, emergency_name, emergency_phone)
               VALUES (:emp_code, :first_name, :last_name, :email, :phone, :date_of_birth, :address,
                       :department_id, :designation, :manager_id, :employment_type, :work_mode, :status,
                       :join_date, :exit_date, :annual_ctc, :location, :bio, :emergency_name, :emergency_phone)""",
            {"emp_code": emp_code, **payload},
        )
        employee_id = cursor.lastrowid
        role = "admin" if form["give_admin"] else "employee"
        db.execute(
            "INSERT INTO users (email, password_hash, role, employee_id) VALUES (?, ?, ?, ?)",
            (
                form["email"],
                generate_password_hash(DEFAULT_EMPLOYEE_PASSWORD),
                role,
                employee_id,
            ),
        )
        ensure_leave_balances(db, employee_id, today().year)
        log_activity(
            db, g.user["employee_id"], "employee",
            f"{payload['first_name']} {payload['last_name']} joined as {payload['designation']}",
        )
        db.commit()
        extra = " with HR admin access" if form["give_admin"] else ""
        flash(
            f"{payload['first_name']} {payload['last_name']} was added as {emp_code}{extra}. "
            f"Their login is {form['email']} with temporary password {DEFAULT_EMPLOYEE_PASSWORD}.",
            "success",
        )
        return redirect(url_for("employees.profile", employee_id=employee_id))
    form = _empty_form()
    requested_dept = request.args.get("department", "")
    if requested_dept.isdigit():
        form["department_id"] = requested_dept
    return render_template("employees/form.html", **_form_context(db, form, [], "new"))


@bp.route("/<int:employee_id>/edit", methods=["GET", "POST"])
@admin_required
def edit(employee_id):
    db = get_db()
    existing = get_employee(db, employee_id)
    if existing is None:
        abort(404)
    if request.method == "POST":
        form = _form_from_request()
        errors = _validate_form(db, form, existing=existing)
        is_self = g.user["employee_id"] == employee_id
        if is_self and form["status"] == "inactive":
            errors.append("You can't deactivate your own employee profile.")
        if is_self and not form["give_admin"]:
            errors.append("You can't remove your own HR admin access.")
        if errors:
            return render_template(
                "employees/form.html", **_form_context(db, form, errors, "edit", existing)
            ), 422
        payload = _form_payload(form)
        db.execute(
            """UPDATE employees SET first_name = :first_name, last_name = :last_name, email = :email,
                      phone = :phone, date_of_birth = :date_of_birth, address = :address,
                      department_id = :department_id, designation = :designation, manager_id = :manager_id,
                      employment_type = :employment_type, work_mode = :work_mode, status = :status,
                      join_date = :join_date, exit_date = :exit_date, annual_ctc = :annual_ctc,
                      location = :location, bio = :bio, emergency_name = :emergency_name,
                      emergency_phone = :emergency_phone
               WHERE id = :id""",
            {**payload, "id": employee_id},
        )
        role = "admin" if form["give_admin"] else "employee"
        linked = db.execute("SELECT * FROM users WHERE employee_id = ?", (employee_id,)).fetchone()
        if linked is not None:
            db.execute("UPDATE users SET email = ?, role = ? WHERE id = ?", (form["email"], role, linked["id"]))
        elif payload["status"] != "inactive":
            db.execute(
                "INSERT INTO users (email, password_hash, role, employee_id) VALUES (?, ?, ?, ?)",
                (form["email"], generate_password_hash(DEFAULT_EMPLOYEE_PASSWORD), role, employee_id),
            )
        ensure_leave_balances(db, employee_id, today().year)
        log_activity(
            db, g.user["employee_id"], "employee",
            f"Profile updated for {payload['first_name']} {payload['last_name']} ({existing['emp_code']})",
        )
        db.commit()
        flash(f"{payload['first_name']} {payload['last_name']}'s profile has been updated.", "success")
        return redirect(url_for("employees.profile", employee_id=employee_id))
    form = _form_from_employee(existing)
    return render_template("employees/form.html", **_form_context(db, form, [], "edit", existing))


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------


@bp.get("/<int:employee_id>")
@login_required
def profile(employee_id):
    db = get_db()
    emp = get_employee(db, employee_id)
    if emp is None:
        abort(404)
    is_admin = g.user["role"] == "admin"
    is_self = g.user["employee_id"] == employee_id
    private = is_admin or is_self
    employee = serialize_employee(emp)
    employee["joined_long"] = datefmt(emp["join_date"], "long")
    employee["birthday_label"] = datefmt(emp["date_of_birth"], "long") if emp["date_of_birth"] else None
    employee["tenure_label"] = _tenure_label(emp["join_date"], emp["exit_date"])
    employee["monthly_gross"] = round((emp["annual_ctc"] or 0) / 12.0, 2)
    employee["is_admin_login"] = emp["login_role"] == "admin"

    balances = []
    balance_totals = None
    recent_attendance = []
    recent_leaves = []
    if private:
        balances = get_leave_balances(db, employee_id)
        paid = [b for b in balances if b["paid"]]
        balance_totals = {
            "remaining": round(sum(b["remaining"] for b in paid), 1),
            "allocated": round(sum(b["allocated"] for b in paid), 1),
            "used": round(sum(b["used"] for b in paid), 1),
        }
        att_rows = db.execute(
            """SELECT * FROM attendance WHERE employee_id = ? ORDER BY work_date DESC LIMIT 6""",
            (employee_id,),
        ).fetchall()
        for row in att_rows:
            h = hours_between(row["check_in"], row["check_out"])
            d = parse_date(row["work_date"])
            recent_attendance.append({
                **dict(row),
                "date_obj": d,
                "date_label": datefmt(d, "medium"),
                "weekday": d.strftime("%a") if d else "",
                "status_label": ATTENDANCE_LABELS.get(row["status"], row["status"]),
                "check_in_label": row["check_in"] or "—",
                "check_out_label": row["check_out"] or "—",
                "hours_label": format_hours(h) if h is not None else "—",
            })
        recent_leaves = get_leave_requests(db, employee_id=employee_id, limit=5)

    return render_template(
        "employees/profile.html",
        active_nav="employees" if is_admin else ("profile" if is_self else "employees"),
        employee=employee,
        private=private,
        is_admin=is_admin,
        is_self=is_self,
        balances=balances,
        balance_totals=balance_totals,
        recent_attendance=recent_attendance,
        recent_leaves=recent_leaves,
    )


# ---------------------------------------------------------------------------
# CSV export
# ---------------------------------------------------------------------------


@bp.get("/export")
@admin_required
def export():
    db = get_db()
    rows = db.execute(
        """SELECT e.*, d.name AS department_name, m.first_name || ' ' || m.last_name AS manager_name
           FROM employees e
           LEFT JOIN departments d ON d.id = e.department_id
           LEFT JOIN employees m ON m.id = e.manager_id
           ORDER BY e.emp_code"""
    ).fetchall()
    headers = [
        "Employee ID", "First Name", "Last Name", "Work Email", "Phone", "Department", "Job Title",
        "Manager", "Employment Type", "Work Mode", "Status", "Join Date", "Exit Date",
        "Annual CTC (INR)", "Location", "Date of Birth",
    ]
    data = []
    for r in rows:
        data.append([
            r["emp_code"], r["first_name"], r["last_name"], r["email"], r["phone"] or "",
            r["department_name"] or "", r["designation"], r["manager_name"] or "", r["employment_type"],
            r["work_mode"], STATUS_LABELS.get(r["status"], r["status"]), r["join_date"],
            r["exit_date"] or "", f"{r['annual_ctc']:.0f}", r["location"] or "", r["date_of_birth"] or "",
        ])
    return csv_response(f"peopledesk-employees-{today().isoformat()}.csv", headers, data)
