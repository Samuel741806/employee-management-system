"""Demo data generator for PeopleDesk.

Everything is generated relative to the day the database is created, so the
workspace always feels current: today's attendance, upcoming leave, birthdays,
anniversaries, payroll history and recent activity are all populated.
"""
from __future__ import annotations

import random
from datetime import date, datetime, time, timedelta

from werkzeug.security import generate_password_hash

from .services import (
    calculate_unpaid_days,
    log_activity,
    ensure_leave_balances,
)
from .utils import (
    WORKING_DAYS,
    compute_salary,
    now_local,
    previous_months,
    weekdays_in_range,
    working_days_between,
)

DEMO_COMPANY = "Arka Labs"
DEMO_ADMIN_EMAIL = "admin@peopledesk.test"
DEMO_ADMIN_PASSWORD = "Admin@123"
DEMO_EMPLOYEE_EMAIL = "employee@peopledesk.test"
DEMO_EMPLOYEE_PASSWORD = "Employee@123"
DEFAULT_EMPLOYEE_PASSWORD = "Welcome@123"

DEPARTMENTS = [
    {
        "name": "Engineering", "code": "ENG", "color": "#4A68D8", "head_key": "arjun",
        "description": "Builds and runs the Arka platform — from APIs and data pipelines to the interfaces customers use every day.",
    },
    {
        "name": "Product & Design", "code": "PRD", "color": "#E07A5F", "head_key": "kavya",
        "description": "Turns customer problems into thoughtful products, clear roadmaps and interfaces that feel effortless.",
    },
    {
        "name": "People & Culture", "code": "PPL", "color": "#2A9D8F", "head_key": "priya",
        "description": "Looks after the employee journey — hiring, growth, benefits, culture and everything that makes work feel human.",
    },
    {
        "name": "Finance", "code": "FIN", "color": "#E8A33D", "head_key": "suresh",
        "description": "Keeps the numbers honest: planning, payroll, compliance and financial reporting for sustainable growth.",
    },
    {
        "name": "Sales & Growth", "code": "SLS", "color": "#8A6FD1", "head_key": "rakesh",
        "description": "Shares the Arka story with schools and businesses, and helps new customers get to value quickly.",
    },
    {
        "name": "Customer Success", "code": "CSM", "color": "#3D8B6E", "head_key": "nandini",
        "description": "Partners with every customer after go-live to make sure they get real outcomes from the platform.",
    },
    {
        "name": "Operations", "code": "OPS", "color": "#D9608A", "head_key": "deepak",
        "description": "Keeps the workplace, systems and tools running smoothly so every team can do their best work.",
    },
]

LEAVE_TYPES = [
    {
        "name": "Annual Leave", "code": "AL", "annual_quota": 24, "paid": 1, "color": "#4A68D8",
        "description": "Planned time away to rest, travel and recharge. Apply at least a week ahead when you can.",
    },
    {
        "name": "Sick Leave", "code": "SL", "annual_quota": 12, "paid": 1, "color": "#E07A5F",
        "description": "For illness and recovery. Let your manager know as early as possible on the first day.",
    },
    {
        "name": "Casual Leave", "code": "CL", "annual_quota": 8, "paid": 1, "color": "#E8A33D",
        "description": "Short personal errands, family events and the unexpected things in between.",
    },
    {
        "name": "Unpaid Leave", "code": "LOP", "annual_quota": 0, "paid": 0, "color": "#8A8F98",
        "description": "Leave without pay for when your paid balances are used up. Salary is prorated for these days.",
    },
]

LOCATIONS = ["Bengaluru", "Bengaluru", "Bengaluru", "Mumbai", "Chennai", "Hyderabad", "Pune", "Kochi"]
AREA_CODES = ["80", "98", "99", "70", "73", "88", "90", "96"]


def _iso(d: date) -> str:
    return d.isoformat()


def _days_ago(n: int) -> str:
    return (date.today() - timedelta(days=n)).isoformat()


def _anniversary_join(years: int, offset_days: int) -> str:
    target = date.today() + timedelta(days=offset_days)
    try:
        return target.replace(year=target.year - years).isoformat()
    except ValueError:
        return target.replace(year=target.year - years, day=28).isoformat()


def _birthday_within(age: int, offset_days: int) -> str:
    target = date.today() + timedelta(days=offset_days)
    try:
        return target.replace(year=target.year - age).isoformat()
    except ValueError:
        return target.replace(year=target.year - age, day=28).isoformat()


def _dob(age: int, month: int, day: int) -> str:
    year = date.today().year - age
    try:
        candidate = date(year, month, day)
    except ValueError:
        candidate = date(year, month, 28)
    if candidate > date.today():
        candidate = candidate.replace(year=candidate.year - 1)
    return candidate.isoformat()


def _next_weekday(d: date) -> date:
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def _add_working_days(start: date, count: int) -> date:
    current = _next_weekday(start)
    remaining = max(count - 1, 0)
    while remaining > 0:
        current += timedelta(days=1)
        if current.weekday() < 5:
            remaining -= 1
    return current


