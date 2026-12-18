"""Shared helpers for the PeopleDesk test-suite.

Every test gets its own throw-away copy of a freshly seeded SQLite database,
so tests never touch the demo database in ``instance/`` and never depend on
each other's mutations.
"""
from __future__ import annotations

import csv
import html
import io
import re
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from ems import create_app

ADMIN_EMAIL = "admin@peopledesk.test"
ADMIN_PASSWORD = "Admin@123"
EMPLOYEE_EMAIL = "employee@peopledesk.test"
EMPLOYEE_PASSWORD = "Employee@123"
DEFAULT_PASSWORD = "Welcome@123"
TEST_SECRET = "test-secret-key"

CSRF_RE = re.compile(r'name="_csrf_token"[^>]*value="([^"]+)"')


def csrf_from_html(text: str) -> str | None:
    match = CSRF_RE.search(text)
    return match.group(1) if match else None


def next_weekday(start: date) -> date:
    """Return ``start`` if it is a weekday, otherwise the following Monday."""
    while start.weekday() >= 5:
        start += timedelta(days=1)
    return start


def add_workdays(start: date, count: int) -> date:
    """Date of the ``count``-th weekday on or after ``start`` (1-based)."""
    current = next_weekday(start)
    seen = 0
    while True:
        if current.weekday() < 5:
            seen += 1
            if seen == count:
                return current
        current += timedelta(days=1)


def future_span(workdays: int = 1, offset_days: int = 7) -> tuple[date, date]:
    """A contiguous weekday span in the future (same calendar year)."""
    start = next_weekday(date.today() + timedelta(days=offset_days))
    return start, add_workdays(start, workdays)


def parse_csv(data: bytes) -> list[list[str]]:
    text = data.decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text)))


