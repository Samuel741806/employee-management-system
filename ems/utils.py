"""Shared pure helpers for PeopleDesk."""
from __future__ import annotations

import calendar
import csv
import io
import re
from datetime import date, datetime, timedelta

from flask import Response

# ---------------------------------------------------------------------------
# Dates
# ---------------------------------------------------------------------------

MONTH_NAMES = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]
WEEKDAY_SHORT = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def today() -> date:
    return date.today()


def today_iso() -> str:
    return date.today().isoformat()


def now_local() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def parse_date(value) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (ValueError, TypeError):
        return None


def parse_time(value) -> str | None:
    """Validate a HH:MM string and return it normalised, or None."""
    if not value:
        return None
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(value).strip())
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    if 0 <= hh <= 23 and 0 <= mm <= 59:
        return f"{hh:02d}:{mm:02d}"
    return None


def datefmt(value, style: str = "medium") -> str:
    """Human friendly date formatting used in templates and messages."""
    d = parse_date(value)
    if d is None:
        return "—"
    day = d.day
    if style == "iso":
        return d.isoformat()
    if style == "long":
        return f"{day} {MONTH_NAMES[d.month - 1]} {d.year}"
    if style == "medium":
        return f"{day} {MONTH_NAMES[d.month - 1][:3]} {d.year}"
    if style == "short":
        return f"{day} {MONTH_NAMES[d.month - 1][:3]}"
    if style == "month":
        return f"{MONTH_NAMES[d.month - 1]} {d.year}"
    if style == "month_short":
        return f"{MONTH_NAMES[d.month - 1][:3]} {d.year}"
    if style == "weekday":
        return f"{calendar.day_name[d.weekday()]}, {day} {MONTH_NAMES[d.month - 1]} {d.year}"
    if style == "day_num":
        return str(day)
    if style == "weekday_short":
        return calendar.day_name[d.weekday()][:3]
    return d.strftime("%d %b %Y")


def relative_day(value) -> str:
    d = parse_date(value)
    if d is None:
        return ""
    delta = (d - date.today()).days
    if delta == 0:
        return "Today"
    if delta == 1:
        return "Tomorrow"
    if delta == -1:
        return "Yesterday"
    if 0 < delta < 7:
        return f"In {delta} days"
    if -7 < delta < 0:
        return f"{abs(delta)} days ago"
    return datefmt(d, "medium")


def iso_week_start(d: date | None = None) -> date:
    d = d or date.today()
    return d - timedelta(days=d.weekday())


def current_quarter_start(d: date | None = None) -> date:
    d = d or date.today()
    q_start_month = ((d.month - 1) // 3) * 3 + 1
    return date(d.year, q_start_month, 1)


def add_months(d: date, months: int) -> date:
    month_index = d.month - 1 + months
    year = d.year + month_index // 12
    month = month_index % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def month_bounds(ym: str) -> tuple[date, date]:
    year, month = map(int, ym.split("-"))
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, last_day)


def valid_month(ym: str | None) -> str:
    """Return a valid YYYY-MM string, falling back to the current month."""
    if ym and re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", ym):
        return ym
    return date.today().strftime("%Y-%m")


def shift_month(ym: str, delta: int) -> str:
    d = datetime.strptime(ym + "-01", "%Y-%m-%d").date()
    return add_months(d, delta).strftime("%Y-%m")


def month_label(ym: str) -> str:
    try:
        d = datetime.strptime(ym + "-01", "%Y-%m-%d").date()
        return f"{MONTH_NAMES[d.month - 1]} {d.year}"
    except (ValueError, TypeError):
        return str(ym)


def previous_months(count: int, end: date | None = None) -> list[str]:
    end = end or date.today()
    base = date(end.year, end.month, 1)
    return [add_months(base, -i).strftime("%Y-%m") for i in range(count - 1, -1, -1)]


def working_days_between(start: date, end: date) -> int:
    """Count Mon–Fri days inclusive between two dates."""
    if end < start:
        return 0
    count = 0
    cursor = start
    while cursor <= end:
        if cursor.weekday() < 5:
            count += 1
        cursor += timedelta(days=1)
    return count