def _phone(rng: random.Random) -> str:
    return f"+91 {rng.choice(AREA_CODES)}{rng.randint(10000000, 99999999)}"[:16]


# ---------------------------------------------------------------------------
# Employee roster
# ---------------------------------------------------------------------------

EMPLOYEES = [
    # People & Culture
    {
        "key": "priya", "first": "Priya", "last": "Raghavan", "dept": "PPL", "designation": "Head of People & Culture",
        "manager": None, "type": "Full-time", "mode": "Hybrid", "status": "active", "join": _days_ago(3010),
        "ctc": 2800000, "location": "Bengaluru", "dob": _dob(37, 4, 22),
        "bio": "Priya has spent a decade building people-first workplaces. She believes great HR is equal parts empathy, clear systems and honest conversations.",
    },
    {
        "key": "neha", "first": "Neha", "last": "Kulkarni", "dept": "PPL", "designation": "Talent Acquisition Specialist",
        "manager": "priya", "type": "Full-time", "mode": "Hybrid", "status": "active", "join": _days_ago(760),
        "ctc": 950000, "location": "Bengaluru", "dob": _birthday_within(29, 0),
        "bio": "Neha meets every candidate like an old friend and loves matching curious people with problems worth solving.",
    },
    {
        "key": "vikram", "first": "Vikram", "last": "Desai", "dept": "PPL", "designation": "HR Operations Executive",
        "manager": "priya", "type": "Full-time", "mode": "On-site", "status": "active", "join": _days_ago(430),
        "ctc": 800000, "location": "Bengaluru", "dob": _dob(28, 9, 14),
        "bio": "Vikram keeps onboarding, payroll inputs and policies running like clockwork. Ask him anything about benefits.",
    },
    # Engineering
    {
        "key": "arjun", "first": "Arjun", "last": "Mehta", "dept": "ENG", "designation": "Engineering Manager",
        "manager": None, "type": "Full-time", "mode": "Hybrid", "status": "active",
        "join": _anniversary_join(6, 12), "ctc": 3200000, "location": "Bengaluru", "dob": _dob(35, 7, 9),
        "bio": "Arjun leads the platform team and still reviews pull requests on Fridays. He cares about simple systems and kind code reviews.",
    },
    {
        "key": "diya", "first": "Diya", "last": "Sharma", "dept": "ENG", "designation": "Senior Backend Engineer",
        "manager": "arjun", "type": "Full-time", "mode": "Remote", "status": "active", "join": _days_ago(1650),
        "ctc": 2100000, "location": "Kochi", "dob": _dob(30, 11, 3),
        "bio": "Diya designs APIs that stay boring under pressure. Outside work she is usually beach-combing with a film camera.",
    },
    {
        "key": "rohan", "first": "Rohan", "last": "Iyer", "dept": "ENG", "designation": "Frontend Engineer",
        "manager": "arjun", "type": "Full-time", "mode": "Hybrid", "status": "active", "join": _days_ago(1180),
        "ctc": 1500000, "location": "Bengaluru", "dob": _dob(27, 1, 26),
        "bio": "Rohan turns dense dashboards into calm, fast interfaces. He is the reason our design system has such good keyboard shortcuts.",
    },
    {
        "key": "kabir", "first": "Kabir", "last": "Singh", "dept": "ENG", "designation": "DevOps Engineer",
        "manager": "arjun", "type": "Full-time", "mode": "Remote", "status": "active", "join": _days_ago(1270),
        "ctc": 1750000, "location": "Pune", "dob": _dob(31, 5, 17),
        "bio": "Kabir automates everything that can be automated and documents everything else. Uptime is his love language.",
    },
    {
        "key": "ananya", "first": "Ananya", "last": "Rao", "dept": "ENG", "designation": "QA Engineer",
        "manager": "arjun", "type": "Full-time", "mode": "On-site", "status": "active", "join": _days_ago(820),
        "ctc": 1100000, "location": "Bengaluru", "dob": _dob(26, 8, 30),
        "bio": "Ananya finds the edge case everyone else missed, then writes the test that makes sure it never comes back.",
    },
    {
        "key": "meera", "first": "Meera", "last": "Krishnan", "dept": "ENG", "designation": "Data Engineer",
        "manager": "arjun", "type": "Full-time", "mode": "Hybrid", "status": "active", "join": _days_ago(700),
        "ctc": 1450000, "location": "Chennai", "dob": _dob(29, 3, 12),
        "bio": "Meera builds the pipelines that power our insights. She is happiest when a messy dataset finally makes sense.",
    },
    {
        "key": "siddharth", "first": "Siddharth", "last": "Joshi", "dept": "ENG", "designation": "Software Engineer",
        "manager": "arjun", "type": "Full-time", "mode": "On-site", "status": "probation", "join": _days_ago(46),
        "ctc": 1050000, "location": "Bengaluru", "dob": _dob(24, 6, 8),
        "bio": "Siddharth joined recently from a fintech startup and is already shipping improvements to the notifications service.",
    },
    {
        "key": "neel", "first": "Neel", "last": "Verma", "dept": "ENG", "designation": "Engineering Intern",
        "manager": "arjun", "type": "Intern", "mode": "On-site", "status": "probation", "join": _days_ago(72),
        "ctc": 420000, "location": "Bengaluru", "dob": _dob(22, 10, 21),
        "bio": "Neel is a final-year CS student working with the platform team on developer tooling and internal docs.",
    },
    # Product & Design
    {
        "key": "kavya", "first": "Kavya", "last": "Nair", "dept": "PRD", "designation": "Product Design Lead",
        "manager": None, "type": "Full-time", "mode": "Hybrid", "status": "active", "join": _days_ago(1870),
        "ctc": 2500000, "location": "Bengaluru", "dob": _dob(34, 2, 19),
        "bio": "Kavya leads product and design as one craft. She asks 'what problem are we actually solving?' more than any other question.",
    },
    {
        "key": "ishaan", "first": "Ishaan", "last": "Bhatia", "dept": "PRD", "designation": "Product Manager",
        "manager": "kavya", "type": "Full-time", "mode": "Hybrid", "status": "active", "join": _days_ago(1210),
        "ctc": 1800000, "location": "Bengaluru", "dob": _dob(31, 12, 2),
        "bio": "Ishaan works at the intersection of customer research and roadmap planning. He keeps the team focused on outcomes, not output.",
    },
    {
        "key": "tara", "first": "Tara", "last": "Menon", "dept": "PRD", "designation": "UX Researcher",
        "manager": "kavya", "type": "Full-time", "mode": "Remote", "status": "active", "join": _days_ago(840),
        "ctc": 1200000, "location": "Bengaluru", "dob": _dob(28, 4, 6),
        "bio": "Tara talks to customers every week and turns what she hears into sharp, shareable insights for the product team.",
    },
    {
        "key": "zoya", "first": "Zoya", "last": "Khan", "dept": "PRD", "designation": "Product Designer",
        "manager": "kavya", "type": "Full-time", "mode": "On-site", "status": "active", "join": _days_ago(520),
        "ctc": 1100000, "location": "Bengaluru", "dob": _dob(26, 7, 24),
        "bio": "Zoya sweats the small details — empty states, microcopy and motion — that make a product feel genuinely thoughtful.",
    },
    {
        "key": "aarav", "first": "Aarav", "last": "Nair", "dept": "PRD", "designation": "Senior Product Designer",
        "manager": "kavya", "type": "Full-time", "mode": "Hybrid", "status": "active",
        "join": _anniversary_join(3, 5), "ctc": 1650000, "location": "Bengaluru", "dob": _birthday_within(29, 4),
        "bio": "Aarav shapes the PeopleDesk-style workflows across Arka's admin experience. He sketches on paper first and prototypes with real data.",
    },
    # Finance
    {
        "key": "suresh", "first": "Suresh", "last": "Iyengar", "dept": "FIN", "designation": "Finance Controller",
        "manager": None, "type": "Full-time", "mode": "On-site", "status": "active", "join": _days_ago(2880),
        "ctc": 2600000, "location": "Chennai", "dob": _dob(44, 9, 2),
        "bio": "Suresh keeps Arka's books clean and forecasts honest. He is the calm voice in every budget conversation.",
    },
    {
        "key": "lakshmi", "first": "Lakshmi", "last": "Subramanian", "dept": "FIN", "designation": "Payroll Specialist",
        "manager": "suresh", "type": "Full-time", "mode": "Hybrid", "status": "active", "join": _days_ago(1750),
        "ctc": 1250000, "location": "Chennai", "dob": _birthday_within(33, 22),
        "bio": "Lakshmi runs payroll for every Arka teammate and treats confidentiality as a core craft. Offline, she is a Carnatic music learner.",
    },
    {
        "key": "ritika", "first": "Ritika", "last": "Bansal", "dept": "FIN", "designation": "Financial Analyst",
        "manager": "suresh", "type": "Full-time", "mode": "On-site", "status": "active", "join": _days_ago(690),
        "ctc": 1050000, "location": "Chennai", "dob": _dob(27, 11, 19),
        "bio": "Ritika builds the models behind our annual plan and enjoys a good variance analysis on a Monday morning.",
    },
    # Sales & Growth
    {
        "key": "rakesh", "first": "Rakesh", "last": "Malhotra", "dept": "SLS", "designation": "VP Sales",
        "manager": None, "type": "Full-time", "mode": "On-site", "status": "active", "join": _days_ago(2160),
        "ctc": 3000000, "location": "Mumbai", "dob": _dob(42, 3, 28),
        "bio": "Rakesh builds long-term customer relationships first and thinks about pipeline second. He still makes time for every renewal call.",
    },
    {
        "key": "sneha", "first": "Sneha", "last": "Kapoor", "dept": "SLS", "designation": "Account Executive",
        "manager": "rakesh", "type": "Full-time", "mode": "Hybrid", "status": "active", "join": _days_ago(1420),
        "ctc": 1300000, "location": "Mumbai", "dob": _dob(30, 8, 11),
        "bio": "Sneha partners with mid-market schools and businesses to roll out Arka. She is known for her crisp discovery notes.",
    },
    {
        "key": "aditya", "first": "Aditya", "last": "Kulkarni", "dept": "SLS", "designation": "Growth Marketing Manager",
        "manager": "rakesh", "type": "Full-time", "mode": "Hybrid", "status": "active", "join": _days_ago(1000),
        "ctc": 1550000, "location": "Mumbai", "dob": _dob(32, 6, 15),
        "bio": "Aditya looks after campaigns, events and the Arka community. He loves a sharp landing page and a good podcast recommendation.",
    },
    {
        "key": "farhan", "first": "Farhan", "last": "Sheikh", "dept": "SLS", "designation": "Sales Development Representative",
        "manager": "rakesh", "type": "Full-time", "mode": "On-site", "status": "active", "join": _days_ago(610),
        "ctc": 750000, "location": "Mumbai", "dob": _dob(25, 10, 5),
        "bio": "Farhan is usually the first voice a prospective customer hears from Arka. He keeps a running list of the best chai spots near every client.",
    },
    {
        "key": "karan", "first": "Karan", "last": "Bedi", "dept": "SLS", "designation": "Account Executive",
        "manager": "rakesh", "type": "Full-time", "mode": "On-site", "status": "inactive", "join": _days_ago(1220),
        "exit": _days_ago(46), "ctc": 1200000, "location": "Mumbai", "dob": _dob(31, 5, 23),
        "bio": "Karan was part of the Sales & Growth team until November. His accounts were transitioned to Sneha and Rakesh.",
    },
    # Customer Success
    {
        "key": "nandini", "first": "Nandini", "last": "Reddy", "dept": "CSM", "designation": "Head of Customer Success",
        "manager": None, "type": "Full-time", "mode": "Hybrid", "status": "active", "join": _days_ago(2190),
        "ctc": 2300000, "location": "Hyderabad", "dob": _dob(39, 4, 14),
        "bio": "Nandini's team makes sure every Arka customer reaches their first win quickly and keeps compounding it.",
    },
    {
        "key": "manish", "first": "Manish", "last": "Gupta", "dept": "CSM", "designation": "Customer Success Manager",
        "manager": "nandini", "type": "Full-time", "mode": "Remote", "status": "active", "join": _days_ago(1480),
        "ctc": 1250000, "location": "Hyderabad", "dob": _dob(33, 2, 7),
        "bio": "Manish looks after a portfolio of enterprise customers and runs the monthly customer office hours.",
    },
    {
        "key": "pooja", "first": "Pooja", "last": "Hegde", "dept": "CSM", "designation": "Support Specialist",
        "manager": "nandini", "type": "Full-time", "mode": "On-site", "status": "active", "join": _days_ago(470),
        "ctc": 700000, "location": "Hyderabad", "dob": _dob(26, 1, 18),
        "bio": "Pooja is the calm, clear voice on the support desk. She writes help articles as she solves problems so the next person has an answer.",
    },
    # Operations
    {
        "key": "deepak", "first": "Deepak", "last": "Chauhan", "dept": "OPS", "designation": "IT & Operations Manager",
        "manager": None, "type": "Full-time", "mode": "On-site", "status": "active", "join": _days_ago(1890),
        "ctc": 1650000, "location": "Bengaluru", "dob": _birthday_within(38, 9),
        "bio": "Deepak looks after the Bengaluru office, laptops, access and everything else that lets the team work without friction.",
    },
    {
        "key": "simran", "first": "Simran", "last": "Kaur", "dept": "OPS", "designation": "Executive Assistant",
        "manager": "deepak", "type": "Full-time", "mode": "On-site", "status": "active", "join": _days_ago(870),
        "ctc": 700000, "location": "Bengaluru", "dob": _birthday_within(27, 17),
        "bio": "Simran supports the leadership team with scheduling, travel and offsites. If something needs to happen, she has probably already organised it.",
    },
]


