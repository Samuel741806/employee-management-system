"""Session security, CSRF protection and route guards."""
from __future__ import annotations

import hmac
import secrets
from functools import wraps

from flask import abort, g, jsonify, redirect, request, session, url_for

from .utils import safe_next


def get_csrf_token() -> str:
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def rotate_csrf_token() -> str:
    token = secrets.token_urlsafe(32)
    session["_csrf_token"] = token
    return token


def csrf_protect():
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        sent = request.form.get("_csrf_token") or request.headers.get("X-CSRF-Token")
        expected = session.get("_csrf_token")
        if not sent or not expected or not hmac.compare_digest(str(sent), str(expected)):
            abort(
                400,
                description="Your security token was missing or expired. Go back, refresh the page and try again.",
            )


def _unauthorized():
    if request.path.startswith("/api/"):
        return jsonify({"error": "Authentication required."}), 401
    target = request.full_path.rstrip("?")
    return redirect(url_for("auth.login", next=safe_next(target, "")))


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.get("user") is None:
            return _unauthorized()
        return view(*args, **kwargs)

    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.get("user") is None:
            return _unauthorized()
        if g.user["role"] != "admin":
            abort(403)
        return view(*args, **kwargs)

    return wrapped
