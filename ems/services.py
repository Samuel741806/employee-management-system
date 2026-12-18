"""Data access and domain logic for PeopleDesk.

All functions take an open sqlite3.Connection as their first argument. Rows
are sqlite3.Row objects unless a function returns friendlier dicts for
templates and charts.
"""
from __future__ import annotations

import calendar
import math
from datetime import date, datetime, timedelta

from .utils import (
    MONTH_NAMES,
    WORKING_DAYS,
    add_months,
    avatar_tone,
    compact_inr,
    compute_salary,
    current_quarter_start,
    datefmt,
    days_since,
    first_day_of_month,
    format_hours,
    hours_between,
    inr,
    initials,
    last_day_of_month,
    month_bounds,
    month_calendar,
    month_label,
    now_local,
    parse_date,
    parse_time,
    previous_months,
    recent_weekdays,
    relative_day,
    shift_month,
    today,
    weekdays_in_range,
    working_days_between,
)

APPROVED = "approved"
PENDING = "pending"
REJECTED = "rejected"
CANCELLED = "cancelled"

ATTENDANCE_STATUSES = ("present", "remote", "late", "on_leave", "absent", "half_day")
ATTENDANCE_LABELS = {
    "present": "Present",
    "remote": "Remote",
    "late": "Late",
    "on_leave": "On leave",
    "absent": "Absent",
    "half_day": "Half day",
    "not_marked": "Not marked",
}
LEAVE_TYPE_COLORS = ["#4A68D8", "#E07A5F", "#E8A33D", "#8A8F98", "#2A9D8F", "#7B61C9"]
ANNOUNCEMENT_CATEGORIES = ["Update", "Event", "Policy", "Celebration", "Reminder"]


# ---------------------------------------------------------------------------
# Activity feed
# ---------------------------------------------------------------------------


def log_activity(db, actor_id, kind, text, created_at=None):
    db.execute(
        "INSERT INTO activities (actor_id, kind, text, created_at) VALUES (?, ?, ?, ?)",
        (actor_id, kind, text, created_at or now_local()),
    )


