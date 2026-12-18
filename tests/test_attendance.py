"""Attendance register, employee clock in/out and admin regularization."""
from __future__ import annotations

import unittest
from datetime import date, timedelta

from ems.utils import datefmt, shift_month
from tests.helpers import (
    ADMIN_EMAIL,
    DEFAULT_PASSWORD,
    EMPLOYEE_EMAIL,
    PeopleDeskTestCase,
    parse_csv,
)


class AttendanceTests(PeopleDeskTestCase):
    def setUp(self):
        super().setUp()
        self.aarav = self.employee_id("aarav.nair@arkalabs.test")
        self.priya = self.scalar("SELECT employee_id FROM users WHERE email = ?", (ADMIN_EMAIL,))
        self.today_iso = date.today().isoformat()

    # -- admin register -----------------------------------------------------
    def test_register_shows_everyone_and_status_filters(self):
        self.login_admin()
        text = self.get_main("/attendance")
        self.assertIn("Attendance register", text)
        self.assertIn("Zoya Khan", text)
        self.assertIn("Nandini Reddy", text)
        self.assertIn("Aarav Nair", text)

        on_leave = self.get_main("/attendance?status=on_leave")
        self.assertIn("Zoya Khan", on_leave)
        self.assertIn("Nandini Reddy", on_leave)
        self.assertNotIn("Aarav Nair", on_leave)
        self.assertIn("Casual Leave", on_leave)
        self.assertIn("Annual Leave", on_leave)

        not_marked = self.get_main("/attendance?status=not_marked")
        self.assertIn("Aarav Nair", not_marked)
        self.assertNotIn("Zoya Khan", not_marked)

        # Inactive leavers with no record for today are not on the register.
        self.assertNotIn("Karan Bedi", text)

    def test_register_date_navigation_and_bad_params(self):
        self.login_admin()
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        text = self.get_main(f"/attendance?date={yesterday}")
        self.assertIn("Yesterday", text)
        self.assertIn("Back to today", text)

        # A future date is clamped back to today.
        future = (date.today() + timedelta(days=5)).isoformat()
        clamped = self.get_main(f"/attendance?date={future}")
        self.assertNotIn("Back to today", clamped)

        # Unparseable dates and unknown statuses fall back gracefully.
        self.assertEqual(self.client.get("/attendance?date=not-a-date&status=hacker").status_code, 200)

        # Filtering a day where nobody is on leave shows the empty state.
        # (60 days ago is outside the seeded window.)
        old = (date.today() - timedelta(days=90)).isoformat()
        empty = self.get_main(f"/attendance?date={old}&status=on_leave")
        self.assertIn("No attendance records match", empty)

    def test_export_attendance_csv(self):
        self.login_admin()
        response = self.client.get("/attendance/export")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers["Content-Type"].startswith("text/csv"))
        self.assertIn(f"attendance-{self.today_iso}.csv", response.headers["Content-Disposition"])

        rows = parse_csv(response.data)
        self.assertEqual(rows[0], ["Date", "Employee ID", "Employee", "Department", "Status", "Check In", "Check Out", "Hours", "Notes"])
        active_count = self.scalar("SELECT COUNT(*) FROM employees WHERE status IN ('active', 'probation')")
        self.assertEqual(len(rows) - 1, active_count)
        self.assertTrue(all(row[0] == self.today_iso for row in rows[1:]))

        by_name = {row[2]: row for row in rows[1:]}
        self.assertEqual(by_name["Aarav Nair"][4], "Not marked")
        self.assertEqual(by_name["Zoya Khan"][4], "On leave")
        self.assertEqual(by_name["Zoya Khan"][8], "Casual Leave")
        self.assertEqual(by_name["Nandini Reddy"][8], "Annual Leave")
        self.assertNotIn("Karan Bedi", by_name)

        # Explicit date is honoured; a bad date falls back to today.
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        other = parse_csv(self.client.get(f"/attendance/export?date={yesterday}").data)
        self.assertTrue(all(row[0] == yesterday for row in other[1:]))
        bad = parse_csv(self.client.get("/attendance/export?date=nope").data)
        self.assertEqual(bad[1][0], self.today_iso)

    # -- employee self-service ---------------------------------------------
    def test_employee_attendance_page_and_month_navigation(self):
        self.login_employee()
        text = self.get_main("/attendance")
        self.assertIn("My attendance", text)
        self.assertIn("Clock in", text)

        previous = shift_month(date.today().strftime("%Y-%m"), -1)
        text = self.get_main(f"/attendance?month={previous}")
        self.assertEqual(text.count("My attendance"), 1)

        # Future months are clamped to the current month; junk is ignored.
        future = shift_month(date.today().strftime("%Y-%m"), 2)
        self.assertEqual(self.client.get(f"/attendance?month={future}").status_code, 200)
        self.assertEqual(self.client.get("/attendance?month=not-a-month").status_code, 200)

    def test_clock_in_and_clock_out_flow(self):
        self.login_employee()

        # Can't clock out before clocking in.
        response = self.post("/attendance/clock-out", {}, follow_redirects=True)
        self.assertFlash(response, "You haven't clocked in yet today.")
        self.assertEqual(
            self.scalar("SELECT COUNT(*) FROM attendance WHERE employee_id = ? AND work_date = ?", (self.aarav, self.today_iso)),
            0,
        )

        # Remote clock-in.
        response = self.post("/attendance/clock-in", {"mode": "remote", "next": "/attendance"}, follow_redirects=True)
        self.assertFlash(response, "Good to go — you're clocked in (remote).")
        row = self.query("SELECT * FROM attendance WHERE employee_id = ? AND work_date = ?", (self.aarav, self.today_iso))[0]
        self.assertEqual(row["status"], "remote")
        self.assertIsNotNone(row["check_in"])
        self.assertRegex(row["check_in"], r"^\d{2}:\d{2}$")
        self.assertIsNone(row["check_out"])

        # Duplicate clock-in is rejected and changes nothing.
        response = self.post("/attendance/clock-in", {"mode": "office"}, follow_redirects=True)
        self.assertFlash(response, "You've already clocked in today.")
        row = self.query("SELECT * FROM attendance WHERE employee_id = ? AND work_date = ?", (self.aarav, self.today_iso))[0]
        self.assertEqual(row["status"], "remote")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM attendance WHERE employee_id = ? AND work_date = ?", (self.aarav, self.today_iso)), 1)

        # Clock-out sets a check-out time that is never earlier than check-in.
        response = self.post("/attendance/clock-out", {"next": "/attendance"}, follow_redirects=True)
        self.assertFlash(response, "You're clocked out. Today's logged time:")
        row2 = self.query("SELECT * FROM attendance WHERE employee_id = ? AND work_date = ?", (self.aarav, self.today_iso))[0]
        self.assertIsNotNone(row2["check_out"])
        self.assertGreaterEqual(row2["check_out"], row2["check_in"])

        # A second clock-out is rejected.
        response = self.post("/attendance/clock-out", {}, follow_redirects=True)
        self.assertFlash(response, "You've already clocked out today.")

        # Attendance log on the page now shows the entry.
        text = self.get_main("/attendance")
        self.assertIn("Remote", text)

    def test_office_clock_in_marks_present_or_late(self):
        self.login_employee()
        response = self.post("/attendance/clock-in", {"mode": "office"}, follow_redirects=True)
        text = response.get_data(as_text=True)
        row = self.query("SELECT * FROM attendance WHERE employee_id = ? AND work_date = ?", (self.aarav, self.today_iso))[0]
        if row["check_in"] > "09:30":
            self.assertEqual(row["status"], "late")
            self.assertIn("marked as late", text)
        else:
            self.assertEqual(row["status"], "present")
            self.assertIn("clocked in (in office)", text)

        # An unrecognised mode falls back to the office flow (still rejected as a duplicate).
        response = self.post("/attendance/clock-in", {"mode": "teleport"}, follow_redirects=True)
        self.assertFlash(response, "You've already clocked in today.")

    def test_unknown_mode_defaults_to_office_for_a_fresh_employee(self):
        other = self.other_active_user()
        # Remove today's seeded record so this teammate can try clocking in.
        self.execute("DELETE FROM attendance WHERE employee_id = ? AND work_date = ?", (other["employee_id"], self.today_iso))
        client = self.app.test_client()
        self.login_employee(other["email"], DEFAULT_PASSWORD, client=client)
        response = self.post("/attendance/clock-in", {"mode": "something-else"}, client=client, follow_redirects=True)
        text = response.get_data(as_text=True)
        self.assertTrue("clocked in (in office)" in text or "marked as late" in text)
        row = self.query("SELECT * FROM attendance WHERE employee_id = ? AND work_date = ?", (other["employee_id"], self.today_iso))[0]
        self.assertIn(row["status"], ("present", "late"))

    def test_clock_in_blocked_when_on_approved_leave(self):
        # Zoya Khan (Casual Leave today) and Nandini Reddy (Annual Leave today).
        for email, leave_name in (
            ("zoya.khan@arkalabs.test", "Casual Leave"),
            ("nandini.reddy@arkalabs.test", "Annual Leave"),
        ):
            client = self.app.test_client()
            self.login_employee(email, DEFAULT_PASSWORD, client=client)
            response = self.post("/attendance/clock-in", {"mode": "office"}, client=client, follow_redirects=True)
            self.assertFlash(response, f"You're on approved {leave_name} today, so clock-in is disabled.")
            emp_id = self.employee_id(email)
            row = self.query("SELECT * FROM attendance WHERE employee_id = ? AND work_date = ?", (emp_id, self.today_iso))[0]
            self.assertEqual(row["status"], "on_leave")
            self.assertIsNone(row["check_in"])

    def test_clock_in_redirect_next_is_safe(self):
        self.login_employee()
        response = self.post("/attendance/clock-in", {"mode": "remote", "next": "https://evil.example/"})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/attendance"))

    # -- admin regularization -------------------------------------------------
    def update(self, follow=True, **data):
        payload = {
            "employee_id": str(self.aarav),
            "work_date": self.today_iso,
            "status": "present",
            "check_in": "09:10",
            "check_out": "18:20",
            "notes": "Client visit",
        }
        payload.update(data)
        return self.post("/attendance/update", payload, follow_redirects=follow)

    def test_admin_update_valid_present_and_times(self):
        self.login_admin()
        response = self.update()
        self.assertEqual(response.status_code, 200)
        self.assertFlash(response, f"Attendance updated for Aarav Nair on {datefmt(date.today(), 'medium')}.")

        row = self.query("SELECT * FROM attendance WHERE employee_id = ? AND work_date = ?", (self.aarav, self.today_iso))[0]
        self.assertEqual(row["status"], "present")
        self.assertEqual(row["check_in"], "09:10")
        self.assertEqual(row["check_out"], "18:20")
        self.assertEqual(row["notes"], "Client visit")

        # Updating again (same day) edits the existing row rather than duplicating it.
        response = self.update(status="half_day", check_in="9:05", check_out="13:30", notes="")
        self.assertFlash(response, f"Attendance updated for Aarav Nair on {datefmt(date.today(), 'medium')}.")
        self.assertEqual(
            self.scalar("SELECT COUNT(*) FROM attendance WHERE employee_id = ? AND work_date = ?", (self.aarav, self.today_iso)),
            1,
        )
        row = self.query("SELECT * FROM attendance WHERE employee_id = ? AND work_date = ?", (self.aarav, self.today_iso))[0]
        self.assertEqual(row["status"], "half_day")
        self.assertEqual(row["check_in"], "09:05")  # normalised from 9:05
        self.assertEqual(row["check_out"], "13:30")
        self.assertIsNone(row["notes"])

        # The redirect targets the register for the chosen date.
        response = self.update(follow=False)
        self.assertEqual(response.status_code, 302)
        self.assertIn(f"/attendance?date={self.today_iso}", response.headers["Location"])

    def test_admin_update_existing_seeded_record(self):
        self.login_admin()
        before = self.scalar(
            "SELECT COUNT(*) FROM attendance WHERE employee_id = ? AND work_date = ?", (self.priya, self.today_iso)
        )
        response = self.update(employee_id=str(self.priya), status="absent", check_in="09:00", check_out="18:00", notes="Unwell")
        self.assertFlash(response, f"Attendance updated for Priya Raghavan on {datefmt(date.today(), 'medium')}.")
        row = self.query("SELECT * FROM attendance WHERE employee_id = ? AND work_date = ?", (self.priya, self.today_iso))[0]
        self.assertEqual(row["status"], "absent")
        self.assertIsNone(row["check_in"])  # times cleared for non-working statuses
        self.assertIsNone(row["check_out"])
        self.assertEqual(row["notes"], "Unwell")
        self.assertEqual(
            self.scalar("SELECT COUNT(*) FROM attendance WHERE employee_id = ? AND work_date = ?", (self.priya, self.today_iso)),
            before,
        )

    def test_admin_update_on_leave_defaults_note_and_clears_times(self):
        self.login_admin()
        response = self.update(status="on_leave", notes="", check_in="09:00", check_out="18:00")
        self.assertFlash(response, f"Attendance updated for Aarav Nair on {datefmt(date.today(), 'medium')}.")
        row = self.query("SELECT * FROM attendance WHERE employee_id = ? AND work_date = ?", (self.aarav, self.today_iso))[0]
        self.assertEqual(row["status"], "on_leave")
        self.assertEqual(row["notes"], "On leave")
        self.assertIsNone(row["check_in"])
        self.assertIsNone(row["check_out"])

    def test_admin_update_validation(self):
        self.login_admin()

        # Missing / malformed employee or date.
        for data in (
            {"employee_id": "abc", "work_date": self.today_iso, "status": "present"},
            {"employee_id": str(self.aarav), "work_date": "not-a-date", "status": "present"},
            {"employee_id": "", "work_date": "", "status": "present"},
        ):
            response = self.post("/attendance/update", data, follow_redirects=True)
            self.assertFlash(response, "Please choose an employee and a valid date.")

        response = self.update(status="sick")
        self.assertFlash(response, "Please choose a valid attendance status.")

        response = self.update(employee_id="999999")
        self.assertFlash(response, "Employee not found.")

        response = self.update(status="present", check_in="", check_out="")
        self.assertFlash(response, "A check-in time is required for this status.")

        response = self.update(status="present", check_in="25:99")
        self.assertFlash(response, "Check-in time must look like 09:15.")

        response = self.update(status="present", check_in="09:00", check_out="6pm")
        self.assertFlash(response, "Check-out time must look like 18:00.")

        response = self.update(status="present", check_in="10:00", check_out="09:00")
        self.assertFlash(response, "Check-out time must be later than check-in time.")

        response = self.update(status="present", check_in="10:00", check_out="10:00")
        self.assertFlash(response, "Check-out time must be later than check-in time.")

        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        response = self.update(work_date=tomorrow)
        self.assertFlash(response, "Attendance can't be recorded for a future date.")

        # None of the failed attempts touched Aarav's (non-existent) record for today.
        self.assertEqual(
            self.scalar("SELECT COUNT(*) FROM attendance WHERE employee_id = ? AND work_date = ?", (self.aarav, self.today_iso)),
            0,
        )

    def test_admin_update_checkout_is_optional(self):
        self.login_admin()
        response = self.update(status="late", check_in="09:45", check_out="")
        self.assertFlash(response, f"Attendance updated for Aarav Nair on {datefmt(date.today(), 'medium')}.")
        row = self.query("SELECT * FROM attendance WHERE employee_id = ? AND work_date = ?", (self.aarav, self.today_iso))[0]
        self.assertEqual(row["status"], "late")
        self.assertEqual(row["check_in"], "09:45")
        self.assertIsNone(row["check_out"])


if __name__ == "__main__":
    unittest.main()
