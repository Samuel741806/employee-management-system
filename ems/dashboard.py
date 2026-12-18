"""Dashboard and announcement routes."""
from __future__ import annotations

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import get_db
from .security import admin_required, login_required
from .services import (
    ANNOUNCEMENT_CATEGORIES,
    create_announcement,
    delete_announcement,
    get_admin_dashboard,
    get_employee_dashboard,
    get_greeting,
)
from .utils import datefmt, safe_next, today

bp = Blueprint("dashboard", __name__)


@bp.get("/")
def home():
    if g.get("user") is None:
        return redirect(url_for("auth.login"))
    return redirect(url_for("dashboard.index"))


@bp.get("/dashboard")
@login_required
def index():
    db = get_db()
    greeting = get_greeting()
    today_date = today()
    common = {
        "greeting": greeting,
        "today_label": datefmt(today_date, "weekday"),
        "today_short": datefmt(today_date, "medium"),
        "active_nav": "dashboard",
    }
    if g.user["role"] == "admin":
        data = get_admin_dashboard(db)
        return render_template("dashboard_admin.html", **common, **data)
    if g.user["employee_id"] is None:
        abort(403)
    data = get_employee_dashboard(db, g.user["employee_id"])
    if data is None:
        abort(404)
    return render_template("dashboard_employee.html", **common, **data)


@bp.post("/announcements")
@admin_required
def announcements_create():
    title = request.form.get("title", "")
    body = request.form.get("body", "")
    category = request.form.get("category", "Update")
    pinned = request.form.get("pinned") == "1"
    ok, message = create_announcement(get_db(), g.user["employee_id"], title, body, category, pinned)
    flash(message, "success" if ok else "error")
    return redirect(safe_next(request.form.get("next"), url_for("dashboard.index")))


@bp.post("/announcements/<int:announcement_id>/delete")
@admin_required
def announcements_delete(announcement_id):
    ok, message = delete_announcement(get_db(), announcement_id, g.user["employee_id"])
    flash(message, "success" if ok else "error")
    return redirect(url_for("dashboard.index"))