class PeopleDeskTestCase(unittest.TestCase):
    """Base class: isolated seeded database + Flask test client per test."""

    @classmethod
    def setUpClass(cls):
        cls._tmp_dir = tempfile.mkdtemp(prefix="peopledesk-tests-")
        cls._template_db = str(Path(cls._tmp_dir) / "template.sqlite")
        # Build (and seed) the template database exactly once per class.
        create_app({
            "TESTING": True,
            "DATABASE": cls._template_db,
            "SECRET_KEY": TEST_SECRET,
            "DEMO": True,
        })

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp_dir, ignore_errors=True)

    def setUp(self):
        name = self.id().split(".")[-1]
        self.db_path = str(Path(self._tmp_dir) / f"{name}-{id(self)}.sqlite")
        shutil.copyfile(self._template_db, self.db_path)
        self.app = create_app({
            "TESTING": True,
            "DATABASE": self.db_path,
            "SECRET_KEY": TEST_SECRET,
            "DEMO": False,
        })
        self.client = self.app.test_client()

    # -- database helpers ---------------------------------------------------
    def db(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def query(self, sql: str, params=()):
        with closing(self.db()) as conn:
            return conn.execute(sql, params).fetchall()

    def scalar(self, sql: str, params=()):
        with closing(self.db()) as conn:
            row = conn.execute(sql, params).fetchone()
            return row[0] if row is not None else None

    def execute(self, sql: str, params=()):
        with closing(self.db()) as conn:
            cursor = conn.execute(sql, params)
            conn.commit()
            return cursor.lastrowid

    # -- HTTP helpers -------------------------------------------------------
    def token(self, client=None, path: str = "/account") -> str:
        client = client or self.client
        response = client.get(path)
        self.assertEqual(response.status_code, 200, f"GET {path} failed while reading a CSRF token")
        token = csrf_from_html(response.get_data(as_text=True))
        self.assertIsNotNone(token, f"No CSRF token found on {path}")
        return token

    def login(self, email=ADMIN_EMAIL, password=ADMIN_PASSWORD, client=None, next_url=None):
        client = client or self.client
        payload = {
            "email": email,
            "password": password,
            "_csrf_token": self.token(client=client, path="/login"),
        }
        if next_url:
            payload["next"] = next_url
        return client.post("/login", data=payload)

    def login_admin(self, client=None):
        response = self.login(ADMIN_EMAIL, ADMIN_PASSWORD, client=client)
        self.assertEqual(response.status_code, 302, "admin login failed")
        return response

    def login_employee(self, email=EMPLOYEE_EMAIL, password=EMPLOYEE_PASSWORD, client=None):
        response = self.login(email, password, client=client)
        self.assertEqual(response.status_code, 302, f"login failed for {email}")
        return response

    def logout(self, client=None):
        client = client or self.client
        return client.post("/logout", data={"_csrf_token": self.token(client=client)})

    def post(self, path: str, data=None, client=None, follow_redirects=False, headers=None, csrf=True):
        client = client or self.client
        payload = dict(data or {})
        if csrf and "_csrf_token" not in payload:
            payload["_csrf_token"] = self.token(client=client)
        return client.post(path, data=payload, follow_redirects=follow_redirects, headers=headers)

    def get_text(self, path: str, client=None) -> str:
        client = client or self.client
        response = client.get(path)
        self.assertEqual(response.status_code, 200, f"GET {path} returned {response.status_code}")
        return html.unescape(response.get_data(as_text=True))

    def get_main(self, path: str, client=None) -> str:
        """Unescaped HTML of the page's <main> region (excludes nav/user chrome)."""
        text = self.get_text(path, client=client)
        match = re.search(r"<main\b.*?</main>", text, re.S)
        self.assertIsNotNone(match, f"No <main> region on {path}")
        return match.group(0)

    def assertFlash(self, response, *fragments):
        text = html.unescape(response.get_data(as_text=True))
        for fragment in fragments:
            self.assertTrue(fragment in text, f"Expected flash text {fragment!r} was not found in the response")

    # -- domain helpers -----------------------------------------------------
    def employee_id(self, email: str) -> int:
        value = self.scalar("SELECT id FROM employees WHERE email = ?", (email,))
        self.assertIsNotNone(value, f"No employee with email {email}")
        return value

    def leave_type_id(self, code: str) -> int:
        return self.scalar("SELECT id FROM leave_types WHERE code = ?", (code,))

    def other_active_user(self):
        """An active, non-demo employee who can sign in with the default password."""
        rows = self.query(
            """SELECT u.email, u.employee_id, e.first_name, e.last_name
               FROM users u JOIN employees e ON e.id = u.employee_id
               WHERE u.role = 'employee' AND e.status = 'active'
                 AND u.email NOT IN (?, ?)
               ORDER BY u.id LIMIT 1""",
            (EMPLOYEE_EMAIL, ADMIN_EMAIL),
        )
        self.assertTrue(rows, "expected a seeded active employee user")
        return rows[0]

    def find_free_span(self, employee_id: int, workdays: int, earliest: date | None = None, latest: date | None = None):
        """Find ``workdays`` weekdays in one calendar year that don't overlap a leave request."""
        cursor = next_weekday(earliest or (date.today() + timedelta(days=1)))
        latest = latest or (cursor + timedelta(days=400))
        while True:
            end = add_workdays(cursor, workdays)
            if end > latest:
                raise AssertionError(f"no free {workdays}-day span found for employee {employee_id}")
            if cursor.year == end.year:
                overlap = self.scalar(
                    """SELECT COUNT(*) FROM leave_requests
                       WHERE employee_id = ? AND status IN ('pending', 'approved')
                         AND start_date <= ? AND end_date >= ?""",
                    (employee_id, end.isoformat(), cursor.isoformat()),
                )
                if not overlap:
                    return cursor, end
            cursor += timedelta(days=1)
            while cursor.weekday() >= 5:
                cursor += timedelta(days=1)

    def employee_payload(self, employee_id: int, **overrides) -> dict:
        """Form payload that reproduces an existing employee in the edit form."""
        row = self.query("SELECT * FROM employees WHERE id = ?", (employee_id,))[0]
        role = self.scalar("SELECT role FROM users WHERE employee_id = ?", (employee_id,))
        data = {
            "first_name": row["first_name"],
            "last_name": row["last_name"],
            "email": row["email"],
            "phone": row["phone"] or "",
            "date_of_birth": row["date_of_birth"] or "",
            "location": row["location"] or "",
            "address": row["address"] or "",
            "designation": row["designation"],
            "department_id": str(row["department_id"] or ""),
            "manager_id": str(row["manager_id"] or ""),
            "employment_type": row["employment_type"],
            "work_mode": row["work_mode"],
            "status": row["status"],
            "join_date": row["join_date"],
            "exit_date": row["exit_date"] or "",
            "annual_ctc": f"{row['annual_ctc']:.0f}",
            "bio": row["bio"] or "",
            "emergency_name": row["emergency_name"] or "",
            "emergency_phone": row["emergency_phone"] or "",
        }
        if role == "admin":
            data["give_admin"] = "1"
        data.update(overrides)
        return data
