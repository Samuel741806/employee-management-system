"""Pure helper functions, seed data integrity and app-factory idempotency."""
from __future__ import annotations

import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from ems import create_app
from ems.db import is_database_ready
from ems.seed import DEPARTMENTS, EMPLOYEES, LEAVE_TYPES
from ems.services import format_days
from ems.utils import (
    compact_inr,
    compute_salary,
    format_hours,
    hours_between,
    initials,
    inr,
    is_strong_password,
    month_bounds,
    month_label,
    parse_date,
    parse_time,
    password_problem,
    safe_next,
    shift_month,
    time12,
    valid_month,
    working_days_between,
)
from tests.helpers import TEST_SECRET, PeopleDeskTestCase


class UtilsTests(unittest.TestCase):
    # -- payroll math -------------------------------------------------------
    def test_compute_salary_structure_for_mid_ctc(self):
        calc = compute_salary(1_200_000)
        self.assertEqual(calc["basic"], 50_000.00)
        self.assertEqual(calc["hra"], 20_000.00)
        self.assertEqual(calc["allowances"], 30_000.00)
        self.assertEqual(calc["gross"], 100_000.00)
        # PF is 12% of basic while basic is below the ₹15,000 wage ceiling.
        self.assertEqual(calc["pf"], 1_800.00)
        self.assertEqual(calc["tax"], 0.0)  # ₹12L is not above the TDS threshold
        self.assertEqual(calc["professional_tax"], 200.00)
        self.assertEqual(calc["leave_deduction"], 0.0)
        self.assertEqual(calc["net_pay"], 98_000.00)
        self.assertEqual(calc["working_days"], 22)
        self.assertEqual(calc["unpaid_leave_days"], 0.0)

    def test_compute_salary_pf_cap_and_tds_above_threshold(self):
        calc = compute_salary(2_400_000)
        self.assertEqual(calc["basic"], 100_000.00)
        self.assertEqual(calc["hra"], 40_000.00)
        self.assertEqual(calc["allowances"], 60_000.00)
        self.assertEqual(calc["gross"], 200_000.00)
        # PF = 12% of the ₹15,000 ceiling, not 12% of the ₹1,00,000 basic.
        self.assertEqual(calc["pf"], 1_800.00)
        self.assertEqual(calc["tax"], 16_000.00)  # 8% of monthly gross
        self.assertEqual(calc["professional_tax"], 200.00)
        self.assertEqual(calc["net_pay"], 182_000.00)

        # Just above ₹12L CTC attracts TDS; exactly ₹12L does not.
        self.assertEqual(compute_salary(1_200_000)["tax"], 0.0)
        just_over = compute_salary(1_200_001)
        self.assertGreater(just_over["tax"], 0)
        self.assertAlmostEqual(just_over["tax"], round(1_200_001 / 12 * 0.08, 2), places=2)

    def test_compute_salary_pf_cap_floor_and_allowance_rounding(self):
        # ₹6L: basic is above the ₹15,000 PF ceiling, so PF is capped at ₹1,800.
        calc = compute_salary(600_000)
        self.assertEqual(calc["basic"], 25_000.00)
        self.assertEqual(calc["pf"], 1_800.00)
        self.assertEqual(calc["tax"], 0.0)
        self.assertEqual(calc["net_pay"], 48_000.00)

        # Below the ceiling PF is 12% of basic: ₹3L CTC -> basic ₹12,500 -> PF ₹1,500.
        low = compute_salary(300_000)
        self.assertEqual(low["basic"], 12_500.00)
        self.assertEqual(low["hra"], 5_000.00)
        self.assertEqual(low["allowances"], 7_500.00)
        self.assertEqual(low["gross"], 25_000.00)
        self.assertEqual(low["pf"], 1_500.00)
        self.assertEqual(low["tax"], 0.0)
        self.assertEqual(low["net_pay"], 23_300.00)

        calc = compute_salary(1_650_000)
        self.assertEqual(calc["basic"], 68_750.00)
        self.assertEqual(calc["hra"], 27_500.00)
        self.assertEqual(calc["allowances"], 41_250.00)
        self.assertEqual(calc["gross"], 137_500.00)
        self.assertEqual(calc["pf"], 1_800.00)
        self.assertEqual(calc["tax"], 11_000.00)
        self.assertEqual(calc["net_pay"], 124_500.00)
        self.assertAlmostEqual(calc["basic"] + calc["hra"] + calc["allowances"], calc["gross"], places=2)

        # Odd CTCs still add up to the gross.
        odd = compute_salary(1_000_001)
        self.assertAlmostEqual(odd["basic"] + odd["hra"] + odd["allowances"], odd["gross"], places=2)
        self.assertEqual(odd["gross"], round(1_000_001 / 12.0, 2))

    def test_compute_salary_leave_deduction_is_prorated_over_22_days(self):
        calc = compute_salary(1_200_000, 2)
        expected_deduction = round(100_000 / 22 * 2, 2)  # 9090.91
        self.assertEqual(calc["leave_deduction"], expected_deduction)
        self.assertEqual(calc["unpaid_leave_days"], 2.0)
        self.assertEqual(calc["net_pay"], round(100_000 - 1_800 - 200 - expected_deduction, 2))

        # Deduction never exceeds gross, and negative day counts are ignored.
        huge = compute_salary(1_200_000, 60)
        self.assertEqual(huge["leave_deduction"], 100_000.00)
        self.assertEqual(compute_salary(1_200_000, -3)["leave_deduction"], 0.0)

        zero = compute_salary(0)
        self.assertEqual((zero["gross"], zero["pf"], zero["tax"], zero["professional_tax"], zero["net_pay"]), (0.0, 0.0, 0.0, 0.0, 0.0))
        self.assertEqual(compute_salary(None)["net_pay"], 0.0)

    # -- dates & working days -------------------------------------------------
    def test_hours_between_applies_break_only_over_six_hours(self):
        self.assertEqual(hours_between("09:00", "18:00"), 8.0)      # 9h less 1h break
        self.assertEqual(hours_between("09:00", "12:00"), 3.0)      # short day, no break
        self.assertEqual(hours_between("09:00", "15:00"), 6.0)      # exactly 6h, no break
        self.assertEqual(hours_between("09:00", "15:01"), 5.02)     # 6h01m less 1h = 5.0166 -> 5.02
        self.assertEqual(hours_between("09:15", "18:05"), 7.83)     # 8h50m less 1h
        self.assertEqual(hours_between("22:00", "06:00"), 7.0)      # overnight: 8h less 1h
        self.assertEqual(hours_between("09:00", "09:00"), 0.0)
        self.assertIsNone(hours_between(None, "18:00"))
        self.assertIsNone(hours_between("09:00", None))
        self.assertIsNone(hours_between("nine", "18:00"))
        self.assertIsNone(hours_between("25:00", "18:00"))

    def test_working_days_between_counts_weekdays_inclusively(self):
        monday = date(2024, 1, 1)  # a Monday
        self.assertEqual(working_days_between(monday, date(2024, 1, 1)), 1)
        self.assertEqual(working_days_between(monday, date(2024, 1, 5)), 5)   # Mon-Fri
        self.assertEqual(working_days_between(monday, date(2024, 1, 7)), 5)   # Mon-Sun
        self.assertEqual(working_days_between(monday, date(2024, 1, 8)), 6)   # Mon-Next Mon
        self.assertEqual(working_days_between(date(2024, 1, 6), date(2024, 1, 7)), 0)  # Sat-Sun
        self.assertEqual(working_days_between(date(2024, 1, 5), date(2024, 1, 1)), 0)  # reversed
        self.assertEqual(working_days_between(date(2024, 1, 1), date(2024, 12, 31)), 262)  # 2024 had 262 weekdays

    def test_date_helpers(self):
        self.assertEqual(parse_date("2026-12-18"), date(2026, 12, 18))
        self.assertEqual(parse_date("2026-12-18 09:30:00"), date(2026, 12, 18))
        self.assertEqual(parse_date(date(2026, 1, 2)), date(2026, 1, 2))
        self.assertIsNone(parse_date("18/12/2026"))
        self.assertIsNone(parse_date("2026-02-30"))
        self.assertIsNone(parse_date(""))
        self.assertIsNone(parse_date(None))

        self.assertEqual(shift_month("2026-01", -1), "2025-12")
        self.assertEqual(shift_month("2026-12", 1), "2027-01")
        self.assertEqual(shift_month("2026-01", 13), "2027-02")
        self.assertEqual(shift_month("2024-03", -1), "2024-02")
        self.assertEqual(month_label("2026-12"), "December 2026")
        self.assertEqual(month_bounds("2024-02"), (date(2024, 2, 1), date(2024, 2, 29)))
        self.assertEqual(month_bounds("2026-02"), (date(2026, 2, 1), date(2026, 2, 28)))

        current_ym = date.today().strftime("%Y-%m")
        self.assertEqual(valid_month("2026-07"), "2026-07")
        self.assertEqual(valid_month("2026-13"), current_ym)
        self.assertEqual(valid_month("2026-00"), current_ym)
        self.assertEqual(valid_month("nonsense"), current_ym)
        self.assertEqual(valid_month(None), current_ym)

    # -- formatting -----------------------------------------------------------
    def test_inr_and_compact_formatting(self):
        self.assertEqual(inr(1234567), "₹12,34,567")
        self.assertEqual(inr(50000, 2), "₹50,000.00")
        self.assertEqual(inr(1234.5, 2), "₹1,234.50")
        self.assertEqual(inr(0), "₹0")
        self.assertEqual(inr(-1500), "-₹1,500")
        self.assertEqual(inr(None), "₹0")

        self.assertEqual(compact_inr(1200000), "₹12.0L")
        self.assertEqual(compact_inr(150000000), "₹15.0Cr")
        self.assertEqual(compact_inr(45000), "₹45k")
        self.assertEqual(compact_inr(500), "₹500")

    def test_names_hours_days_and_times(self):
        self.assertEqual(initials("Priya Raghavan"), "PR")
        self.assertEqual(initials("Aarav Nair"), "AN")
        self.assertEqual(initials("madonna"), "MA")
        self.assertEqual(initials("Jean-Luc Picard"), "JP")
        self.assertEqual(initials(""), "?")
        self.assertEqual(initials("   "), "?")

        self.assertEqual(format_hours(8.0), "8h")
        self.assertEqual(format_hours(7.5), "7h 30m")
        self.assertEqual(format_hours(7.52), "7h 31m")
        self.assertEqual(format_hours(0.5), "30m")
        self.assertEqual(format_hours(0), "0m")
        self.assertEqual(format_hours(None), "—")

        self.assertEqual(format_days(1), "1 day")
        self.assertEqual(format_days(1.0), "1 day")
        self.assertEqual(format_days(2), "2 days")
        self.assertEqual(format_days(2.5), "2.5 days")
        self.assertEqual(format_days(0), "0 days")

        self.assertEqual(parse_time("9:15"), "09:15")
        self.assertEqual(parse_time("09:15"), "09:15")
        self.assertEqual(parse_time("23:59"), "23:59")
        self.assertIsNone(parse_time("24:00"))
        self.assertIsNone(parse_time("9:5"))
        self.assertIsNone(parse_time("noon"))
        self.assertIsNone(parse_time(""))
        self.assertIsNone(parse_time(None))
        self.assertEqual(time12("09:05"), "9:05 AM")
        self.assertEqual(time12("13:07"), "1:07 PM")
        self.assertEqual(time12("00:30"), "12:30 AM")
        self.assertEqual(time12("12:00"), "12:00 PM")
        self.assertEqual(time12(None), "—")

    # -- request & password helpers ---------------------------------------------
    def test_safe_next_blocks_external_and_malformed_targets(self):
        self.assertEqual(safe_next("/leave?status=pending", "/dashboard"), "/leave?status=pending")
        self.assertEqual(safe_next("/", "/dashboard"), "/")
        for bad in (
            None, "", "https://evil.example/phish", "//evil.example", "http://localhost/x",
            "/\\evil.example", "javascript:alert(1)", "leave", " /leave",
        ):
            self.assertEqual(safe_next(bad, "/dashboard"), "/dashboard", bad)

    def test_password_policy(self):
        self.assertTrue(is_strong_password("Welcome1"))
        self.assertTrue(is_strong_password("abc12345"))
        self.assertFalse(is_strong_password("short1"))
        self.assertFalse(is_strong_password("onlyletters"))
        self.assertFalse(is_strong_password("12345678"))
        self.assertFalse(is_strong_password(""))
        self.assertFalse(is_strong_password(None))

        problem = "Password must be at least 8 characters and include a letter and a number."
        self.assertEqual(password_problem("short1"), problem)
        self.assertEqual(password_problem("onlyletters"), problem)
        self.assertEqual(password_problem("12345678"), problem)
        self.assertIsNone(password_problem("Welcome1"))
        self.assertIsNone(password_problem("Welcome1", "Welcome1"))
        self.assertEqual(password_problem("Welcome1", "Welcome2"), "The two passwords do not match.")
        self.assertEqual(password_problem("abc", "abc"), problem)