# ---------------------------------------------------------------------------
# Seeding
# ---------------------------------------------------------------------------


def seed_database(db, demo: bool = True) -> None:
    """Populate a freshly initialised database with people, leave, attendance and payroll."""
    today_date = date.today()
    rng = random.Random(20261218)

    # --- Departments ------------------------------------------------------
    dept_ids: dict[str, int] = {}
    for dept in DEPARTMENTS:
        cur = db.execute(
            "INSERT INTO departments (name, code, description, color) VALUES (?, ?, ?, ?)",
            (dept["name"], dept["code"], dept["description"], dept["color"]),
        )
        dept_ids[dept["code"]] = cur.lastrowid

    # --- Employees --------------------------------------------------------
    emp_ids: dict[str, int] = {}
    for idx, emp in enumerate(EMPLOYEES, start=1):
        email = f"{emp['first'].lower()}.{emp['last'].lower()}@arkalabs.test"
        if emp["key"] == "aarav":
            work_email = "aarav.nair@arkalabs.test"
        else:
            work_email = email
        phone = _phone(rng)
        emergency_name = rng.choice([
            "Sunita", "Ramesh", "Anita", "Vijay", "Kavita", "Mohan", "Shalini", "Prakash",
        ]) + " " + emp["last"]
        cur = db.execute(
            """INSERT INTO employees (emp_code, first_name, last_name, email, phone, date_of_birth, address,
                                      department_id, designation, employment_type, work_mode, status,
                                      join_date, exit_date, annual_ctc, location, bio, emergency_name, emergency_phone)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                f"PD-{idx:03d}", emp["first"], emp["last"], work_email, phone, emp["dob"],
                f"{rng.randint(1, 120)}, {rng.choice(['Indiranagar', 'Koramangala', 'HSR Layout', 'Bandra West', 'Adyar', 'Gachibowli', 'Baner'])}, {emp['location']}",
                dept_ids[emp["dept"]], emp["designation"], emp["type"], emp["mode"], emp["status"],
                emp["join"], emp.get("exit"), emp["ctc"], emp["location"], emp["bio"],
                emergency_name, _phone(rng),
            ),
        )
        emp_ids[emp["key"]] = cur.lastrowid

    for emp in EMPLOYEES:
        if emp["manager"]:
            db.execute(
                "UPDATE employees SET manager_id = ? WHERE id = ?",
                (emp_ids[emp["manager"]], emp_ids[emp["key"]]),
            )
    for dept in DEPARTMENTS:
        db.execute("UPDATE departments SET head_id = ? WHERE id = ?", (emp_ids[dept["head_key"]], dept_ids[dept["code"]]))

    # --- Login accounts ---------------------------------------------------
    admin_hash = generate_password_hash(DEMO_ADMIN_PASSWORD)
    employee_hash = generate_password_hash(DEMO_EMPLOYEE_PASSWORD)
    default_hash = generate_password_hash(DEFAULT_EMPLOYEE_PASSWORD)
    db.execute(
        "INSERT INTO users (email, password_hash, role, employee_id) VALUES (?, ?, 'admin', ?)",
        (DEMO_ADMIN_EMAIL, admin_hash, emp_ids["priya"]),
    )
    for emp in EMPLOYEES:
        if emp["status"] == "inactive":
            continue
        work_email = f"{emp['first'].lower()}.{emp['last'].lower()}@arkalabs.test"
        if emp["key"] == "priya":
            continue
        if emp["key"] == "aarav":
            db.execute(
                "INSERT INTO users (email, password_hash, role, employee_id) VALUES (?, ?, 'employee', ?)",
                (DEMO_EMPLOYEE_EMAIL, employee_hash, emp_ids["aarav"]),
            )
        else:
            db.execute(
                "INSERT INTO users (email, password_hash, role, employee_id) VALUES (?, ?, 'employee', ?)",
                (work_email, default_hash, emp_ids[emp["key"]]),
            )

    # --- Leave types & balances ------------------------------------------
    leave_type_ids: dict[str, int] = {}
    for lt in LEAVE_TYPES:
        cur = db.execute(
            "INSERT INTO leave_types (name, code, annual_quota, paid, color, description) VALUES (?, ?, ?, ?, ?, ?)",
            (lt["name"], lt["code"], lt["annual_quota"], lt["paid"], lt["color"], lt["description"]),
        )
        leave_type_ids[lt["code"]] = cur.lastrowid
    for emp_id in emp_ids.values():
        ensure_leave_balances(db, emp_id, today_date.year)

    # --- Leave requests ---------------------------------------------------
    active_keys = [e["key"] for e in EMPLOYEES if e["status"] in ("active", "probation")]
    priya_id = emp_ids["priya"]

    def add_leave(key, type_code, start: date, end: date, reason: str, status: str,
                  created_days_before: int, review_note: str | None = None,
                  reviewed_days_before: int | None = None):
        days = working_days_between(start, end)
        if days <= 0:
            return None
        created_dt = datetime.combine(today_date - timedelta(days=created_days_before), time(10, 15))
        reviewed_at = None
        reviewed_by = None
        if status != "pending":
            reviewed_by = priya_id
            reviewed_at = datetime.combine(
                today_date - timedelta(days=reviewed_days_before if reviewed_days_before is not None else max(created_days_before - 1, 0)),
                time(15, 30),
            ).strftime("%Y-%m-%d %H:%M:%S")
        db.execute(
            """INSERT INTO leave_requests (employee_id, leave_type_id, start_date, end_date, days, reason,
                                           status, reviewed_by, review_note, created_at, reviewed_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                emp_ids[key], leave_type_ids[type_code], start.isoformat(), end.isoformat(), float(days),
                reason, status, reviewed_by, review_note, created_dt.strftime("%Y-%m-%d %H:%M:%S"), reviewed_at,
            ),
        )
        if status == "approved":
            ensure_leave_balances(db, emp_ids[key], start.year)
            db.execute(
                """UPDATE leave_balances SET used = used + ?
                   WHERE employee_id = ? AND leave_type_id = ? AND year = ?""",
                (float(days), emp_ids[key], leave_type_ids[type_code], start.year),
            )
        return days

    def has_overlap(key, start: date, end: date) -> bool:
        return db.execute(
            """SELECT 1 FROM leave_requests WHERE employee_id = ? AND status IN ('approved', 'pending')
               AND start_date <= ? AND end_date >= ? LIMIT 1""",
            (emp_ids[key], end.isoformat(), start.isoformat()),
        ).fetchone() is not None

    # Past approved leave (also populates used balances and attendance history)
    past_reasons = {
        "AL": ["Family wedding in Jaipur", "A long weekend in Coorg", "Visiting parents for the week", "Diwali break with family"],
        "SL": ["Viral fever and rest", "Recovering from a migraine", "Dental procedure and recovery", "Food poisoning — doctor advised rest"],
        "CL": ["Apartment move and handover", "School admission visit for my daughter", "Passport appointment", "Family function at home"],
    }
    skip_random = {"kabir", "farhan"}
    for key in active_keys:
        if key in skip_random:
            continue
        if rng.random() > 0.62:
            continue
        type_code = rng.choices(["AL", "SL", "CL"], weights=[0.48, 0.30, 0.22], k=1)[0]
        day_count = rng.choice([1, 1, 2])
        offset = rng.randint(14, 52)
        start = today_date - timedelta(days=offset)
        start = _next_weekday(start)
        end = _add_working_days(start, day_count)
        if end >= today_date - timedelta(days=2):
            start = start - timedelta(days=9)
            start = _next_weekday(start)
            end = _add_working_days(start, day_count)
        if has_overlap(key, start, end):
            continue
        days = working_days_between(start, end)
        allocated = {"AL": 24, "SL": 12, "CL": 8}[type_code]
        balance_row = db.execute(
            "SELECT lb.used FROM leave_balances lb JOIN leave_types lt ON lt.id = lb.leave_type_id WHERE lb.employee_id = ? AND lt.code = ? AND lb.year = ?",
            (emp_ids[key], type_code, start.year),
        ).fetchone()
        used = balance_row["used"] if balance_row else 0
        if used + days > allocated:
            continue
        add_leave(
            key, type_code, start, end, rng.choice(past_reasons[type_code]), "approved",
            created_days_before=(today_date - start).days + rng.randint(5, 12),
            reviewed_days_before=(today_date - start).days + 3,
        )

    # Farhan's unpaid leave (gives payroll a realistic LOP line in a past run)
    lop_start = _next_weekday(today_date - timedelta(days=38))
    lop_end = _add_working_days(lop_start, 2)
    if lop_end < today_date:
        add_leave(
            "farhan", "LOP", lop_start, lop_end,
            "Extended personal travel beyond available paid leave", "approved",
            created_days_before=(today_date - lop_start).days + 9,
            reviewed_days_before=(today_date - lop_start).days + 6,
            review_note="Approved as unpaid leave.",
        )

    # Kabir's declined request in the past
    kabir_req_start = _next_weekday(today_date - timedelta(days=24))
    add_leave(
        "kabir", "CL", kabir_req_start, kabir_req_start,
        "Personal errand during release week", "rejected",
        created_days_before=26, reviewed_days_before=25,
        review_note="Release week — let's find a quieter week.",
    )

    # Today's approved leave (so “On leave” shows up on the dashboard)
    nandini_end = _add_working_days(today_date, 2)
    add_leave(
        "nandini", "AL", today_date, nandini_end,
        "Family function in Hyderabad", "approved",
        created_days_before=9, reviewed_days_before=7,
        review_note="Enjoy the break — Manish will cover check-ins.",
    )
    add_leave(
        "zoya", "CL", today_date, today_date,
        "Personal work at home", "approved",
        created_days_before=4, reviewed_days_before=3,
    )

    # Upcoming approved requests
    tara_start = _next_weekday(today_date + timedelta(days=24))
    add_leave(
        "tara", "AL", tara_start, _add_working_days(tara_start, 3),
        "A short writing retreat in Pondicherry", "approved",
        created_days_before=6, reviewed_days_before=4,
    )

    # Pending approvals — the admin queue
    aarav_start = _next_weekday(today_date + timedelta(days=11))
    add_leave(
        "aarav", "AL", aarav_start, _add_working_days(aarav_start, 3),
        "Family trip to Munnar — flights are booked.", "pending", created_days_before=1,
    )
    rohan_start = _next_weekday(today_date + timedelta(days=4))
    add_leave(
        "rohan", "SL", rohan_start, rohan_start,
        "Scheduled dental procedure and recovery.", "pending", created_days_before=0,
    )
    sneha_start = _next_weekday(today_date + timedelta(days=8))
    add_leave(
        "sneha", "CL", sneha_start, _add_working_days(sneha_start, 2),
        "Moving to a new apartment.", "pending", created_days_before=1,
    )
    ishaan_start = _next_weekday(today_date + timedelta(days=19))
    add_leave(
        "ishaan", "AL", ishaan_start, _add_working_days(ishaan_start, 4),
        "Traveling home for a family celebration.", "pending", created_days_before=2,
    )

    # Cancelled request example
    aditya_start = _next_weekday(today_date + timedelta(days=30))
    add_leave(
        "aditya", "AL", aditya_start, _add_working_days(aditya_start, 2),
        "Earlier plan for a long weekend", "cancelled", created_days_before=5,
    )

    # --- Attendance -------------------------------------------------------
    # Generate the last 60 calendar days (weekdays) plus today, even if today
    # happens to fall on a weekend, so the demo always has a live snapshot.
    start_day = today_date - timedelta(days=60)
    for offset in range(0, 61):
        day = start_day + timedelta(days=offset)
        if day.weekday() >= 5 and day != today_date:
            continue
        _generate_day_attendance(db, day, emp_ids, include_today=True)

    # --- Payroll history (last three completed months, paid) --------------
    history_months = previous_months(4, today_date)[:-1]
    for idx, ym in enumerate(history_months):
        year, month = map(int, ym.split("-"))
        month_start = date(year, month, 1)
        next_month = date(year + (month == 12), (month % 12) + 1, 1)
        month_end = next_month - timedelta(days=1)
        employees = db.execute(
            """SELECT id, annual_ctc FROM employees
               WHERE join_date <= ? AND (exit_date IS NULL OR exit_date >= ?)
               ORDER BY id""",
            (month_end.isoformat(), month_start.isoformat()),
        ).fetchall()
        processed_at = (datetime.combine(next_month, time(10, 20))).strftime("%Y-%m-%d %H:%M:%S")
        paid_at = (datetime.combine(next_month + timedelta(days=1), time(11, 5))).strftime("%Y-%m-%d %H:%M:%S")
        cur = db.execute(
            "INSERT INTO payroll_runs (month, status, processed_by, processed_at, paid_at) VALUES (?, 'paid', ?, ?, ?)",
            (ym, priya_id, processed_at, paid_at),
        )
        run_id = cur.lastrowid
        for emp in employees:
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

    # --- Announcements ----------------------------------------------------
    now = datetime.now()
    announcements = [
        (
            "Quarterly town hall & Values Awards",
            "Join us on the last Friday of the month at 4:00 PM in the Bengaluru atrium — remote teammates can hop on to the live stream. We'll look back at the quarter's wins, share what's next, and hand out the Values Awards. Add any questions to the shared doc by Thursday.",
            "Event", 1, (now - timedelta(days=1, hours=3)),
        ),
        (
            "Enhanced health cover for you and your family",
            "Our group health insurance now includes an annual wellness check-up, mental-health counselling sessions and enhanced parental cover. No action is needed — your updated e-card will be emailed this week. Ping Priya or Vikram if you'd like to add a dependant.",
            "Policy", 0, (now - timedelta(days=3, hours=5)),
        ),
        (
            "Winter steps challenge: form your team",
            "The People team is running a four-week step challenge starting Monday. Put together a team of four across departments — the top three teams win a long lunch on us. Register in the #wellbeing channel by Friday evening.",
            "Celebration", 0, (now - timedelta(days=5, hours=2)),
        ),
    ]
    for title, body, category, pinned, created_at in announcements:
        db.execute(
            "INSERT INTO announcements (title, body, category, author_id, pinned, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (title, body, category, priya_id, pinned, created_at.strftime("%Y-%m-%d %H:%M:%S")),
        )

    # --- Activity feed ----------------------------------------------------
    recent_activities = [
        (emp_ids["rohan"], "leave", "Rohan Iyer requested 1 day of Sick Leave", now - timedelta(hours=2)),
        (emp_ids["aarav"], "leave", "Aarav Nair requested 3 days of Annual Leave (family trip to Munnar)", now - timedelta(days=1, hours=1)),
        (priya_id, "announcement", "New notice posted: Quarterly town hall & Values Awards", now - timedelta(days=1, hours=3)),
        (priya_id, "employee", "Siddharth Joshi joined Engineering as Software Engineer", now - timedelta(days=46)),
        (emp_ids["arjun"], "attendance", "Arjun Mehta clocked in (in office)", now - timedelta(hours=5)),
        (priya_id, "payroll", "Last month's payroll was marked as paid", now - timedelta(days=12)),
        (priya_id, "leave", "Nandini Reddy's Annual Leave request was approved", now - timedelta(days=7)),
    ]
    for actor_id, kind, text, when in recent_activities:
        log_activity(db, actor_id, kind, text, when.strftime("%Y-%m-%d %H:%M:%S"))

    db.commit()


