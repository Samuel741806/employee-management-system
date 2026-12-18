"""Department management for HR admins."""
from __future__ import annotations

import re

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .db import get_db
from .security import admin_required
from .services import get_department_members, list_departments, log_activity
from .utils import inr

bp = Blueprint("departments", __name__, url_prefix="/departments")

PALETTE = [
    "#4A68D8", "#E07A5F", "#2A9D8F", "#E8A33D", "#8A6FD1",
    "#3D8B6E", "#D9608A", "#2F7FBF", "#B56A3D", "#6B7280",
]
HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


@bp.get("")
@admin_required
def index():
    db = get_db()
    departments = list_departments(db)
    for dept in departments:
        members = get_department_members(db, dept["id"], limit=5)
        for m in members:
            m["full_name"] = f"{m['first_name']} {m['last_name']}"
        dept["members"] = members
    heads = db.execute(
        """SELECT id, first_name, last_name, designation FROM employees
           WHERE status IN ('active', 'probation') ORDER BY first_name COLLATE NOCASE"""
    ).fetchall()
    total_headcount = sum(d["member_count"] for d in departments)
    largest = max(departments, key=lambda d: d["member_count"], default=None)
    total_payroll = sum(d["annual_payroll"] for d in departments)
    return render_template(
        "departments/index.html",
        active_nav="departments",
        departments=departments,
        heads=heads,
        palette=PALETTE,
        total_headcount=total_headcount,
        largest=largest,
        total_payroll=total_payroll,
    )


@bp.post("/save")
@admin_required
def save():
    db = get_db()
    dept_id = request.form.get("id", "").strip()
    existing = None
    if dept_id:
        if not dept_id.isdigit():
            flash("That department couldn't be found.", "error")
            return redirect(url_for("departments.index"))
        existing = db.execute("SELECT * FROM departments WHERE id = ?", (int(dept_id),)).fetchone()
        if existing is None:
            flash("That department couldn't be found.", "error")
            return redirect(url_for("departments.index"))

    name = request.form.get("name", "").strip()
    code = request.form.get("code", "").strip().upper()
    description = request.form.get("description", "").strip()
    color = request.form.get("color", "").strip().upper()
    head_raw = request.form.get("head_id", "").strip()

    errors = []
    if len(name) < 2 or len(name) > 60:
        errors.append("Department name must be between 2 and 60 characters.")
    else:
        clash = db.execute(
            "SELECT id FROM departments WHERE name = ? COLLATE NOCASE AND id != ?",
            (name, existing["id"] if existing else -1),
        ).fetchone()
        if clash:
            errors.append("A department with that name already exists.")
    if not re.fullmatch(r"[A-Z0-9]{2,6}", code):
        errors.append("Department code should be 2–6 letters or numbers (for example, ENG).")
    if len(description) > 320:
        errors.append("Keep the description under 320 characters.")
    if not HEX_RE.match(color):
        errors.append("Pick a valid accent colour.")
    head_id = None
    if head_raw:
        if not head_raw.isdigit():
            errors.append("Choose a valid department head.")
        else:
            head = db.execute(
                "SELECT id FROM employees WHERE id = ? AND status IN ('active', 'probation')",
                (int(head_raw),),
            ).fetchone()
            if head is None:
                errors.append("Choose an active employee as department head.")
            else:
                head_id = int(head_raw)

    if errors:
        for e in errors:
            flash(e, "error")
        return redirect(url_for("departments.index"))

    if existing is not None:
        db.execute(
            "UPDATE departments SET name = ?, code = ?, description = ?, color = ?, head_id = ? WHERE id = ?",
            (name, code, description or None, color, head_id, existing["id"]),
        )
        log_activity(db, g.user["employee_id"], "department", f"Department updated: {name}")
        message = f"{name} has been updated."
    else:
        db.execute(
            "INSERT INTO departments (name, code, description, color, head_id) VALUES (?, ?, ?, ?, ?)",
            (name, code, description or None, color, head_id),
        )
        log_activity(db, g.user["employee_id"], "department", f"New department created: {name}")
        message = f"{name} has been added as a department."
    db.commit()
    flash(message, "success")
    return redirect(url_for("departments.index"))


@bp.post("/<int:dept_id>/delete")
@admin_required
def delete(dept_id):
    db = get_db()
    dept = db.execute("SELECT * FROM departments WHERE id = ?", (dept_id,)).fetchone()
    if dept is None:
        flash("That department couldn't be found.", "error")
        return redirect(url_for("departments.index"))
    count = db.execute(
        "SELECT COUNT(*) FROM employees WHERE department_id = ?", (dept_id,)
    ).fetchone()[0]
    if count:
        flash(
            f"{dept['name']} still has {count} employee{'s' if count != 1 else ''}. "
            "Move them to another department before deleting it.",
            "error",
        )
        return redirect(url_for("departments.index"))
    db.execute("DELETE FROM departments WHERE id = ?", (dept_id,))
    log_activity(db, g.user["employee_id"], "department", f"Department removed: {dept['name']}")
    db.commit()
    flash(f"{dept['name']} has been removed.", "success")
    return redirect(url_for("departments.index"))