def weekdays_in_range(start: date, end: date) -> list[date]:
    days: list[date] = []
    cursor = start
    while cursor <= end:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor += timedelta(days=1)
    return days


def recent_weekdays(count: int, end: date | None = None) -> list[date]:
    end = end or date.today()
    days: list[date] = []
    cursor = end
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor -= timedelta(days=1)
    return list(reversed(days))


def days_since(value) -> int:
    d = parse_date(value)
    if d is None:
        return 0
    return max(0, (date.today() - d).days)


def days_until(value) -> int:
    d = parse_date(value)
    if d is None:
        return 0
    return (d - date.today()).days


def month_calendar(year: int, month: int) -> list[list[dict]]:
    """Return a Monday-first month calendar grid with adjacent-month padding."""
    cal = calendar.Calendar(firstweekday=0)
    weeks = cal.monthdatescalendar(year, month)
    today_date = date.today()
    result = []
    for week in weeks:
        row = []
        for d in week:
            row.append({
                "date": d,
                "iso": d.isoformat(),
                "day": d.day,
                "in_month": d.month == month,
                "is_today": d == today_date,
                "is_future": d > today_date,
                "is_weekend": d.weekday() >= 5,
            })
        result.append(row)
    return result


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------


def inr(amount, decimals: int = 0) -> str:
    """Format a number with the Indian rupee symbol and digit grouping."""
    try:
        value = float(amount or 0)
    except (TypeError, ValueError):
        value = 0.0
    negative = value < 0
    value = abs(value)
    if decimals:
        formatted = f"{value:.{decimals}f}"
        whole, frac = formatted.split(".")
    else:
        whole = str(int(round(value)))
        frac = None
    if len(whole) > 3:
        last_three = whole[-3:]
        rest = whole[:-3]
        groups: list[str] = []
        while len(rest) > 2:
            groups.insert(0, rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.insert(0, rest)
        whole = ",".join(groups + [last_three])
    sign = "-" if negative and (float(whole.replace(",", "")) > 0 or frac not in (None, "0", "00")) else ""
    return f"{sign}₹{whole}" + (f".{frac}" if frac else "")


def compact_inr(amount) -> str:
    """Compact display for charts: ₹1.2L, ₹4.5Cr etc."""
    value = float(amount or 0)
    if value >= 1_00_00_000:
        return f"₹{value / 1_00_00_000:.1f}Cr"
    if value >= 1_00_000:
        return f"₹{value / 1_00_000:.1f}L"
    if value >= 1_000:
        return f"₹{value / 1_000:.0f}k"
    return inr(value)


def initials(name: str) -> str:
    if not name:
        return "?"
    parts = [p for p in re.split(r"[\s._-]+", name.strip()) if p]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


def avatar_tone(seed) -> int:
    text = str(seed or "?")
    return sum(ord(ch) for ch in text) % 8


def time12(value) -> str:
    if not value:
        return "—"
    parsed = parse_time(value)
    if not parsed:
        return str(value)
    hh, mm = map(int, parsed.split(":"))
    suffix = "AM" if hh < 12 else "PM"
    hour = hh % 12 or 12
    return f"{hour}:{mm:02d} {suffix}"


def time24(value) -> str:
    parsed = parse_time(value)
    return parsed or ""


def raw_minutes(value) -> int | None:
    parsed = parse_time(value)
    if not parsed:
        return None
    hh, mm = map(int, parsed.split(":"))
    return hh * 60 + mm


def hours_between(check_in, check_out) -> float | None:
    """Hours worked between two HH:MM values, deducting a 1h break over 6h."""
    start = raw_minutes(check_in)
    end = raw_minutes(check_out)
    if start is None or end is None:
        return None
    diff = (end - start) / 60.0
    if diff < 0:
        diff += 24.0  # overnight shift
    if diff > 6.0:
        diff -= 1.0
    return round(max(diff, 0.0), 2)


def format_hours(hours) -> str:
    if hours is None:
        return "—"
    total_minutes = int(round(float(hours) * 60))
    h, m = divmod(total_minutes, 60)
    if h and m:
        return f"{h}h {m:02d}m"
    if h:
        return f"{h}h"
    return f"{m}m"


def humanize_duration(seconds: int) -> str:
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}h {m:02d}m {s:02d}s"