def _generate_day_attendance(db, day: date, emp_ids: dict[str, int] | None = None, include_today: bool = True) -> int:
    """Insert deterministic attendance for every eligible employee on a date.

    Existing records are left untouched. Employees on approved leave get an
    on_leave record. The demo employee (Aarav) is intentionally left unmarked
    on today's date so clock-in can be tried out.
    """
    day_iso = day.isoformat()
    today_date = date.today()
    is_today = day == today_date
    if is_today and not include_today:
        return 0

    # Skip dates that already have attendance rows.
    existing = db.execute("SELECT COUNT(*) FROM attendance WHERE work_date = ?", (day_iso,)).fetchone()[0]
    if existing:
        return 0

    employees = db.execute(
        """SELECT id, emp_code, first_name, last_name, status, join_date, exit_date, department_id
           FROM employees WHERE status IN ('active', 'probation') ORDER BY id"""
    ).fetchall()
    leave_rows = db.execute(
        """SELECT lr.employee_id, lr.start_date, lr.end_date, lt.name AS leave_name
           FROM leave_requests lr JOIN leave_types lt ON lt.id = lr.leave_type_id
           WHERE lr.status = 'approved' AND lr.start_date <= ? AND lr.end_date >= ?""",
        (day_iso, day_iso),
    ).fetchall()
    leave_by_emp = {r["employee_id"]: r["leave_name"] for r in leave_rows}

    demo_employee_id = None
    if emp_ids and "aarav" in emp_ids:
        demo_employee_id = emp_ids["aarav"]
    else:
        row = db.execute(
            "SELECT employee_id FROM users WHERE email = ?", (DEMO_EMPLOYEE_EMAIL,)
        ).fetchone()
        if row:
            demo_employee_id = row["employee_id"]

    inserted = 0
    for emp in employees:
        if emp["join_date"] > day_iso:
            continue
        if emp["exit_date"] and emp["exit_date"] < day_iso:
            continue
        if is_today and demo_employee_id is not None and emp["id"] == demo_employee_id:
            continue

        if emp["id"] in leave_by_emp:
            db.execute(
                """INSERT OR IGNORE INTO attendance (employee_id, work_date, check_in, check_out, status, notes)
                   VALUES (?, ?, NULL, NULL, 'on_leave', ?)""",
                (emp["id"], day_iso, leave_by_emp[emp["id"]]),
            )
            inserted += 1
            continue

        rng = random.Random(emp["id"] * 100003 + day.toordinal() * 97)
        roll = rng.random()
        if roll < 0.80:
            status = "present"
        elif roll < 0.90:
            status = "remote"
        elif roll < 0.95:
            status = "late"
        elif roll < 0.985:
            status = "half_day"
        else:
            status = "absent"

        check_in = check_out = None
        if status == "present":
            check_in = _minutes_to_hm(8 * 60 + 45 + rng.randint(0, 39))
        elif status == "remote":
            check_in = _minutes_to_hm(8 * 60 + 50 + rng.randint(0, 45))
        elif status == "late":
            check_in = _minutes_to_hm(9 * 60 + 36 + rng.randint(0, 44))
        elif status == "half_day":
            check_in = _minutes_to_hm(9 * 60 + rng.randint(0, 20))

        if check_in is not None:
            if status == "half_day":
                work_minutes = 4 * 60 + rng.randint(30, 70)
            else:
                work_minutes = 8 * 60 + 45 + rng.randint(0, 40)
            if is_today:
                # Some teammates have already wrapped up; most are still in.
                if rng.random() < 0.58:
                    check_in_minutes = _hm_to_minutes(check_in)
                    check_out = _minutes_to_hm(min(check_in_minutes + work_minutes + 60, 23 * 60 + 30))
            else:
                check_in_minutes = _hm_to_minutes(check_in)
                # Add the break back because hours_between deducts an hour over 6h.
                check_out = _minutes_to_hm(check_in_minutes + work_minutes + 60)

        db.execute(
            """INSERT OR IGNORE INTO attendance (employee_id, work_date, check_in, check_out, status, notes)
               VALUES (?, ?, ?, ?, ?, NULL)""",
            (emp["id"], day_iso, check_in, check_out, status),
        )
        inserted += 1
    return inserted


