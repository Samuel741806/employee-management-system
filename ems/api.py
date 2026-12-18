"""Small JSON API used by the in-app search."""
from __future__ import annotations

from flask import Blueprint, g, jsonify, request

from .db import get_db
from .security import login_required
from .services import search_workspace

bp = Blueprint("api", __name__, url_prefix="/api")


@bp.get("/search")
@login_required
def search():
    query = request.args.get("q", "").strip()[:80]
    result = search_workspace(get_db(), query, is_admin=g.user["role"] == "admin")
    result["query"] = query
    return jsonify(result)