class SeedAndFactoryTests(PeopleDeskTestCase):
    def test_seed_counts_match_definitions(self):
        self.assertEqual(len(DEPARTMENTS), 7)
        self.assertEqual(len(EMPLOYEES), 29)
        self.assertEqual(len(LEAVE_TYPES), 4)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM departments"), len(DEPARTMENTS))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM employees"), len(EMPLOYEES))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM leave_types"), len(LEAVE_TYPES))

        for status in ("active", "probation", "inactive"):
            expected = sum(1 for e in EMPLOYEES if e["status"] == status)
            actual = self.scalar("SELECT COUNT(*) FROM employees WHERE status = ?", (status,))
            self.assertEqual(actual, expected, status)
            self.assertGreater(expected, 0)

        # Every department has a head who is an active/probation employee in that department.
        heads = self.query(
            """SELECT d.name, d.head_id, e.department_id, e.status
               FROM departments d LEFT JOIN employees e ON e.id = d.head_id"""
        )
        self.assertEqual(len(heads), len(DEPARTMENTS))
        for row in heads:
            self.assertIsNotNone(row["head_id"], row["name"])
            self.assertEqual(row["department_id"], self.scalar("SELECT id FROM departments WHERE name = ?", (row["name"],)))
            self.assertIn(row["status"], ("active", "probation"))

        # Login accounts: one HR admin, one employee account per active/probation teammate;
        # inactive leavers have no login.
        self.assertEqual(
            self.scalar("SELECT COUNT(*) FROM users"),
            self.scalar("SELECT COUNT(*) FROM employees WHERE status IN ('active', 'probation')"),
        )
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM users WHERE role = 'admin'"), 1)
        self.assertEqual(
            self.scalar("SELECT COUNT(*) FROM users WHERE role = 'employee'"),
            self.scalar("SELECT COUNT(*) FROM employees WHERE status IN ('active', 'probation')") - 1,
        )
        karan = self.scalar("SELECT id FROM employees WHERE email = 'karan.bedi@arkalabs.test'")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM users WHERE employee_id = ?", (karan,)), 0)

        admin = self.query("SELECT u.role, e.email FROM users u JOIN employees e ON e.id = u.employee_id WHERE u.email = 'admin@peopledesk.test'")[0]
        self.assertEqual(admin["role"], "admin")
        self.assertEqual(admin["email"], "priya.raghavan@arkalabs.test")
        demo = self.query("SELECT u.role, e.email FROM users u JOIN employees e ON e.id = u.employee_id WHERE u.email = 'employee@peopledesk.test'")[0]
        self.assertEqual(demo["role"], "employee")
        self.assertEqual(demo["email"], "aarav.nair@arkalabs.test")

        # Passwords are stored as salted werkzeug hashes, never in plain text. The
        # seed pre-computes one salted hash per demo password (three in total) so
        # bootstrapping stays fast; each hash still verifies against its password.
        from werkzeug.security import check_password_hash

        from ems.seed import DEFAULT_EMPLOYEE_PASSWORD, DEMO_ADMIN_PASSWORD, DEMO_EMPLOYEE_PASSWORD

        users = self.query("SELECT email, password_hash FROM users")
        self.assertEqual(len({u["password_hash"] for u in users}), 3)
        by_email = {u["email"]: u["password_hash"] for u in users}
        demo_checks = {
            "admin@peopledesk.test": DEMO_ADMIN_PASSWORD,
            "employee@peopledesk.test": DEMO_EMPLOYEE_PASSWORD,
            "neha.kulkarni@arkalabs.test": DEFAULT_EMPLOYEE_PASSWORD,
        }
        for email, hash_value in by_email.items():
            self.assertTrue(hash_value.startswith(("scrypt:", "pbkdf2:")), email)
            for secret in (DEMO_ADMIN_PASSWORD, DEMO_EMPLOYEE_PASSWORD, DEFAULT_EMPLOYEE_PASSWORD):
                self.assertNotIn(secret, hash_value)
        for email, secret in demo_checks.items():
            self.assertTrue(check_password_hash(by_email[email], secret), email)
            self.assertFalse(check_password_hash(by_email[email], "NotThePassword1"), email)

    def test_seed_leave_balances_requests_and_today_attendance(self):
        year = date.today().year
        self.assertEqual(
            self.scalar("SELECT COUNT(*) FROM leave_balances WHERE year = ?", (year,)),
            self.scalar("SELECT COUNT(*) FROM employees") * self.scalar("SELECT COUNT(*) FROM leave_types"),
        )
        quotas = {r["code"]: (r["annual_quota"], r["paid"]) for r in self.query("SELECT code, annual_quota, paid FROM leave_types")}
        self.assertEqual(quotas, {"AL": (24.0, 1), "SL": (12.0, 1), "CL": (8.0, 1), "LOP": (0.0, 0)})

        pending = self.scalar("SELECT COUNT(*) FROM leave_requests WHERE status = 'pending'")
        self.assertEqual(pending, 4)
        for status in ("approved", "rejected", "cancelled"):
            self.assertGreater(self.scalar("SELECT COUNT(*) FROM leave_requests WHERE status = ?", (status,)), 0, status)

        # Everyone on approved leave today has an on-leave attendance row.
        today_iso = date.today().isoformat()
        on_leave_today = self.query(
            """SELECT lr.employee_id, lt.name AS leave_name FROM leave_requests lr
               JOIN leave_types lt ON lt.id = lr.leave_type_id
               WHERE lr.status = 'approved' AND lr.start_date <= ? AND lr.end_date >= ?""",
            (today_iso, today_iso),
        )
        self.assertGreaterEqual(len(on_leave_today), 2)
        for row in on_leave_today:
            att = self.query(
                "SELECT * FROM attendance WHERE employee_id = ? AND work_date = ?", (row["employee_id"], today_iso)
            )[0]
            self.assertEqual(att["status"], "on_leave")
            self.assertEqual(att["notes"], row["leave_name"])
            self.assertIsNone(att["check_in"])

        # Zoya and Nandini are the seeded teammates away today; Aarav is left unmarked.
        self.assertEqual(self.scalar("SELECT first_name FROM employees WHERE id = ?", (self.employee_id("zoya.khan@arkalabs.test"),)), "Zoya")
        self.assertEqual(self.scalar("SELECT first_name FROM employees WHERE id = ?", (self.employee_id("nandini.reddy@arkalabs.test"),)), "Nandini")
        karan = self.employee_id("karan.bedi@arkalabs.test")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM attendance WHERE employee_id = ?", (karan,)), 0)

        # Attendance history spans roughly two months of weekdays.
        distinct_days = self.scalar("SELECT COUNT(DISTINCT work_date) FROM attendance")
        self.assertGreaterEqual(distinct_days, 40)
        self.assertLessEqual(distinct_days, 62)
        self.assertEqual(self.scalar("SELECT MAX(work_date) FROM attendance"), today_iso)

    def test_seed_payroll_and_announcements(self):
        runs = self.query("SELECT * FROM payroll_runs ORDER BY month")
        self.assertEqual(len(runs), 3)
        self.assertTrue(all(r["status"] == "paid" and r["paid_at"] for r in runs))
        self.assertEqual(runs[-1]["month"], shift_month(date.today().strftime("%Y-%m"), -1))
        self.assertNotIn(date.today().strftime("%Y-%m"), [r["month"] for r in runs])
        for run in runs:
            slips = self.scalar("SELECT COUNT(*) FROM payslips WHERE payroll_run_id = ?", (run["id"],))
            # Seed history pays everyone who had joined by month end and had not
            # exited before the month began (so recent joiners and leavers vary).
            month_start, month_end = month_bounds(run["month"])
            expected = self.scalar(
                """SELECT COUNT(*) FROM employees
                   WHERE join_date <= ? AND (exit_date IS NULL OR exit_date >= ?)""",
                (month_end.isoformat(), month_start.isoformat()),
            )
            self.assertEqual(slips, expected, run["month"])
            self.assertGreaterEqual(slips, 27)
            self.assertLessEqual(slips, len(EMPLOYEES))
            total_net = self.scalar("SELECT SUM(net_pay) FROM payslips WHERE payroll_run_id = ?", (run["id"],))
            self.assertEqual(total_net, round(total_net, 2))

        # Every payslip is internally consistent and uses the salary helper.
        for slip in self.query("SELECT p.*, e.annual_ctc FROM payslips p JOIN employees e ON e.id = p.employee_id"):
            calc = compute_salary(slip["annual_ctc"], slip["unpaid_leave_days"])
            self.assertAlmostEqual(slip["gross"], calc["gross"], places=2)
            self.assertAlmostEqual(slip["pf"], calc["pf"], places=2)
            self.assertAlmostEqual(slip["net_pay"], calc["net_pay"], places=2)

        announcements = self.query("SELECT * FROM announcements ORDER BY pinned DESC, created_at DESC")
        self.assertEqual(len(announcements), 3)
        self.assertEqual(announcements[0]["pinned"], 1)
        self.assertIn("Quarterly town hall", announcements[0]["title"])

    def test_create_app_does_not_reseed_existing_database(self):
        tmp = tempfile.mkdtemp(prefix="peopledesk-idem-")
        self.addCleanup(shutil.rmtree, tmp, True)
        db_path = str(Path(tmp) / "idem.sqlite")
        config = {"TESTING": True, "DATABASE": db_path, "SECRET_KEY": TEST_SECRET, "DEMO": True}

        self.assertFalse(is_database_ready(db_path))
        create_app(config)
        self.assertTrue(is_database_ready(db_path))

        tables = (
            "employees", "departments", "users", "leave_types", "leave_balances",
            "leave_requests", "attendance", "payroll_runs", "payslips", "announcements", "activities",
        )

        def snapshot():
            with closing(sqlite3.connect(db_path)) as conn:
                return {table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in tables}

        first = snapshot()
        self.assertEqual(first["employees"], 29)
        self.assertEqual(first["departments"], 7)

        # Booting the app again against the same database is a no-op.
        create_app(config)
        self.assertEqual(snapshot(), first)

        # Even with demo top-ups disabled, existing data is left untouched.
        create_app({**config, "DEMO": False})
        self.assertEqual(snapshot(), first)

        with closing(sqlite3.connect(db_path)) as conn:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_is_database_ready_rejects_missing_and_empty_files(self):
        tmp = Path(tempfile.mkdtemp(prefix="peopledesk-ready-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        self.assertFalse(is_database_ready(str(tmp / "missing.sqlite")))
        empty = tmp / "empty.sqlite"
        empty.write_bytes(b"")
        self.assertFalse(is_database_ready(str(empty)))
        # A database with the schema but no employees is not considered ready.
        blank = tmp / "blank.sqlite"
        schema = Path(__file__).resolve().parent.parent / "ems" / "schema.sql"
        with closing(sqlite3.connect(str(blank))) as conn:
            conn.executescript(schema.read_text(encoding="utf-8"))
            conn.commit()
        self.assertFalse(is_database_ready(str(blank)))


if __name__ == "__main__":
    unittest.main()