# ---------------------------------------------------------------------------
# Payroll
# ---------------------------------------------------------------------------

PF_WAGE_CEILING = 15000.0
PF_RATE = 0.12
PROFESSIONAL_TAX = 200.0
TDS_RATE = 0.08
TDS_THRESHOLD = 1200000.0
WORKING_DAYS = 22


def compute_salary(annual_ctc, unpaid_leave_days: float = 0.0, working_days: int = WORKING_DAYS) -> dict:
    """Split annual CTC into a monthly payslip.

    Basic = 50% of monthly gross, HRA = 20%, special allowances = 30%.
    PF is 12% of basic capped at the statutory wage ceiling, TDS is a flat
    8% estimate for CTC above ₹12L, and loss of pay is prorated over 22 days.
    """
    annual = float(annual_ctc or 0)
    monthly = annual / 12.0
    basic = round(monthly * 0.50, 2)
    hra = round(monthly * 0.20, 2)
    allowances = round(monthly - basic - hra, 2)
    gross = round(basic + hra + allowances, 2)

    pf = round(min(basic, PF_WAGE_CEILING) * PF_RATE, 2)
    tax = round(monthly * TDS_RATE, 2) if annual > TDS_THRESHOLD else 0.0
    professional_tax = PROFESSIONAL_TAX if gross > 0 else 0.0
    unpaid_days = max(0.0, float(unpaid_leave_days or 0))
    leave_deduction = round(min(gross, gross / working_days * unpaid_days), 2)
    net_pay = round(gross - pf - tax - professional_tax - leave_deduction, 2)
    return {
        "basic": basic,
        "hra": hra,
        "allowances": allowances,
        "gross": gross,
        "pf": pf,
        "tax": tax,
        "professional_tax": professional_tax,
        "leave_deduction": leave_deduction,
        "unpaid_leave_days": unpaid_days,
        "net_pay": net_pay,
        "working_days": working_days,
    }


# ---------------------------------------------------------------------------
# Request helpers
# ---------------------------------------------------------------------------


def safe_next(target: str | None, fallback: str) -> str:
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return fallback


def is_strong_password(password: str) -> bool:
    return (
        isinstance(password, str)
        and len(password) >= 8
        and re.search(r"[A-Za-z]", password) is not None
        and re.search(r"\d", password) is not None
    )


def password_problem(password: str, confirm: str | None = None) -> str | None:
    if not is_strong_password(password):
        return "Password must be at least 8 characters and include a letter and a number."
    if confirm is not None and password != confirm:
        return "The two passwords do not match."
    return None


def first_day_of_month(d: date | None = None) -> date:
    d = d or date.today()
    return date(d.year, d.month, 1)


def last_day_of_month(d: date | None = None) -> date:
    d = d or date.today()
    return date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def csv_response(filename: str, headers: list[str], rows: list[list], bom: bool = True) -> Response:
    """Build a CSV download response that opens cleanly in Excel."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(headers)
    for row in rows:
        writer.writerow(row)
    payload = ("\ufeff" if bom else "") + buffer.getvalue()
    response = Response(payload, mimetype="text/csv; charset=utf-8")
    response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.headers["Cache-Control"] = "no-store"
    return response


def format_timestamp(value) -> str:
    """Format a stored local timestamp for display."""
    if not value:
        return ""
    text = str(value)
    try:
        dt = datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S")
        return f"{dt.day} {MONTH_NAMES[dt.month - 1][:3]} · {dt.strftime('%I:%M %p').lstrip('0')}"
    except ValueError:
        return text


def time_ago(value) -> str:
    if not value:
        return ""
    try:
        dt = datetime.strptime(str(value)[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return str(value)
    seconds = int((datetime.now() - dt).total_seconds())
    if seconds < 60:
        return "Just now"
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h ago"
    days = seconds // 86400
    if days == 1:
        return "Yesterday"
    if days < 7:
        return f"{days}d ago"
    return datefmt(dt, "medium")