def _minutes_to_hm(minutes: int) -> str:
    minutes = max(0, min(int(minutes), 23 * 60 + 59))
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _hm_to_minutes(value: str) -> int:
    hh, mm = map(int, value.split(":"))
    return hh * 60 + mm


def ensure_demo_attendance(db, demo: bool = True) -> None:
    """Backfill attendance up to today so a persisted demo workspace stays fresh."""
    if not demo:
        return
    today_date = date.today()
    max_date_row = db.execute("SELECT MAX(work_date) AS d FROM attendance").fetchone()
    if max_date_row is None or max_date_row["d"] is None:
        return
    try:
        last_date = date.fromisoformat(max_date_row["d"])
    except ValueError:
        return
    if last_date >= today_date:
        # Make sure a row exists for today if the database was seeded earlier.
        existing_today = db.execute(
            "SELECT COUNT(*) FROM attendance WHERE work_date = ?", (today_date.isoformat(),)
        ).fetchone()[0]
        if existing_today:
            return
        last_date = today_date - timedelta(days=1)
    start = max(last_date + timedelta(days=1), today_date - timedelta(days=31))
    cursor = start
    inserted_total = 0
    while cursor <= today_date:
        if cursor.weekday() < 5 or cursor == today_date:
            inserted_total += _generate_day_attendance(db, cursor, include_today=True)
        cursor += timedelta(days=1)
    if inserted_total:
        db.commit()
