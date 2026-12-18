"""Authentication routes and session loading."""
from __future__ import annotations

import secrets

from flask import Blueprint, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .db import get_db
from .security import get_csrf_token, login_required, rotate_csrf_token
from .utils import password_problem, safe_next

bp = Blueprint("auth", __name__)


@bp.before_app_request
def load_logged_in_user():
    user_id = session.get("user_id")
    if user_id is None:
        g.user = None
        return
    row = get_db().execute(
        """SELECT u.id, u.email, u.role, u.employee_id, u.created_at,
                  e.first_name, e.last_name, e.emp_code, e.designation, e.status AS employee_status,
                  e.email AS work_email, d.name AS department_name, d.color AS department_color
           FROM users u
           LEFT JOIN employees e ON e.id = u.employee_id
           LEFT JOIN departments d ON d.id = e.department_id
           WHERE u.id = ?""",
        (user_id,),
    ).fetchone()
    if row is None or (row["employee_id"] is not None and row["employee_status"] == "inactive"):
        session.clear()
        g.user = None
        return
    g.user = row


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.get("user") is not None:
        return redirect(url_for("dashboard.index"))
    next_url = request.values.get("next", "")
    email_value = ""
    if request.method == "POST":
        email_value = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        db = get_db()
        user = db.execute(
            """SELECT u.*, e.status AS employee_status, e.first_name, e.last_name
               FROM users u LEFT JOIN employees e ON e.id = u.employee_id
               WHERE u.email = ?""",
            (email_value,),
        ).fetchone()
        if user is None or not check_password_hash(user["password_hash"], password):
            flash("That email and password combination doesn't match our records.", "error")
            return render_template("login.html", email=email_value, next_url=next_url), 401
        if user["employee_id"] is not None and user["employee_status"] == "inactive":
            flash("This account is no longer active. Please reach out to the People team.", "error")
            return render_template("login.html", email=email_value, next_url=next_url), 403
        session.clear()
        session["user_id"] = user["id"]
        rotate_csrf_token()
        session.permanent = True
        first_name = user["first_name"] or "there"
        flash(f"Welcome back, {first_name}!", "success")
        return redirect(safe_next(next_url, url_for("dashboard.index")))
    return render_template("login.html", email=email_value, next_url=next_url)


@bp.post("/logout")
@login_required
def logout():
    session.clear()
    flash("You've been signed out securely.", "info")
    return redirect(url_for("auth.login"))


@bp.route("/account", methods=["GET", "POST"])
@login_required
def account():
    db = get_db()
    if request.method == "POST":
        current_password = request.form.get("current_password", "")
        new_password = request.form.get("new_password", "")
        confirm_password = request.form.get("confirm_password", "")
        user = db.execute("SELECT * FROM users WHERE id = ?", (g.user["id"],)).fetchone()
        if not check_password_hash(user["password_hash"], current_password):
            flash("Your current password is incorrect.", "error")
        else:
            problem = password_problem(new_password, confirm_password)
            if problem:
                flash(problem, "error")
            elif check_password_hash(user["password_hash"], new_password):
                flash("Please choose a password you haven't used here before.", "error")
            else:
                db.execute(
                    "UPDATE users SET password_hash = ? WHERE id = ?",
                    (generate_password_hash(new_password), g.user["id"]),
                )
                db.commit()
                rotate_csrf_token()
                flash("Your password has been updated.", "success")
                return redirect(url_for("auth.account"))
    employee = None
    if g.user["employee_id"] is not None:
        employee = db.execute(
            """SELECT e.*, d.name AS department_name, d.color AS department_color
               FROM employees e LEFT JOIN departments d ON d.id = e.department_id WHERE e.id = ?""",
            (g.user["employee_id"],),
        ).fetchone()
    return render_template("account.html", active_nav="account", employee=employee)