def get_activities(db, limit=6):
    rows = db.execute(
        """SELECT a.*, e.first_name || ' ' || e.last_name AS actor_name
           FROM activities a LEFT JOIN employees e ON e.id = a.actor_id
           ORDER BY a.created_at DESC, a.id DESC LIMIT ?""",
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Employees & departments
# ---------------------------------------------------------------------------


def get_employee(db, employee_id):
    row = db.execute(
        """SELECT e.*, d.name AS department_name, d.color AS department_color, d.code AS department_code,
                  m.first_name || ' ' || m.last_name AS manager_name,
                  u.role AS login_role, u.email AS login_email, u.id AS user_id
           FROM employees e
           LEFT JOIN departments d ON d.id = e.department_id
           LEFT JOIN employees m ON m.id = e.manager_id
           LEFT JOIN users u ON u.employee_id = e.id
           WHERE e.id = ?""",
        (employee_id,),
    ).fetchone()
    return row


def get_employee_by_code(db, code):
    row = db.execute("SELECT id FROM employees WHERE emp_code = ?", (code,)).fetchone()
    return row["id"] if row else None


def list_departments(db, with_stats=True):
    rows = db.execute(
        """SELECT d.*, h.first_name || ' ' || h.last_name AS head_name,
                  h.designation AS head_designation
           FROM departments d
           LEFT JOIN employees h ON h.id = d.head_id
           ORDER BY d.name COLLATE NOCASE"""
    ).fetchall()
    if not with_stats:
        return [dict(r) for r in rows]
    members = db.execute(
        """SELECT department_id, COUNT(*) AS cnt, SUM(annual_ctc) AS payroll
           FROM employees WHERE status IN ('active', 'probation') AND department_id IS NOT NULL
           GROUP BY department_id"""
    ).fetchall()
    stats = {m["department_id"]: m for m in members}
    result = []
    for r in rows:
        item = dict(r)
        stat = stats.get(r["id"])
        item["member_count"] = stat["cnt"] if stat else 0
        item["annual_payroll"] = stat["payroll"] if stat and stat["payroll"] else 0
        result.append(item)
    return result


def get_department_members(db, department_id, limit=5):
    rows = db.execute(
        """SELECT id, first_name, last_name, designation, status FROM employees
           WHERE department_id = ? AND status IN ('active', 'probation')
           ORDER BY join_date, id LIMIT ?""",
        (department_id, limit),
    ).fetchall()
    return [dict(r) for r in rows]


def next_emp_code(db):
    rows = db.execute("SELECT emp_code FROM employees").fetchall()
    highest = 0
    for r in rows:
        code = str(r["emp_code"] or "")
        digits = "".join(ch for ch in code if ch.isdigit())
        if digits.isdigit():
            highest = max(highest, int(digits))
    return f"PD-{highest + 1:03d}"


def serialize_employee(emp):
    """Add display helpers to an employee row/dict."""
    item = dict(emp)
    name = f"{item.get('first_name', '')} {item.get('last_name', '')}".strip()
    item["full_name"] = name
    item["initials"] = initials(name)
    item["tone"] = avatar_tone(item.get("id") or name)
    item["email"] = item.get("email") or ""
    return item


# ---------------------------------------------------------------------------
# Attendance
# ---------------------------------------------------------------------------


def get_effective_attendance(db, work_date_iso):
    """Return every active employee's effective attendance for a date.

    An explicit attendance record wins; otherwise an approved leave covering
    the date is shown as on-leave; everyone else is not marked.
    """
    rows = db.execute(
        """SELECT e.id AS employee_id, e.emp_code, e.first_name, e.last_name, e.email,
                  e.designation, e.status AS employee_status, e.join_date,
                  d.name AS department_name, d.color AS department_color,
                  a.id AS attendance_id,
                  CASE WHEN a.id IS NOT NULL THEN a.status
                       WHEN lr.id IS NOT NULL THEN 'on_leave'
                       ELSE 'not_marked' END AS status,
                  a.check_in AS check_in, a.check_out AS check_out, a.notes AS notes,
                  CASE WHEN a.id IS NULL AND lr.id IS NOT NULL THEN lt.name END AS derived_leave_type,
                  CASE WHEN a.id IS NULL AND lr.id IS NOT NULL THEN lt.color END AS derived_leave_color,
                  lr.id AS leave_request_id
           FROM employees e
           LEFT JOIN departments d ON d.id = e.department_id
           LEFT JOIN attendance a ON a.employee_id = e.id AND a.work_date = ?
           LEFT JOIN leave_requests lr ON lr.employee_id = e.id AND lr.status = 'approved'
                AND lr.start_date <= ? AND lr.end_date >= ?
           LEFT JOIN leave_types lt ON lt.id = lr.leave_type_id
           WHERE e.status IN ('active', 'probation') OR a.id IS NOT NULL
           ORDER BY e.first_name COLLATE NOCASE, e.last_name COLLATE NOCASE""",
        (work_date_iso, work_date_iso, work_date_iso),
    ).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["full_name"] = f"{r['first_name']} {r['last_name']}"
        item["initials"] = initials(item["full_name"])
        item["tone"] = avatar_tone(r["employee_id"])
        item["status_label"] = ATTENDANCE_LABELS.get(r["status"], r["status"])
        hours = hours_between(r["check_in"], r["check_out"])
        item["hours"] = hours
        item["hours_label"] = format_hours(hours)
        item["leave_label"] = r["derived_leave_type"] or (r["notes"] if r["status"] == "on_leave" else None)
        result.append(item)
    return result


def summarize_attendance(rows):
    counts = {key: 0 for key in ATTENDANCE_LABELS}
    in_now = 0
    for row in rows:
        status = row["status"]
        counts[status] = counts.get(status, 0) + 1
        if status in ("present", "remote", "late", "half_day") and row.get("check_in") and not row.get("check_out"):
            in_now += 1
    total = len(rows)
    on_leave = counts["on_leave"]
    expected = max(total - on_leave, 0)
    attended = counts["present"] + counts["late"] + counts["remote"] + 0.5 * counts["half_day"]
    rate = round(attended / expected * 100, 1) if expected else 0.0
    office = counts["present"] + counts["late"] + counts["half_day"]
    absent_total = counts["absent"]
    segments = [
        ("office", "In office", office, "#1C4A39", "#D8F26B"),
        ("remote", "Remote", counts["remote"], "#4A68D8", "#A9B8FF"),
        ("leave", "On leave", on_leave, "#E8A33D", "#F7D08A"),
        ("absent", "Absent", absent_total, "#E96B4A", "#F5B5A2"),
        ("not_marked", "Not marked", counts["not_marked"], "#D9D4C7", "#ECE8DD"),
    ]
    gradient_parts = []
    cursor = 0.0
    for key, label, value, color, soft in segments:
        pct = (value / total * 100.0) if total else 0.0
        start = round(cursor, 3)
        cursor += pct
        end = round(cursor, 3)
        gradient_parts.append(f"{color} {start}% {end}%")
    gradient = f"conic-gradient({', '.join(gradient_parts)})" if total else "conic-gradient(#ECE8DD 0% 100%)"
    return {
        "counts": counts,
        "total": total,
        "expected": expected,
        "on_leave": on_leave,
        "attended": attended,
        "office": office,
        "in_now": in_now,
        "absent": absent_total,
        "rate": rate,
        "segments": [
            {"key": k, "label": lbl, "value": v, "color": c, "soft": s}
            for k, lbl, v, c, s in segments
        ],
        "donut_gradient": gradient,
    }


def get_attendance_trend(db, days=7):
    trend = []
    max_value = 0
    items = []
    for d in recent_weekdays(days):
        rows = get_effective_attendance(db, d.isoformat())
        summary = summarize_attendance(rows)
        max_value = max(max_value, summary["total"], 1)
        items.append({
            "date": d.isoformat(),
            "weekday": calendar.day_name[d.weekday()][:3],
            "day": d.day,
            "label": "Today" if d == today() else f"{calendar.day_name[d.weekday()][:3]} {d.day}",
            "rate": summary["rate"],
            "attended": round(summary["attended"], 1),
            "total": summary["total"],
            "office": summary["office"],
            "remote": summary["counts"]["remote"],
            "on_leave": summary["on_leave"],
            "absent": summary["absent"],
            "not_marked": summary["counts"]["not_marked"],
            "is_today": d == today(),
        })
    for it in items:
        it["height"] = round(it["rate"], 1)
        it["tooltip"] = (
            f"{it['label']}: {it['attended']:g} of {it['total'] - it['on_leave']} in · "
            f"{it['rate']:g}% attendance"
        )
        trend.append(it)
    return trend


def get_employee_day(db, employee_id, work_date_iso):
    rows = get_effective_attendance(db, work_date_iso)
    for row in rows:
        if row["employee_id"] == employee_id:
            return row
    return None


def clock_in(db, employee_id, mode="office"):
    work_date = today().isoformat()
    row = get_employee_day(db, employee_id, work_date)
    if row is None:
        return False, "We couldn't find your employee profile."
    if row["status"] == "on_leave":
        leave_name = row.get("leave_label") or "leave"
        return False, f"You're on approved {leave_name} today, so clock-in is disabled."
    rec = db.execute(
        "SELECT * FROM attendance WHERE employee_id = ? AND work_date = ?",
        (employee_id, work_date),
    ).fetchone()
    if rec is not None and rec["check_in"]:
        return False, "You've already clocked in today."
    now_hm = datetime.now().strftime("%H:%M")
    if mode == "remote":
        status = "remote"
    else:
        status = "late" if now_hm > "09:30" else "present"
    if rec is not None:
        db.execute(
            """UPDATE attendance SET check_in = ?, check_out = NULL, status = ?, notes = NULL
               WHERE id = ?""",
            (now_hm, status, rec["id"]),
        )
    else:
        db.execute(
            """INSERT INTO attendance (employee_id, work_date, check_in, check_out, status, notes)
               VALUES (?, ?, ?, NULL, ?, NULL)""",
            (employee_id, work_date, now_hm, status),
        )
    emp = get_employee(db, employee_id)
    log_activity(db, employee_id, "attendance", f"{emp['first_name']} {emp['last_name']} clocked in ({ATTENDANCE_LABELS[status].lower()})")
    db.commit()
    if status == "late":
        return True, "You're clocked in. Your start time was after 9:30 AM, so today is marked as late."
    return True, f"Good to go — you're clocked in ({'remote' if mode == 'remote' else 'in office'})."


def clock_out(db, employee_id):
    work_date = today().isoformat()
    rec = db.execute(
        "SELECT * FROM attendance WHERE employee_id = ? AND work_date = ?",
        (employee_id, work_date),
    ).fetchone()
    if rec is None or not rec["check_in"]:
        return False, "You haven't clocked in yet today."
    if rec["check_out"]:
        return False, "You've already clocked out today."
    now_hm = datetime.now().strftime("%H:%M")
    if now_hm < rec["check_in"]:
        now_hm = rec["check_in"]
    db.execute("UPDATE attendance SET check_out = ? WHERE id = ?", (now_hm, rec["id"]))
    emp = get_employee(db, employee_id)
    hours = hours_between(rec["check_in"], now_hm) or 0
    log_activity(db, employee_id, "attendance", f"{emp['first_name']} {emp['last_name']} clocked out after {format_hours(hours)}")
    db.commit()
    return True, f"You're clocked out. Today's logged time: {format_hours(hours)}."


def update_attendance_admin(db, employee_id, work_date_iso, status, check_in, check_out, notes, actor_id):
    if status not in ATTENDANCE_STATUSES:
        return False, "Please choose a valid attendance status."
    emp = get_employee(db, employee_id)
    if emp is None:
        return False, "Employee not found."
    work_date = parse_date(work_date_iso)
    if work_date is None:
        return False, "Please choose a valid date."
    if work_date > today():
        return False, "Attendance can't be recorded for a future date."
    ci = parse_time(check_in)
    co = parse_time(check_out)
    if check_in and ci is None:
        return False, "Check-in time must look like 09:15."
    if check_out and co is None:
        return False, "Check-out time must look like 18:00."
    if status in ("present", "remote", "late", "half_day"):
        if ci is None:
            return False, "A check-in time is required for this status."
        if co is not None and co <= ci:
            return False, "Check-out time must be later than check-in time."
    else:
        ci = None
        co = None
    if status == "on_leave" and not notes:
        notes = "On leave"
    db.execute(
        """INSERT INTO attendance (employee_id, work_date, check_in, check_out, status, notes)
           VALUES (?, ?, ?, ?, ?, ?)
           ON CONFLICT(employee_id, work_date) DO UPDATE SET
               check_in = excluded.check_in,
               check_out = excluded.check_out,
               status = excluded.status,
               notes = excluded.notes""",
        (employee_id, work_date.isoformat(), ci, co, status, notes.strip()[:200] or None),
    )
    name = f"{emp['first_name']} {emp['last_name']}"
    log_activity(
        db, actor_id, "attendance",
        f"Attendance for {name} was updated to {ATTENDANCE_LABELS[status]} on {datefmt(work_date, 'medium')}",
    )
    db.commit()
    return True, f"Attendance updated for {name} on {datefmt(work_date, 'medium')}."


def get_employee_month(db, employee_id, ym):
    """Attendance calendar, summaries and records for one employee-month."""
    month_start, month_end = month_bounds(ym)
    year, month = map(int, ym.split("-"))
    records = db.execute(
        """SELECT * FROM attendance
           WHERE employee_id = ? AND work_date >= ? AND work_date <= ?
           ORDER BY work_date DESC""",
        (employee_id, month_start.isoformat(), month_end.isoformat()),
    ).fetchall()
    record_map = {r["work_date"]: dict(r) for r in records}

    leaves = db.execute(
        """SELECT lr.*, lt.name AS leave_type_name, lt.color AS leave_color
           FROM leave_requests lr JOIN leave_types lt ON lt.id = lr.leave_type_id
           WHERE lr.employee_id = ? AND lr.status = 'approved'
             AND lr.start_date <= ? AND lr.end_date >= ?""",
        (employee_id, month_end.isoformat(), month_start.isoformat()),
    ).fetchall()
    leave_map = {}
    for leave in leaves:
        s = max(parse_date(leave["start_date"]), month_start)
        e = min(parse_date(leave["end_date"]), month_end)
        for day in weekdays_in_range(s, e):
            leave_map[day.isoformat()] = {
                "leave_type_name": leave["leave_type_name"],
                "leave_color": leave["leave_color"],
                "leave_request_id": leave["id"],
            }

    today_date = today()
    weeks_raw = month_calendar(year, month)
    weeks = []
    cells_by_date = {}
    leave_days = 0
    for week in weeks_raw:
        row = []
        for cell in week:
            d = cell["date"]
            iso = cell["iso"]
            info = {
                "day": cell["day"],
                "iso": iso,
                "in_month": cell["in_month"],
                "is_today": cell["is_today"],
                "is_future": cell["is_future"],
                "is_weekend": cell["is_weekend"],
                "status": "outside",
                "status_label": "",
                "hours": None,
                "leave_type_name": None,
                "note": None,
            }
            if cell["in_month"]:
                rec = record_map.get(iso)
                if rec is not None:
                    status = rec["status"]
                    info["status"] = status
                    info["status_label"] = ATTENDANCE_LABELS[status]
                    info["check_in"] = rec["check_in"]
                    info["check_out"] = rec["check_out"]
                    info["hours"] = hours_between(rec["check_in"], rec["check_out"])
                    info["note"] = rec["notes"]
                    if status == "on_leave":
                        info["leave_type_name"] = rec["notes"] or "On leave"
                        leave_days += 1
                elif iso in leave_map:
                    info["status"] = "on_leave"
                    info["status_label"] = "On leave"
                    info["leave_type_name"] = leave_map[iso]["leave_type_name"]
                    leave_days += 1
                elif cell["is_weekend"]:
                    info["status"] = "weekend"
                    info["status_label"] = "Weekend"
                elif cell["is_today"]:
                    info["status"] = "not_marked"
                    info["status_label"] = "Not marked yet"
                elif cell["is_future"]:
                    info["status"] = "future"
                    info["status_label"] = "Upcoming"
                else:
                    info["status"] = "none"
                    info["status_label"] = "No record"
            row.append(info)
            cells_by_date[iso] = info
        weeks.append(row)

    counts = {key: 0 for key in ATTENDANCE_LABELS}
    total_hours = 0.0
    hours_count = 0
    for rec in record_map.values():
        counts[rec["status"]] = counts.get(rec["status"], 0) + 1
        h = hours_between(rec["check_in"], rec["check_out"])
        if h is not None:
            total_hours += h
            hours_count += 1
    record_list = []
    for rec in records:
        h = hours_between(rec["check_in"], rec["check_out"])
        d = parse_date(rec["work_date"])
        record_list.append({
            **dict(rec),
            "date_obj": d,
            "weekday": calendar.day_name[d.weekday()] if d else "",
            "date_label": datefmt(d, "medium"),
            "status_label": ATTENDANCE_LABELS.get(rec["status"], rec["status"]),
            "hours": h,
            "hours_label": format_hours(h),
            "check_in_label": rec["check_in"] or "—",
            "check_out_label": rec["check_out"] or "—",
        })
    current_ym = today().strftime("%Y-%m")
    summary = {
        "present": counts["present"] + counts["late"],
        "early_or_onsite": counts["present"],
        "late": counts["late"],
        "remote": counts["remote"],
        "half_day": counts["half_day"],
        "absent": counts["absent"],
        "on_leave": leave_days,
        "marked_days": len(records),
        "days_in_office": counts["present"] + counts["late"] + counts["half_day"],
        "avg_hours": round(total_hours / hours_count, 2) if hours_count else None,
        "total_hours": round(total_hours, 2),
    }
    summary["avg_hours_label"] = format_hours(summary["avg_hours"]) if summary["avg_hours"] is not None else "—"
    summary["total_hours_label"] = format_hours(summary["total_hours"]) if summary["total_hours"] else "0h"
    return {
        "ym": ym,
        "label": month_label(ym),
        "short_label": datefmt(month_start, "month_short"),
        "prev_ym": shift_month(ym, -1),
        "next_ym": shift_month(ym, 1),
        "can_next": ym < current_ym,
        "is_current": ym == current_ym,
        "weeks": weeks,
        "cells": cells_by_date,
        "records": record_list,
        "summary": summary,
    }


def attendance_day_counts(db, work_date_iso):
    rows = get_effective_attendance(db, work_date_iso)
    return summarize_attendance(rows)


# ---------------------------------------------------------------------------
# Leave
# ---------------------------------------------------------------------------


def ensure_leave_balances(db, employee_id, year):
    db.execute(
        """INSERT OR IGNORE INTO leave_balances (employee_id, leave_type_id, year, allocated, used)
           SELECT ?, id, ?, annual_quota, 0 FROM leave_types""",
        (employee_id, year),
    )


def get_leave_balances(db, employee_id, year=None):
    year = year or today().year
    ensure_leave_balances(db, employee_id, year)
    rows = db.execute(
        """SELECT lt.id AS leave_type_id, lt.name, lt.code, lt.annual_quota, lt.paid,
                  lt.color, lt.description, lb.id AS balance_id, lb.allocated, lb.used
           FROM leave_types lt
           JOIN leave_balances lb ON lb.leave_type_id = lt.id
                AND lb.employee_id = ? AND lb.year = ?
           ORDER BY lt.id""",
        (employee_id, year),
    ).fetchall()
    balances = []
    for r in rows:
        item = dict(r)
        item["remaining"] = round(max(item["allocated"] - item["used"], 0.0), 2)
        item["raw_remaining"] = round(item["allocated"] - item["used"], 2)
        item["percent_used"] = round(min(item["used"] / item["allocated"] * 100, 100), 1) if item["allocated"] else 0.0
        balances.append(item)
    return balances


def get_leave_balance_for_type(db, employee_id, leave_type_id, year):
    balances = get_leave_balances(db, employee_id, year)
    for b in balances:
        if b["leave_type_id"] == leave_type_id:
            return b
    return None


def leave_balance_totals(balances):
    paid = [b for b in balances if b["paid"]]
    return {
        "remaining": round(sum(b["remaining"] for b in paid), 1),
        "allocated": round(sum(b["allocated"] for b in paid), 1),
        "used": round(sum(b["used"] for b in paid), 1),
    }


def get_leave_requests(db, status=None, employee_id=None, limit=None):
    clauses = []
    params = []
    if status and status != "all":
        clauses.append("lr.status = ?")
        params.append(status)
    if employee_id is not None:
        clauses.append("lr.employee_id = ?")
        params.append(employee_id)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    limit_clause = "LIMIT ?" if limit else ""
    if limit:
        params.append(limit)
    rows = db.execute(
        f"""SELECT lr.*, lt.name AS leave_type_name, lt.code AS leave_type_code,
                   lt.color AS leave_type_color, lt.paid AS leave_paid,
                   e.first_name, e.last_name, e.emp_code, e.designation, e.department_id,
                   d.name AS department_name, d.color AS department_color,
                   rv.first_name || ' ' || rv.last_name AS reviewer_name
            FROM leave_requests lr
            JOIN leave_types lt ON lt.id = lr.leave_type_id
            JOIN employees e ON e.id = lr.employee_id
            LEFT JOIN departments d ON d.id = e.department_id
            LEFT JOIN employees rv ON rv.id = lr.reviewed_by
            {where}
            ORDER BY CASE lr.status WHEN 'pending' THEN 0 ELSE 1 END, lr.created_at DESC, lr.id DESC
            {limit_clause}""",
        params,
    ).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["full_name"] = f"{r['first_name']} {r['last_name']}"
        item["initials"] = initials(item["full_name"])
        item["tone"] = avatar_tone(r["employee_id"])
        item["date_range_label"] = leave_date_range_label(r["start_date"], r["end_date"])
        item["days_label"] = format_days(r["days"])
        item["created_label"] = datefmt(r["created_at"], "medium")
        item["created_ago"] = relative_safe(r["created_at"])
        item["can_cancel"] = r["status"] == "pending" or (
            r["status"] == "approved" and parse_date(r["start_date"]) > today()
        )
        result.append(item)
    return result


def get_leave_request(db, request_id):
    row = db.execute(
        """SELECT lr.*, lt.name AS leave_type_name, lt.code AS leave_type_code,
                  lt.color AS leave_type_color, lt.paid AS leave_paid,
                  e.first_name, e.last_name, e.emp_code, e.designation, e.email, e.department_id,
                  d.name AS department_name,
                  rv.first_name || ' ' || rv.last_name AS reviewer_name
           FROM leave_requests lr
           JOIN leave_types lt ON lt.id = lr.leave_type_id
           JOIN employees e ON e.id = lr.employee_id
           LEFT JOIN departments d ON d.id = e.department_id
           LEFT JOIN employees rv ON rv.id = lr.reviewed_by
           WHERE lr.id = ?""",
        (request_id,),
    ).fetchone()
    if row is None:
        return None
    item = dict(row)
    item["full_name"] = f"{row['first_name']} {row['last_name']}"
    item["initials"] = initials(item["full_name"])
    item["tone"] = avatar_tone(row["employee_id"])
    item["date_range_label"] = leave_date_range_label(row["start_date"], row["end_date"])
    item["days_label"] = format_days(row["days"])
    item["created_label"] = datefmt(row["created_at"], "medium")
    item["created_ago"] = relative_safe(row["created_at"])
    item["can_cancel"] = row["status"] == "pending" or (
        row["status"] == "approved" and parse_date(row["start_date"]) > today()
    )
    return item


def leave_status_counts(db, employee_id=None):
    params = []
    clause = ""
    if employee_id is not None:
        clause = "WHERE employee_id = ?"
        params.append(employee_id)
    rows = db.execute(
        f"SELECT status, COUNT(*) AS cnt FROM leave_requests {clause} GROUP BY status", params
    ).fetchall()
    counts = {"all": 0, "pending": 0, "approved": 0, "rejected": 0, "cancelled": 0}
    for r in rows:
        counts[r["status"]] = r["cnt"]
        counts["all"] += r["cnt"]
    return counts


def leave_date_range_label(start, end):
    s, e = parse_date(start), parse_date(end)
    if s is None or e is None:
        return ""
    if s == e:
        return datefmt(s, "medium")
    if s.year == e.year and s.month == e.month:
        return f"{s.day}–{e.day} {MONTH_NAMES[e.month - 1][:3]} {e.year}"
    if s.year == e.year:
        return f"{s.day} {MONTH_NAMES[s.month - 1][:3]} – {e.day} {MONTH_NAMES[e.month - 1][:3]} {e.year}"
    return f"{datefmt(s, 'medium')} – {datefmt(e, 'medium')}"


def format_days(days):
    value = float(days or 0)
    if abs(value - round(value)) < 0.01:
        return f"{int(round(value))} day" + ("" if int(round(value)) == 1 else "s")
    return f"{value:g} days"


def relative_safe(timestamp):
    ts = str(timestamp or "")
    d = ts[:10]
    if not d:
        return ""
    delta = (today() - parse_date(d)).days if parse_date(d) else 0
    if delta <= 0:
        return "Today"
    if delta == 1:
        return "Yesterday"
    if delta < 7:
        return f"{delta} days ago"
    return datefmt(d, "medium")


def create_leave_request(db, employee_id, leave_type_id, start_date_iso, end_date_iso, reason):
    leave_type = db.execute("SELECT * FROM leave_types WHERE id = ?", (leave_type_id,)).fetchone()
    if leave_type is None:
        return False, "Please choose a leave type.", None
    start = parse_date(start_date_iso)
    end = parse_date(end_date_iso)
    today_date = today()
    if start is None or end is None:
        return False, "Please choose both a start and end date.", None
    if end < start:
        return False, "The end date can't be before the start date.", None
    if start < today_date:
        return False, "Leave requests can't start in the past.", None
    if start > today_date + timedelta(days=365):
        return False, "Leave can only be requested up to 12 months in advance.", None
    if start.year != end.year:
        return False, "A single request can't span two calendar years. Please split it into two requests.", None
    days = working_days_between(start, end)
    if days == 0:
        return False, "Those dates only cover a weekend. Pick at least one working day.", None
    reason = (reason or "").strip()
    if len(reason) < 5:
        return False, "Please add a short reason (at least 5 characters).", None
    if len(reason) > 500:
        return False, "Please keep the reason under 500 characters.", None

    overlap = db.execute(
        """SELECT id, start_date, end_date FROM leave_requests
           WHERE employee_id = ? AND status IN ('pending', 'approved')
             AND start_date <= ? AND end_date >= ? LIMIT 1""",
        (employee_id, end.isoformat(), start.isoformat()),
    ).fetchone()
    if overlap is not None:
        return False, "You already have a pending or approved request that overlaps these dates.", None

    if leave_type["paid"]:
        balance = get_leave_balance_for_type(db, employee_id, leave_type_id, start.year)
        remaining = balance["allocated"] - balance["used"] if balance else 0
        if days > remaining + 1e-9:
            return False, (
                f"That's {format_days(days)}, but you only have {remaining:g} day(s) of "
                f"{leave_type['name']} left for {start.year}."
            ), None

    cursor = db.execute(
        """INSERT INTO leave_requests (employee_id, leave_type_id, start_date, end_date, days, reason, status, created_at)
           VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)""",
        (employee_id, leave_type_id, start.isoformat(), end.isoformat(), float(days), reason, now_local()),
    )
    emp = get_employee(db, employee_id)
    log_activity(
        db, employee_id, "leave",
        f"{emp['first_name']} {emp['last_name']} requested {format_days(days)} of {leave_type['name']} "
        f"({leave_date_range_label(start, end)})",
    )
    db.commit()
    return True, f"Your {leave_type['name']} request for {format_days(days)} has been submitted for approval.", cursor.lastrowid


def review_leave_request(db, request_id, reviewer_id, action, note):
    request = get_leave_request(db, request_id)
    if request is None:
        return False, "Leave request not found."
    if action not in ("approve", "reject"):
        return False, "Unknown review action."
    if request["status"] != "pending":
        return False, f"This request has already been {request['status']}."
    note = (note or "").strip()[:300]
    start = parse_date(request["start_date"])
    if action == "approve":
        if request["leave_paid"]:
            balance = get_leave_balance_for_type(db, request["employee_id"], request["leave_type_id"], start.year)
            remaining = balance["allocated"] - balance["used"] if balance else 0
            if request["days"] > remaining + 1e-9:
                return False, (
                    f"{request['full_name']} only has {remaining:g} day(s) of "
                    f"{request['leave_type_name']} left for {start.year}. Reject or adjust the request instead."
                )
            db.execute(
                "UPDATE leave_balances SET used = used + ? WHERE id = ?",
                (request["days"], balance["balance_id"]),
            )
        db.execute(
            """UPDATE leave_requests SET status = 'approved', reviewed_by = ?, review_note = ?, reviewed_at = ?
               WHERE id = ? AND status = 'pending'""",
            (reviewer_id, note or None, now_local(), request_id),
        )
        _sync_leave_to_attendance(db, request)
        log_activity(
            db, reviewer_id, "leave",
            f"{request['leave_type_name']} request for {request['full_name']} ({request['date_range_label']}) was approved",
        )
        db.commit()
        return True, f"Approved {request['days_label']} of {request['leave_type_name']} for {request['full_name']}."
    else:
        db.execute(
            """UPDATE leave_requests SET status = 'rejected', reviewed_by = ?, review_note = ?, reviewed_at = ?
               WHERE id = ? AND status = 'pending'""",
            (reviewer_id, note or None, now_local(), request_id),
        )
        log_activity(
            db, reviewer_id, "leave",
            f"{request['leave_type_name']} request for {request['full_name']} ({request['date_range_label']}) was declined",
        )
        db.commit()
        return True, f"Declined {request['full_name']}'s {request['leave_type_name']} request."


def _sync_leave_to_attendance(db, request):
    """When approved leave covers today, reflect it in today's attendance."""
    today_date = today()
    start = parse_date(request["start_date"])
    end = parse_date(request["end_date"])
    if start <= today_date <= end:
        db.execute(
            """INSERT INTO attendance (employee_id, work_date, check_in, check_out, status, notes)
               VALUES (?, ?, NULL, NULL, 'on_leave', ?)
               ON CONFLICT(employee_id, work_date) DO UPDATE SET
                   check_in = NULL, check_out = NULL, status = 'on_leave', notes = excluded.notes""",
            (request["employee_id"], today_date.isoformat(), request["leave_type_name"]),
        )


def cancel_leave_request(db, request_id, user):
    request = get_leave_request(db, request_id)
    if request is None:
        return False, "Leave request not found."
    is_admin = user["role"] == "admin"
    is_owner = user["employee_id"] is not None and user["employee_id"] == request["employee_id"]
    if not is_admin and not is_owner:
        return False, "You can only cancel your own leave requests."
    if request["status"] == "pending":
        db.execute("UPDATE leave_requests SET status = 'cancelled', reviewed_at = ? WHERE id = ?", (now_local(), request_id))
    elif request["status"] == "approved":
        start = parse_date(request["start_date"])
        if start <= today():
            return False, "Approved leave that has already started can't be cancelled. Please contact HR."
        if request["leave_paid"]:
            db.execute(
                """UPDATE leave_balances SET used = MAX(used - ?, 0)
                   WHERE employee_id = ? AND leave_type_id = ? AND year = ?""",
                (request["days"], request["employee_id"], request["leave_type_id"], start.year),
            )
        _remove_leave_from_attendance(db, request)
        db.execute("UPDATE leave_requests SET status = 'cancelled', reviewed_at = ? WHERE id = ?", (now_local(), request_id))
    else:
        return False, f"This request is already {request['status']}."
    actor = user.get("employee_id")
    if is_admin and not is_owner:
        actor_name = f"{user['first_name']} {user['last_name']}" if user.get("first_name") else "HR"
        text = f"{actor_name} cancelled {request['full_name']}'s {request['leave_type_name']} request ({request['date_range_label']})"
    else:
        text = f"{request['full_name']} cancelled a {request['leave_type_name']} request ({request['date_range_label']})"
    log_activity(db, actor, "leave", text)
    db.commit()
    return True, "The leave request has been cancelled."


def _remove_leave_from_attendance(db, request):
    start = max(parse_date(request["start_date"]), today())
    end = parse_date(request["end_date"])
    for d in weekdays_in_range(start, end):
        db.execute(
            "DELETE FROM attendance WHERE employee_id = ? AND work_date = ? AND status = 'on_leave'",
            (request["employee_id"], d.isoformat()),
        )


def get_upcoming_leaves(db, limit=6, exclude_employee_id=None):
    today_iso = today().isoformat()
    params = [today_iso]
    clause = ""
    if exclude_employee_id is not None:
        clause = "AND lr.employee_id != ?"
        params.append(exclude_employee_id)
    params.append(limit)
    rows = db.execute(
        f"""SELECT lr.*, lt.name AS leave_type_name, lt.color AS leave_type_color,
                   lt.paid AS leave_paid,
                   e.first_name, e.last_name, e.id AS employee_id,
                   d.name AS department_name
            FROM leave_requests lr
            JOIN leave_types lt ON lt.id = lr.leave_type_id
            JOIN employees e ON e.id = lr.employee_id
            LEFT JOIN departments d ON d.id = e.department_id
            WHERE lr.status = 'approved' AND lr.end_date >= ? {clause}
            ORDER BY lr.start_date ASC, lr.id ASC LIMIT ?""",
        params,
    ).fetchall()
    result = []
    for r in rows:
        start, end = parse_date(r["start_date"]), parse_date(r["end_date"])
        item = dict(r)
        item["full_name"] = f"{r['first_name']} {r['last_name']}"
        item["initials"] = initials(item["full_name"])
        item["tone"] = avatar_tone(r["employee_id"])
        item["date_range_label"] = leave_date_range_label(start, end)
        item["is_now"] = start <= today() <= end
        item["when_label"] = "Away today" if item["is_now"] else (
            f"From {datefmt(start, 'short')}" if start > today() else f"Until {datefmt(end, 'short')}"
        )
        item["days_label"] = format_days(r["days"])
        result.append(item)
    return result


# ---------------------------------------------------------------------------
# Payroll
# ---------------------------------------------------------------------------


def calculate_unpaid_days(db, employee_id, ym):
    month_start, month_end = month_bounds(ym)
    paid = db.execute("SELECT id FROM leave_types WHERE paid = 0").fetchall()
    if not paid:
        return 0.0
    rows = db.execute(
        """SELECT lr.start_date, lr.end_date FROM leave_requests lr
           JOIN leave_types lt ON lt.id = lr.leave_type_id
           WHERE lr.employee_id = ? AND lr.status = 'approved' AND lt.paid = 0
             AND lr.start_date <= ? AND lr.end_date >= ?""",
        (employee_id, month_end.isoformat(), month_start.isoformat()),
    ).fetchall()
    total = 0
    for r in rows:
        s = max(parse_date(r["start_date"]), month_start)
        e = min(parse_date(r["end_date"]), month_end)
        total += len(weekdays_in_range(s, e))
    return float(total)


def get_run_for_month(db, ym):
    return db.execute("SELECT * FROM payroll_runs WHERE month = ?", (ym,)).fetchone()


def get_payroll_due(db, ym=None):
    ym = ym or today().strftime("%Y-%m")
    return get_run_for_month(db, ym)


def _payroll_employees(db, ym):
    _, month_end = month_bounds(ym)
    return db.execute(
        """SELECT id, annual_ctc, first_name, last_name FROM employees
           WHERE status IN ('active', 'probation') AND join_date <= ?
           ORDER BY id""",
        (month_end.isoformat(),),
    ).fetchall()


def estimate_payroll(db, ym):
    employees = _payroll_employees(db, ym)
    total_gross = total_net = total_deductions = 0.0
    for emp in employees:
        unpaid = calculate_unpaid_days(db, emp["id"], ym)
        calc = compute_salary(emp["annual_ctc"], unpaid)
        total_gross += calc["gross"]
        total_net += calc["net_pay"]
        total_deductions += calc["gross"] - calc["net_pay"]
    return {
        "month": ym,
        "label": month_label(ym),
        "employee_count": len(employees),
        "gross": round(total_gross, 2),
        "deductions": round(total_deductions, 2),
        "net": round(total_net, 2),
    }


def create_payroll_run(db, ym, actor_id):
    if not ym or len(ym) != 7 or ym[4] != "-":
        return False, "Please choose a valid payroll month.", None
    try:
        month_start, _ = month_bounds(ym)
    except ValueError:
        return False, "Please choose a valid payroll month.", None
    current_ym = today().strftime("%Y-%m")
    if ym > current_ym:
        return False, "Future months can't be processed yet.", None
    if get_run_for_month(db, ym) is not None:
        return False, f"Payroll for {month_label(ym)} has already been processed.", None
    employees = _payroll_employees(db, ym)
    if not employees:
        return False, "There are no active employees for this month.", None
    stamp = now_local()
    cursor = db.execute(
        "INSERT INTO payroll_runs (month, status, processed_by, processed_at) VALUES (?, 'processed', ?, ?)",
        (ym, actor_id, stamp),
    )
    run_id = cursor.lastrowid
    total_net = 0.0
    for emp in employees:
        # For the current month, loss of pay only applies to unpaid leave that
        # has already started (never future-dated leave).
        if ym == current_ym:
            unpaid = _unpaid_days_until(db, emp["id"], ym, today())
        else:
            unpaid = calculate_unpaid_days(db, emp["id"], ym)
        calc = compute_salary(emp["annual_ctc"], unpaid)
        db.execute(
            """INSERT INTO payslips (payroll_run_id, employee_id, basic, hra, allowances, gross, pf, tax,
                                     professional_tax, leave_deduction, other_deductions, unpaid_leave_days,
                                     net_pay, working_days)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)""",
            (
                run_id, emp["id"], calc["basic"], calc["hra"], calc["allowances"], calc["gross"],
                calc["pf"], calc["tax"], calc["professional_tax"], calc["leave_deduction"],
                calc["unpaid_leave_days"], calc["net_pay"], WORKING_DAYS,
            ),
        )
        total_net += calc["net_pay"]
    log_activity(
        db, actor_id, "payroll",
        f"{month_label(ym)} payroll processed for {len(employees)} employees · net payout {inr(total_net)}",
    )
    db.commit()
    return True, f"{month_label(ym)} payroll processed for {len(employees)} employees.", run_id


def _unpaid_days_until(db, employee_id, ym, up_to):
    month_start, _ = month_bounds(ym)
    rows = db.execute(
        """SELECT lr.start_date, lr.end_date FROM leave_requests lr
           JOIN leave_types lt ON lt.id = lr.leave_type_id
           WHERE lr.employee_id = ? AND lr.status = 'approved' AND lt.paid = 0
             AND lr.start_date <= ? AND lr.end_date >= ?""",
        (employee_id, up_to.isoformat(), month_start.isoformat()),
    ).fetchall()
    total = 0
    for r in rows:
        s = max(parse_date(r["start_date"]), month_start)
        e = min(parse_date(r["end_date"]), up_to)
        if e >= s:
            total += len(weekdays_in_range(s, e))
    return float(total)


def mark_payroll_paid(db, run_id, actor_id):
    run = get_payroll_run(db, run_id)
    if run is None:
        return False, "Payroll run not found."
    if run["status"] == "paid":
        return False, f"Payroll for {month_label(run['month'])} is already marked as paid."
    db.execute("UPDATE payroll_runs SET status = 'paid', paid_at = ? WHERE id = ?", (now_local(), run_id))
    log_activity(db, actor_id, "payroll", f"{month_label(run['month'])} payroll marked as paid")
    db.commit()
    return True, f"{month_label(run['month'])} payroll is now marked as paid."


def get_payroll_runs(db):
    rows = db.execute(
        """SELECT pr.*, e.first_name || ' ' || e.last_name AS processed_by_name,
                  COUNT(p.id) AS employee_count,
                  COALESCE(SUM(p.gross), 0) AS total_gross,
                  COALESCE(SUM(p.gross - p.net_pay), 0) AS total_deductions,
                  COALESCE(SUM(p.net_pay), 0) AS total_net
           FROM payroll_runs pr
           LEFT JOIN payslips p ON p.payroll_run_id = pr.id
           LEFT JOIN employees e ON e.id = pr.processed_by
           GROUP BY pr.id
           ORDER BY pr.month DESC""",
    ).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["month_label"] = month_label(r["month"])
        item["processed_label"] = datefmt(r["processed_at"], "medium")
        item["paid_label"] = datefmt(r["paid_at"], "medium") if r["paid_at"] else None
        result.append(item)
    return result


def get_payroll_run(db, run_id):
    row = db.execute(
        """SELECT pr.*, e.first_name || ' ' || e.last_name AS processed_by_name,
                  COUNT(p.id) AS employee_count,
                  COALESCE(SUM(p.gross), 0) AS total_gross,
                  COALESCE(SUM(p.gross - p.net_pay), 0) AS total_deductions,
                  COALESCE(SUM(p.net_pay), 0) AS total_net
           FROM payroll_runs pr
           LEFT JOIN payslips p ON p.payroll_run_id = pr.id
           LEFT JOIN employees e ON e.id = pr.processed_by
           WHERE pr.id = ? GROUP BY pr.id""",
        (run_id,),
    ).fetchone()
    if row is None:
        return None
    item = dict(row)
    item["month_label"] = month_label(row["month"])
    item["processed_label"] = datefmt(row["processed_at"], "medium")
    item["paid_label"] = datefmt(row["paid_at"], "medium") if row["paid_at"] else None
    return item


def get_payslips_for_run(db, run_id):
    rows = db.execute(
        """SELECT p.*, e.first_name, e.last_name, e.emp_code, e.designation,
                  d.name AS department_name, d.color AS department_color
           FROM payslips p
           JOIN employees e ON e.id = p.employee_id
           LEFT JOIN departments d ON d.id = e.department_id
           WHERE p.payroll_run_id = ?
           ORDER BY e.first_name COLLATE NOCASE, e.last_name COLLATE NOCASE""",
        (run_id,),
    ).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["full_name"] = f"{r['first_name']} {r['last_name']}"
        item["initials"] = initials(item["full_name"])
        item["tone"] = avatar_tone(r["employee_id"])
        item["deductions"] = round(r["gross"] - r["net_pay"], 2)
        result.append(item)
    return result


def get_payslips_for_employee(db, employee_id):
    rows = db.execute(
        """SELECT p.*, pr.month, pr.status, pr.paid_at, pr.processed_at
           FROM payslips p JOIN payroll_runs pr ON pr.id = p.payroll_run_id
           WHERE p.employee_id = ? ORDER BY pr.month DESC""",
        (employee_id,),
    ).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["month_label"] = month_label(r["month"])
        item["short_month"] = datefmt(r["month"] + "-01", "month_short")
        item["deductions"] = round(r["gross"] - r["net_pay"], 2)
        result.append(item)
    return result


def get_payslip(db, payslip_id):
    row = db.execute(
        """SELECT p.*, pr.month, pr.status, pr.paid_at, pr.processed_at, pr.processed_by,
                  e.first_name, e.last_name, e.emp_code, e.designation, e.email, e.phone,
                  e.join_date, e.location, e.work_mode, e.employment_type, e.annual_ctc,
                  e.department_id, d.name AS department_name, d.color AS department_color
           FROM payslips p
           JOIN payroll_runs pr ON pr.id = p.payroll_run_id
           JOIN employees e ON e.id = p.employee_id
           LEFT JOIN departments d ON d.id = e.department_id
           WHERE p.id = ?""",
        (payslip_id,),
    ).fetchone()
    if row is None:
        return None
    item = dict(row)
    item["full_name"] = f"{row['first_name']} {row['last_name']}"
    item["initials"] = initials(item["full_name"])
    item["tone"] = avatar_tone(row["employee_id"])
    item["month_label"] = month_label(row["month"])
    item["deductions"] = round(row["gross"] - row["net_pay"], 2)
    item["total_deductions"] = round(row["pf"] + row["tax"] + row["professional_tax"] + row["leave_deduction"] + row["other_deductions"], 2)
    return item


# ---------------------------------------------------------------------------
# Celebrations, announcements, notifications
# ---------------------------------------------------------------------------


def _next_occurrence(month, day, base=None):
    base = base or today()
    for year in (base.year, base.year + 1, base.year + 2):
        try:
            candidate = date(year, month, day)
        except ValueError:
            candidate = date(year, 3, 1)
        if candidate >= base:
            return candidate
    return base


def get_celebrations(db, within_days=30, limit=5):
    rows = db.execute(
        """SELECT e.id, e.first_name, e.last_name, e.designation, e.date_of_birth, e.join_date,
                  d.name AS department_name, d.color AS department_color
           FROM employees e LEFT JOIN departments d ON d.id = e.department_id
           WHERE e.status IN ('active', 'probation')"""
    ).fetchall()
    current = today()
    items = []
    for r in rows:
        name = f"{r['first_name']} {r['last_name']}"
        dob = parse_date(r["date_of_birth"])
        if dob is not None:
            occ = _next_occurrence(dob.month, dob.day, current)
            delta = (occ - current).days
            if 0 <= delta <= within_days:
                items.append({
                    "type": "birthday",
                    "employee_id": r["id"],
                    "name": name,
                    "initials": initials(name),
                    "tone": avatar_tone(r["id"]),
                    "designation": r["designation"],
                    "date": occ,
                    "date_iso": occ.isoformat(),
                    "delta": delta,
                    "when": "Today" if delta == 0 else "Tomorrow" if delta == 1 else datefmt(occ, "short"),
                    "note": "Birthday",
                    "sort": (delta, name),
                })
        joined = parse_date(r["join_date"])
        if joined is not None:
            occ = _next_occurrence(joined.month, joined.day, current)
            years = occ.year - joined.year
            delta = (occ - current).days
            if years >= 1 and 0 <= delta <= within_days:
                items.append({
                    "type": "anniversary",
                    "employee_id": r["id"],
                    "name": name,
                    "initials": initials(name),
                    "tone": avatar_tone(r["id"]),
                    "designation": r["designation"],
                    "date": occ,
                    "date_iso": occ.isoformat(),
                    "delta": delta,
                    "when": "Today" if delta == 0 else "Tomorrow" if delta == 1 else datefmt(occ, "short"),
                    "note": f"{years} year{'s' if years != 1 else ''} at Arka Labs",
                    "sort": (delta, name),
                })
    items.sort(key=lambda x: x["sort"])
    return items[:limit]


def get_announcements(db, limit=3):
    rows = db.execute(
        """SELECT a.*, e.first_name || ' ' || e.last_name AS author_name
           FROM announcements a LEFT JOIN employees e ON e.id = a.author_id
           ORDER BY a.pinned DESC, a.created_at DESC, a.id DESC LIMIT ?""",
        (limit,),
    ).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["author_first"] = (r["author_name"] or "People team").split(" ")[0]
        item["when"] = relative_safe(r["created_at"])
        result.append(item)
    return result


def create_announcement(db, actor_id, title, body, category, pinned=False):
    title = (title or "").strip()
    body = (body or "").strip()
    if len(title) < 3:
        return False, "Please give the notice a title (at least 3 characters)."
    if len(body) < 5:
        return False, "Please write a short message (at least 5 characters)."
    if len(title) > 120 or len(body) > 1000:
        return False, "Please keep the title under 120 and the message under 1000 characters."
    if category not in ANNOUNCEMENT_CATEGORIES:
        category = "Update"
    db.execute(
        "INSERT INTO announcements (title, body, category, author_id, pinned, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (title, body, category, actor_id, 1 if pinned else 0, now_local()),
    )
    log_activity(db, actor_id, "announcement", f"New notice posted: {title}")
    db.commit()
    return True, "Notice posted to the company board."


def delete_announcement(db, announcement_id, actor_id):
    row = db.execute("SELECT * FROM announcements WHERE id = ?", (announcement_id,)).fetchone()
    if row is None:
        return False, "Notice not found."
    db.execute("DELETE FROM announcements WHERE id = ?", (announcement_id,))
    log_activity(db, actor_id, "announcement", f"Notice removed: {row['title']}")
    db.commit()
    return True, "Notice removed."


def get_notifications(db, user):
    if not user:
        return []
    items = []
    if user["role"] == "admin":
        pending = db.execute("SELECT COUNT(*) FROM leave_requests WHERE status = 'pending'").fetchone()[0]
        if pending:
            items.append({
                "icon": "calendar",
                "tone": "lime",
                "title": f"{pending} leave request{'s' if pending != 1 else ''} awaiting review",
                "sub": "Approve or decline from the leave queue",
                "url": "/leave?status=pending",
            })
        current_ym = today().strftime("%Y-%m")
        if get_run_for_month(db, current_ym) is None:
            items.append({
                "icon": "wallet",
                "tone": "blue",
                "title": f"{month_label(current_ym)} payroll is ready to run",
                "sub": "Review the estimate and process payroll",
                "url": "/payroll",
            })
        away = db.execute(
            "SELECT COUNT(DISTINCT employee_id) FROM leave_requests WHERE status = 'approved' AND start_date <= ? AND end_date >= ?",
            (today().isoformat(), today().isoformat()),
        ).fetchone()[0]
        if away:
            items.append({
                "icon": "sun",
                "tone": "amber",
                "title": f"{away} teammate{'s' if away != 1 else ''} away today",
                "sub": "See who's on leave in the team calendar",
                "url": "/leave",
            })
    else:
        emp_id = user["employee_id"]
        if emp_id is not None:
            pending = db.execute(
                "SELECT COUNT(*) FROM leave_requests WHERE employee_id = ? AND status = 'pending'", (emp_id,)
            ).fetchone()[0]
            if pending:
                items.append({
                    "icon": "calendar",
                    "tone": "amber",
                    "title": f"{pending} leave request{'s' if pending != 1 else ''} pending approval",
                    "sub": "Your manager has been notified",
                    "url": "/leave",
                })
            latest = db.execute(
                """SELECT p.id, pr.month, p.net_pay FROM payslips p JOIN payroll_runs pr ON pr.id = p.payroll_run_id
                   WHERE p.employee_id = ? ORDER BY pr.month DESC LIMIT 1""",
                (emp_id,),
            ).fetchone()
            if latest:
                items.append({
                    "icon": "file-text",
                    "tone": "blue",
                    "title": f"{month_label(latest['month'])} payslip is ready",
                    "sub": f"Net pay {inr(latest['net_pay'])}",
                    "url": f"/payslips/{latest['id']}",
                })
            upcoming = db.execute(
                """SELECT start_date FROM leave_requests
                   WHERE employee_id = ? AND status = 'approved' AND end_date >= ? ORDER BY start_date LIMIT 1""",
                (emp_id, today().isoformat()),
            ).fetchone()
            if upcoming:
                items.append({
                    "icon": "sun",
                    "tone": "lime",
                    "title": "Upcoming approved leave",
                    "sub": f"Starting {datefmt(upcoming['start_date'], 'long')}",
                    "url": "/leave",
                })
    return items


# ---------------------------------------------------------------------------
# Dashboards
# ---------------------------------------------------------------------------


def get_greeting():
    hour = datetime.now().hour
    if hour < 12:
        return "Good morning"
    if hour < 17:
        return "Good afternoon"
    return "Good evening"


def get_admin_dashboard(db):
    today_date = today()
    active_count = db.execute("SELECT COUNT(*) FROM employees WHERE status IN ('active', 'probation')").fetchone()[0]
    total_count = db.execute("SELECT COUNT(*) FROM employees").fetchone()[0]
    probation_count = db.execute("SELECT COUNT(*) FROM employees WHERE status = 'probation'").fetchone()[0]
    new_q = db.execute(
        "SELECT COUNT(*) FROM employees WHERE status IN ('active', 'probation') AND join_date >= ?",
        (current_quarter_start(today_date).isoformat(),),
    ).fetchone()[0]
    inactive_count = db.execute("SELECT COUNT(*) FROM employees WHERE status = 'inactive'").fetchone()[0]
    annual_payroll = db.execute(
        "SELECT COALESCE(SUM(annual_ctc), 0) FROM employees WHERE status IN ('active', 'probation')"
    ).fetchone()[0]
    rows_today = get_effective_attendance(db, today_date.isoformat())
    summary = summarize_attendance(rows_today)
    trend = get_attendance_trend(db, 7)
    dept_headcounts = db.execute(
        """SELECT d.id, d.name, d.code, d.color, COUNT(e.id) AS headcount
           FROM departments d
           LEFT JOIN employees e ON e.department_id = d.id AND e.status IN ('active', 'probation')
           GROUP BY d.id ORDER BY headcount DESC, d.name COLLATE NOCASE"""
    ).fetchall()
    max_dept = max([r["headcount"] for r in dept_headcounts], default=1) or 1
    departments = []
    for r in dept_headcounts:
        item = dict(r)
        item["width"] = round(item["headcount"] / max_dept * 100, 1) if max_dept else 0
        departments.append(item)
    pending_count = db.execute("SELECT COUNT(*) FROM leave_requests WHERE status = 'pending'").fetchone()[0]
    pending_requests = get_leave_requests(db, status="pending", limit=4)
    away_today = [r for r in rows_today if r["status"] == "on_leave"]
    current_ym = today_date.strftime("%Y-%m")
    payroll_due = get_run_for_month(db, current_ym) is None
    payroll_estimate = estimate_payroll(db, current_ym) if payroll_due else None
    return {
        "active_count": active_count,
        "total_count": total_count,
        "probation_count": probation_count,
        "inactive_count": inactive_count,
        "new_this_quarter": new_q,
        "annual_payroll": annual_payroll,
        "monthly_payroll": annual_payroll / 12.0,
        "summary": summary,
        "rows_today": rows_today,
        "trend": trend,
        "departments": departments,
        "pending_count": pending_count,
        "pending_requests": pending_requests,
        "away_today": away_today,
        "celebrations": get_celebrations(db, 30, 5),
        "announcements": get_announcements(db, 3),
        "activities": get_activities(db, 6),
        "payroll_due": payroll_due,
        "payroll_estimate": payroll_estimate,
        "month_label": month_label(current_ym),
        "current_month": current_ym,
    }


def get_employee_dashboard(db, employee_id):
    emp = get_employee(db, employee_id)
    if emp is None:
        return None
    balances = get_leave_balances(db, employee_id)
    totals = leave_balance_totals(balances)
    current_ym = today().strftime("%Y-%m")
    month = get_employee_month(db, employee_id, current_ym)
    today_row = get_employee_day(db, employee_id, today().isoformat())
    pending_count = db.execute(
        "SELECT COUNT(*) FROM leave_requests WHERE employee_id = ? AND status = 'pending'", (employee_id,)
    ).fetchone()[0]
    payslips = get_payslips_for_employee(db, employee_id)
    latest_payslip = payslips[0] if payslips else None
    return {
        "employee": serialize_employee(emp),
        "balances": balances,
        "totals": totals,
        "month": month,
        "today_row": today_row,
        "pending_count": pending_count,
        "payslips": payslips,
        "latest_payslip": latest_payslip,
        "upcoming_leaves": get_upcoming_leaves(db, 5, exclude_employee_id=employee_id),
        "celebrations": get_celebrations(db, 30, 4),
        "announcements": get_announcements(db, 3),
    }


# ---------------------------------------------------------------------------
# Reports & search
# ---------------------------------------------------------------------------


def get_reports_data(db):
    current = today()
    current_ym = current.strftime("%Y-%m")
    active = db.execute(
        "SELECT id, join_date, annual_ctc FROM employees WHERE status IN ('active', 'probation')"
    ).fetchall()
    active_count = len(active)
    annual_payroll = sum(r["annual_ctc"] for r in active)
    avg_tenure = round(sum(days_since(r["join_date"]) for r in active) / active_count / 365.25, 1) if active_count else 0.0

    dept_rows = db.execute(
        """SELECT d.name, d.color, COUNT(e.id) AS headcount
           FROM departments d LEFT JOIN employees e ON e.department_id = d.id AND e.status IN ('active', 'probation')
           GROUP BY d.id ORDER BY headcount DESC, d.name"""
    ).fetchall()
    max_dept = max([r["headcount"] for r in dept_rows], default=1) or 1
    departments = []
    for r in dept_rows:
        item = dict(r)
        item["pct"] = round(item["headcount"] / active_count * 100, 1) if active_count else 0
        item["width"] = round(item["headcount"] / max_dept * 100, 1) if max_dept else 0
        departments.append(item)

    def distribution(column):
        rows = db.execute(
            f"SELECT {column} AS label, COUNT(*) AS cnt FROM employees WHERE status IN ('active', 'probation') GROUP BY {column} ORDER BY cnt DESC"
        ).fetchall()
        total = sum(r["cnt"] for r in rows) or 1
        return [{"label": r["label"], "count": r["cnt"], "pct": round(r["cnt"] / total * 100, 1)} for r in rows]

    employment_mix = distribution("employment_type")
    work_mode_mix = distribution("work_mode")

    trend = get_attendance_trend(db, 10)
    avg_attendance = round(sum(t["rate"] for t in trend) / len(trend), 1) if trend else 0.0

    leave_rows = db.execute(
        """SELECT lt.name, lt.code, lt.color, lt.paid,
                  COALESCE(SUM(lb.allocated), 0) AS allocated,
                  COALESCE(SUM(lb.used), 0) AS used
           FROM leave_types lt
           LEFT JOIN leave_balances lb ON lb.leave_type_id = lt.id AND lb.year = ?
           GROUP BY lt.id ORDER BY lt.id""",
        (current.year,),
    ).fetchall()
    max_leave = max([r["used"] for r in leave_rows], default=1) or 1
    leave_usage = []
    for r in leave_rows:
        item = dict(r)
        item["remaining"] = max(item["allocated"] - item["used"], 0)
        item["used_pct"] = round(item["used"] / item["allocated"] * 100, 1) if item["allocated"] else 0.0
        item["width"] = round(item["used"] / max_leave * 100, 1) if max_leave else 0.0
        leave_usage.append(item)

    months = previous_months(6, current)
    runs = {r["month"]: r for r in get_payroll_runs(db)}
    payroll_series = []
    for ym in months:
        run = runs.get(ym)
        if run is not None:
            value = run["total_net"]
            projected = False
            gross = run["total_gross"]
        elif ym == current_ym:
            est = estimate_payroll(db, ym)
            value = est["net"]
            gross = est["gross"]
            projected = True
        else:
            value = 0
            gross = 0
            projected = False
        payroll_series.append({
            "month": ym,
            "label": datefmt(ym + "-01", "month_short"),
            "short": MONTH_NAMES[int(ym.split("-")[1]) - 1][:3],
            "value": value,
            "gross": gross,
            "projected": projected,
        })
    max_payroll = max([p["value"] for p in payroll_series], default=1) or 1
    for p in payroll_series:
        p["height"] = round(p["value"] / max_payroll * 100, 1) if p["value"] else 2
        p["display"] = compact_inr(p["value"])

    pending_leaves = db.execute("SELECT COUNT(*) FROM leave_requests WHERE status = 'pending'").fetchone()[0]
    leavers_12m = db.execute(
        "SELECT COUNT(*) FROM employees WHERE status = 'inactive' AND exit_date >= ?",
        ((current - timedelta(days=365)).isoformat(),),
    ).fetchone()[0]
    payroll_total_last_run = payroll_series[-2]["value"] if len(payroll_series) > 1 else 0

    return {
        "active_count": active_count,
        "annual_payroll": annual_payroll,
        "monthly_payroll": annual_payroll / 12.0,
        "avg_tenure": avg_tenure,
        "avg_attendance": avg_attendance,
        "trend": trend,
        "departments": departments,
        "employment_mix": employment_mix,
        "work_mode_mix": work_mode_mix,
        "leave_usage": leave_usage,
        "payroll_series": payroll_series,
        "pending_leaves": pending_leaves,
        "leavers_12m": leavers_12m,
        "current_ym": current_ym,
        "current_year": current.year,
        "latest_run": runs.get(current_ym) or runs.get(previous_months(2, current)[0]),
    }


def search_workspace(db, query, is_admin=False):
    q = (query or "").strip()
    if len(q) < 1:
        return {"employees": [], "departments": []}
    like = f"%{q}%"
    status_clause = "e.status IN ('active', 'probation')"
    if is_admin:
        status_clause = "(e.status IN ('active', 'probation') OR e.status = 'inactive')"
    employees = db.execute(
        f"""SELECT e.id, e.emp_code, e.first_name, e.last_name, e.designation, e.status, e.email,
                   d.name AS department_name, d.color AS department_color
            FROM employees e LEFT JOIN departments d ON d.id = e.department_id
            WHERE {status_clause} AND (
                e.first_name LIKE ? COLLATE NOCASE OR e.last_name LIKE ? COLLATE NOCASE
                OR (e.first_name || ' ' || e.last_name) LIKE ? COLLATE NOCASE
                OR e.email LIKE ? COLLATE NOCASE OR e.emp_code LIKE ? COLLATE NOCASE
                OR e.designation LIKE ? COLLATE NOCASE OR d.name LIKE ? COLLATE NOCASE
            )
            ORDER BY CASE e.status WHEN 'inactive' THEN 1 ELSE 0 END, e.first_name COLLATE NOCASE
            LIMIT 6""",
        (like, like, like, like, like, like, like),
    ).fetchall()
    departments = db.execute(
        """SELECT d.id, d.name, d.code, d.color, COUNT(e.id) AS headcount
           FROM departments d
           LEFT JOIN employees e ON e.department_id = d.id AND e.status IN ('active', 'probation')
           WHERE d.name LIKE ? COLLATE NOCASE OR d.code LIKE ? COLLATE NOCASE
           GROUP BY d.id ORDER BY d.name COLLATE NOCASE LIMIT 4""",
        (like, like),
    ).fetchall()
    return {
        "employees": [
            {
                "id": r["id"],
                "name": f"{r['first_name']} {r['last_name']}",
                "code": r["emp_code"],
                "designation": r["designation"],
                "department": r["department_name"] or "No department",
                "department_color": r["department_color"] or "#8A8F98",
                "status": r["status"],
                "initials": initials(f"{r['first_name']} {r['last_name']}"),
                "tone": avatar_tone(r["id"]),
                "url": f"/employees/{r['id']}",
            }
            for r in employees
        ],
        "departments": [
            {
                "id": r["id"],
                "name": r["name"],
                "code": r["code"],
                "color": r["color"],
                "headcount": r["headcount"],
                "url": f"/departments" if is_admin else f"/employees?department={r['id']}",
            }
            for r in departments
        ],
    }
