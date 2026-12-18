"""PeopleDesk — an employee management system built with Flask and SQLite."""
from __future__ import annotations

import os
import secrets
import sqlite3
from datetime import timedelta
from pathlib import Path

from flask import Flask, g, render_template, request, url_for

from . import db as db_module
from .db import get_db, init_db, is_database_ready
from .seed import DEMO_ADMIN_EMAIL, DEMO_ADMIN_PASSWORD, DEMO_EMPLOYEE_EMAIL, DEMO_EMPLOYEE_PASSWORD, ensure_demo_attendance, seed_database
from .security import csrf_protect, get_csrf_token
from .services import format_days, get_notifications
from .utils import (
    avatar_tone,
    compact_inr,
    datefmt,
    format_hours,
    format_timestamp,
    inr,
    initials,
    month_label,
    relative_day,
    time12,
    time_ago,
    today,
)


def _load_secret_key(instance_path: str) -> str:
    key_path = Path(instance_path) / "secret_key"
    if key_path.exists():
        value = key_path.read_text(encoding="utf-8").strip()
        if value:
            return value
    key = secrets.token_hex(32)
    try:
        key_path.parent.mkdir(parents=True, exist_ok=True)
        key_path.write_text(key, encoding="utf-8")
    except OSError:
        # Serverless runtimes may have read-only application directories.
        pass
    return key


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=False)
    try:
        Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    except OSError:
        # Vercel and other serverless runtimes mount the application tree read-only.
        pass

    test_config = test_config or {}
    if test_config.get("SECRET_KEY"):
        secret_key = test_config["SECRET_KEY"]
    else:
        secret_key = os.environ.get("PEOPLEDESK_SECRET_KEY") or _load_secret_key(app.instance_path)

    default_db = os.environ.get("PEOPLEDESK_DATABASE") or str(Path(app.instance_path) / "peopledesk.sqlite")
    app.config.from_mapping(
        SECRET_KEY=secret_key,
        DATABASE=test_config.get("DATABASE", default_db),
        DEMO=os.environ.get("PEOPLEDESK_DEMO", "1") != "0",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_NAME="peopledesk_session",
        PERMANENT_SESSION_LIFETIME=timedelta(days=14),
        MAX_CONTENT_LENGTH=2 * 1024 * 1024,
        COMPANY_NAME="Arka Labs",
    )
    if test_config:
        app.config.update(test_config)

    # Make sure the database directory exists and bootstrap the demo workspace.
    db_path = Path(app.config["DATABASE"])
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if not is_database_ready(str(db_path)):
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        init_db(conn)
        seed_database(conn, demo=app.config["DEMO"])
        conn.close()
    elif app.config.get("DEMO", True):
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        ensure_demo_attendance(conn, demo=True)
        conn.close()

    db_module.init_app(app)
    app.before_request(csrf_protect)

    from . import api, attendance, auth, dashboard, departments, employees, leave, payroll, reports

    for blueprint in (
        auth.bp, dashboard.bp, employees.bp, departments.bp, attendance.bp,
        leave.bp, payroll.bp, reports.bp, api.bp,
    ):
        app.register_blueprint(blueprint)

    # Jinja filters & globals -------------------------------------------------
    app.jinja_env.filters.update(
        datefmt=datefmt,
        inr=inr,
        compact_inr=compact_inr,
        initials=initials,
        avatar_tone=avatar_tone,
        time12=time12,
        format_hours=format_hours,
        format_days=format_days,
        month_label=month_label,
        relative_day=relative_day,
        time_ago=time_ago,
        format_timestamp=format_timestamp,
    )
    app.jinja_env.globals.update(
        csrf_token=get_csrf_token,
        avatar_tone=avatar_tone,
        initials=initials,
        current_year=today().year,
        app_name="PeopleDesk",
        company_name=app.config["COMPANY_NAME"],
        demo_admin_email=DEMO_ADMIN_EMAIL,
        demo_admin_password=DEMO_ADMIN_PASSWORD,
        demo_employee_email=DEMO_EMPLOYEE_EMAIL,
        demo_employee_password=DEMO_EMPLOYEE_PASSWORD,
    )

    @app.context_processor
    def inject_layout_context():
        user = g.get("user")
        is_admin = bool(user and user["role"] == "admin")
        nav_sections = []
        if user:
            if is_admin:
                nav_sections = [
                    {
                        "label": "Workspace",
                        "items": [
                            {"key": "dashboard", "label": "Dashboard", "icon": "grid", "url": url_for("dashboard.index")},
                            {"key": "employees", "label": "Employees", "icon": "users", "url": url_for("employees.index")},
                            {"key": "departments", "label": "Departments", "icon": "building", "url": url_for("departments.index")},
                        ],
                    },
                    {
                        "label": "Operations",
                        "items": [
                            {"key": "attendance", "label": "Attendance", "icon": "clock", "url": url_for("attendance.index")},
                            {"key": "leave", "label": "Leave", "icon": "calendar", "url": url_for("leave.index")},
                            {"key": "payroll", "label": "Payroll", "icon": "wallet", "url": url_for("payroll.index")},
                        ],
                    },
                    {
                        "label": "Insights",
                        "items": [
                            {"key": "reports", "label": "Reports", "icon": "chart", "url": url_for("reports.index")},
                        ],
                    },
                ]
            else:
                nav_sections = [
                    {
                        "label": "Workspace",
                        "items": [
                            {"key": "dashboard", "label": "Dashboard", "icon": "grid", "url": url_for("dashboard.index")},
                            {"key": "employees", "label": "Directory", "icon": "users", "url": url_for("employees.index")},
                        ],
                    },
                    {
                        "label": "My workspace",
                        "items": [
                            {"key": "attendance", "label": "My attendance", "icon": "clock", "url": url_for("attendance.index")},
                            {"key": "leave", "label": "My leave", "icon": "calendar", "url": url_for("leave.index")},
                            {"key": "payslips", "label": "Payslips", "icon": "wallet", "url": url_for("payroll.payslips")},
                        ],
                    },
                ]
        notifications = get_notifications(get_db(), user) if user else []
        return {
            "current_user": user,
            "is_admin": is_admin,
            "nav_sections": nav_sections,
            "notifications": notifications,
            "unread_count": len(notifications),
            "search_url": url_for("api.search"),
        }

    # Response hardening ------------------------------------------------------
    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "font-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
        )
        if request.endpoint not in ("static",):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    # Friendly error pages ----------------------------------------------------
    def _render_error(code: int, title: str, message: str):
        return render_template("error.html", code=code, title=title, message=message, active_nav=""), code

    @app.errorhandler(400)
    def handle_400(error):
        message = getattr(error, "description", None) or "The request couldn't be understood."
        return _render_error(400, "Bad request", message)

    @app.errorhandler(403)
    def handle_403(_error):
        return _render_error(
            403, "Not available for your role",
            "This area is only available to HR admins. If you think you should have access, reach out to your People team.",
        )

    @app.errorhandler(404)
    def handle_404(_error):
        return _render_error(
            404, "We couldn't find that page",
            "The page may have been moved, or the link might be out of date. Let's get you back to familiar ground.",
        )

    @app.errorhandler(500)
    def handle_500(_error):
        try:
            get_db().rollback()
        except Exception:
            pass
        return _render_error(
            500, "Something went wrong on our side",
            "An unexpected error interrupted that request. Please try again — if it keeps happening, check the server logs.",
        )

    return app
