"""Leave requests, balances, approvals, cancellations and attendance sync."""
from __future__ import annotations

import unittest
from datetime import date, timedelta

from ems.services import format_days
from tests.helpers import (
    ADMIN_EMAIL,
    DEFAULT_PASSWORD,
    PeopleDeskTestCase,
    add_workdays,
    next_weekday,
)


class LeaveTests(PeopleDeskTestCase):
    def setUp(self):
        super().setUp()
        self.aarav = self.employee_id("aarav.nair@arkalabs.test")
        self.priya = self.scalar("SELECT employee_id FROM users WHERE email = ?", (ADMIN_EMAIL,))
        self.al = self.leave_type_id("AL")
        self.sl = self.leave_type_id("SL")
        self.cl = self.leave_type_id("CL")
        self.lop = self.leave_type_id("LOP")
        self.year = date.today().year
        self.today = date.today()

    # -- helpers ------------------------------------------------------------
    def free_span(self, employee_id: int, workdays: int = 1):
        """A future weekday span (same calendar year when possible) without overlaps."""
        try:
            return self.find_free_span(
                employee_id, workdays,
                earliest=self.today + timedelta(days=1),
                latest=date(self.year, 12, 31),
            )
        except AssertionError:
            return self.find_free_span(
                employee_id, workdays,
                earliest=date(self.year + 1, 1, 2),
                latest=date(self.year + 1, 12, 31),
            )

    def al_used(self, employee_id: int, year: int | None = None) -> float:
        year = year or self.year
        value = self.scalar(
            "SELECT used FROM leave_balances WHERE employee_id = ? AND leave_type_id = ? AND year = ?",
            (employee_id, self.al, year),
        )
        return float(value or 0)

    def ensure_balance_row(self, employee_id: int, year: int) -> None:
        self.execute(
            """INSERT OR IGNORE INTO leave_balances (employee_id, leave_type_id, year, allocated, used)
               SELECT ?, id, ?, annual_quota, 0 FROM leave_types""",
            (employee_id, year),
        )

    def insert_request(self, employee_id, leave_type_id, start, end, days, reason, status="pending", year=None):
        return self.execute(
            """INSERT INTO leave_requests (employee_id, leave_type_id, start_date, end_date, days, reason, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now', 'localtime'))""",
            (employee_id, leave_type_id, start.isoformat(), end.isoformat(), float(days), reason, status),
        )

    def submit_request(self, client, leave_type_id, start, end, reason):
        data = {
            "leave_type_id": str(leave_type_id),
            "start_date": start.isoformat() if isinstance(start, date) else start,
            "end_date": end.isoformat() if isinstance(end, date) else end,
            "reason": reason,
        }
        return self.post("/leave/request", data, client=client, follow_redirects=True)

    # -- pages & filters ------------------------------------------------------
    def test_admin_leave_page_and_status_filters(self):
        self.login_admin()
        text = self.get_main("/leave")
        self.assertIn("Leave requests", text)
        self.assertIn("All requests", text)
        self.assertIn("Scheduled dental procedure and recovery.", text)   # pending
        self.assertIn("Personal errand during release week", text)       # rejected
        self.assertIn("Family function in Hyderabad", text)              # approved
        self.assertIn("Earlier plan for a long weekend", text)           # cancelled

        pending = self.get_main("/leave?status=pending")
        self.assertIn("Awaiting review", pending)
        self.assertIn("Scheduled dental procedure and recovery.", pending)
        self.assertIn("Family trip to Munnar", pending)
        self.assertIn("Moving to a new apartment.", pending)
        self.assertNotIn("Personal errand during release week", pending)
        self.assertNotIn("Earlier plan for a long weekend", pending)

        rejected = self.get_main("/leave?status=rejected")
        self.assertIn("Rejected requests", rejected)
        self.assertIn("Personal errand during release week", rejected)
        self.assertNotIn("Scheduled dental procedure and recovery.", rejected)

        cancelled = self.get_main("/leave?status=cancelled")
        self.assertIn("Cancelled requests", cancelled)
        self.assertIn("Earlier plan for a long weekend", cancelled)

        # Unknown status filters fall back to "all".
        bogus = self.get_main("/leave?status=whatever")
        self.assertIn("All requests", bogus)

    def test_employee_leave_page_and_filters(self):
        self.login_employee()
        text = self.get_main("/leave")
        self.assertIn("My leave", text)
        for name in ("Annual Leave", "Sick Leave", "Casual Leave", "Unpaid Leave"):
            self.assertIn(name, text)
        self.assertIn("Family trip to Munnar — flights are booked.", text)  # seeded pending request
        self.assertIn("Who's away", text)
        # Colleagues currently away appear in the sidebar list.
        self.assertIn("Zoya Khan", text)
        self.assertIn("Nandini Reddy", text)

        pending = self.get_main("/leave?status=pending")
        approved_reasons = [
            r["reason"] for r in self.query(
                "SELECT reason FROM leave_requests WHERE employee_id = ? AND status = 'approved'", (self.aarav,)
            )
        ]
        if approved_reasons:
            self.assertNotIn(approved_reasons[0], pending)
        self.assertIn("Family trip to Munnar — flights are booked.", pending)

    # -- creating requests ------------------------------------------------------
    def test_employee_can_submit_valid_leave_request(self):
        self.login_employee()
        start, end = self.free_span(self.aarav, 2)
        before = self.scalar("SELECT COUNT(*) FROM leave_requests WHERE employee_id = ?", (self.aarav,))

        response = self.submit_request(self.client, self.al, start, end, "Family trip to Munnar")
        self.assertEqual(response.status_code, 200)
        self.assertFlash(
            response,
            "Your Annual Leave request for 2 days has been submitted for approval.",
        )

        self.assertEqual(self.scalar("SELECT COUNT(*) FROM leave_requests WHERE employee_id = ?", (self.aarav,)), before + 1)
        row = self.query(
            "SELECT * FROM leave_requests WHERE employee_id = ? ORDER BY id DESC LIMIT 1", (self.aarav,)
        )[0]
        self.assertEqual(row["leave_type_id"], self.al)
        self.assertEqual(row["start_date"], start.isoformat())
        self.assertEqual(row["end_date"], end.isoformat())
        self.assertEqual(row["days"], 2.0)
        self.assertEqual(row["reason"], "Family trip to Munnar")
        self.assertEqual(row["status"], "pending")
        self.assertIsNone(row["reviewed_by"])

        # The request is visible on the employee's leave page.
        page = self.get_main("/leave")
        self.assertIn("Family trip to Munnar", page)

    def test_single_day_request_counts_only_weekdays(self):
        self.login_employee()
        # Monday -> next Monday spans a weekend: 6 working days.
        start = next_weekday(self.today + timedelta(days=1))
        while (add_workdays(start, 6) - self.today).days > 300:
            start += timedelta(days=1)
            start = next_weekday(start)
        start = next_weekday(start)
        end = add_workdays(start, 6)
        # Make sure the span stays in one calendar year; otherwise shorten it.
        if end.year != start.year:
            end = add_workdays(start, 1)
            expected_days = 1
        else:
            expected_days = 6
        overlap = self.scalar(
            """SELECT COUNT(*) FROM leave_requests WHERE employee_id = ? AND status IN ('pending','approved')
               AND start_date <= ? AND end_date >= ?""",
            (self.aarav, end.isoformat(), start.isoformat()),
        )
        if overlap:
            self.skipTest("generated span overlaps an existing seeded request")
        response = self.submit_request(self.client, self.sl, start, end, "Recovering from a cold")
        self.assertFlash(
            response,
            f"Your Sick Leave request for {format_days(expected_days)} has been submitted for approval.",
        )
        row = self.query("SELECT * FROM leave_requests WHERE employee_id = ? ORDER BY id DESC LIMIT 1", (self.aarav,))[0]
        self.assertEqual(row["days"], float(expected_days))

    def test_leave_request_validation_errors(self):
        self.login_employee()
        before = self.scalar("SELECT COUNT(*) FROM leave_requests")

        # Non-numeric and unknown leave types.
        response = self.post("/leave/request", {"leave_type_id": "abc", "start_date": "", "end_date": "", "reason": "x"}, follow_redirects=True)
        self.assertFlash(response, "Please choose a leave type.")
        response = self.submit_request(self.client, 999999, self.today, self.today, "Some valid reason")
        self.assertFlash(response, "Please choose a leave type.")

        good_start, good_end = self.free_span(self.aarav, 1)

        # Missing or malformed dates.
        response = self.submit_request(self.client, self.al, "", "", "Some valid reason")
        self.assertFlash(response, "Please choose both a start and end date.")
        response = self.submit_request(self.client, self.al, "2026-02-30", "2026-03-02", "Some valid reason")
        self.assertFlash(response, "Please choose both a start and end date.")

        # End before start.
        response = self.submit_request(self.client, self.al, good_end, good_start - timedelta(days=1), "Some valid reason")
        self.assertFlash(response, "The end date can't be before the start date.")

        # In the past.
        yesterday = self.today - timedelta(days=1)
        response = self.submit_request(self.client, self.al, yesterday, self.today, "Some valid reason")
        self.assertFlash(response, "Leave requests can't start in the past.")

        # Too far ahead.
        far = self.today + timedelta(days=400)
        response = self.submit_request(self.client, self.al, far, far, "Some valid reason")
        self.assertFlash(response, "Leave can only be requested up to 12 months in advance.")

        # Spanning two calendar years.
        response = self.submit_request(
            self.client, self.al, date(self.year, 12, 31), date(self.year + 1, 1, 1), "New year trip"
        )
        self.assertFlash(response, "A single request can't span two calendar years. Please split it into two requests.")

        # Weekend only.
        saturday = self.today + timedelta(days=(5 - self.today.weekday()) % 7)
        response = self.submit_request(self.client, self.al, saturday, saturday + timedelta(days=1), "Weekend plans")
        self.assertFlash(response, "Those dates only cover a weekend. Pick at least one working day.")

        # Reason length.
        response = self.submit_request(self.client, self.cl, good_start, good_end, "ok")
        self.assertFlash(response, "Please add a short reason (at least 5 characters).")
        response = self.submit_request(self.client, self.cl, good_start, good_end, "x" * 501)
        self.assertFlash(response, "Please keep the reason under 500 characters.")

        # Overlap with an existing pending/approved request.
        existing = self.query(
            """SELECT start_date, end_date FROM leave_requests
               WHERE employee_id = ? AND status = 'pending' ORDER BY id LIMIT 1""",
            (self.aarav,),
        )[0]
        response = self.submit_request(self.client, self.cl, existing["start_date"], existing["end_date"], "Overlapping plans")
        self.assertFlash(response, "You already have a pending or approved request that overlaps these dates.")

        # Nothing was written by any of the failed attempts.
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM leave_requests"), before)

    def test_over_balance_request_is_rejected_but_unpaid_leave_is_allowed(self):
        self.login_employee()
        # Use next year late in the calendar when too few weekdays remain this year.
        year = self.year if self.today.month < 11 else self.year + 1
        earliest = date(year, 1, 2) if year != self.year else self.today + timedelta(days=1)
        latest = min(date(year, 12, 31), self.today + timedelta(days=365)) if year != self.year else date(year, 12, 31)
        start, end = self.find_free_span(self.aarav, 25, earliest=earliest, latest=latest)

        response = self.submit_request(self.client, self.al, start, end, "A very long sabbatical")
        self.assertFlash(response, "That's 25 days, but you only have")
        self.assertFlash(response, f"of Annual Leave left for {year}.")
        self.assertEqual(
            self.scalar(
                "SELECT COUNT(*) FROM leave_requests WHERE employee_id = ? AND leave_type_id = ? AND start_date = ?",
                (self.aarav, self.al, start.isoformat()),
            ),
            0,
        )

        # Unpaid leave ignores the paid balance and goes through.
        response = self.submit_request(self.client, self.lop, start, end, "Unpaid sabbatical")
        self.assertFlash(response, "Your Unpaid Leave request for 25 days has been submitted for approval.")
        row = self.query("SELECT * FROM leave_requests WHERE employee_id = ? ORDER BY id DESC LIMIT 1", (self.aarav,))[0]
        self.assertEqual(row["leave_type_id"], self.lop)
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["days"], 25.0)

    # -- review / approve / reject ------------------------------------------------
    def test_approve_leave_updates_balance_and_syncs_today_attendance(self):
        other = self.other_active_user()
        emp_id = other["employee_id"]
        name = f"{other['first_name']} {other['last_name']}"
        self.ensure_balance_row(emp_id, self.year)
        used_before = self.al_used(emp_id)

        # A pending request that covers today (so approval must sync attendance).
        request_id = self.insert_request(
            emp_id, self.al, self.today - timedelta(days=1), self.today + timedelta(days=1), 1,
            "Fever and rest",
        )
        self.assertNotEqual(
            (self.query("SELECT status FROM attendance WHERE employee_id = ? AND work_date = ?", (emp_id, self.today.isoformat())) or [{"status": None}])[0]["status"],
            "on_leave",
        )

        self.login_admin()
        pending = self.get_main("/leave?status=pending")
        self.assertIn("Fever and rest", pending)
        self.assertIn(name, pending)

        response = self.post(
            f"/leave/{request_id}/review", {"action": "approve", "note": "Get well soon"}, follow_redirects=True
        )
        self.assertFlash(response, f"Approved 1 day of Annual Leave for {name}.")

        req = self.query("SELECT * FROM leave_requests WHERE id = ?", (request_id,))[0]
        self.assertEqual(req["status"], "approved")
        self.assertEqual(req["reviewed_by"], self.priya)
        self.assertEqual(req["review_note"], "Get well soon")
        self.assertIsNotNone(req["reviewed_at"])
        self.assertEqual(self.al_used(emp_id), used_before + 1)

        att = self.query(
            "SELECT * FROM attendance WHERE employee_id = ? AND work_date = ?", (emp_id, self.today.isoformat())
        )[0]
        self.assertEqual(att["status"], "on_leave")
        self.assertEqual(att["notes"], "Annual Leave")
        self.assertIsNone(att["check_in"])
        self.assertIsNone(att["check_out"])

        # The approved request shows up in the approved filter and activity feed.
        approved_page = self.get_main("/leave?status=approved")
        self.assertIn("Fever and rest", approved_page)
        self.assertGreaterEqual(
            self.scalar("SELECT COUNT(*) FROM activities WHERE text LIKE ?", (f"%{name}%was approved%",)), 1
        )

    def test_reject_leave_keeps_balance_and_blocks_second_review(self):
        client = self.app.test_client()
        self.login_employee(client=client)
        start, end = self.free_span(self.aarav, 1)
        used_before = self.al_used(self.aarav)
        response = self.submit_request(client, self.al, start, end, "Long weekend trip")
        self.assertFlash(response, "Your Annual Leave request for 1 day has been submitted for approval.")
        request_id = self.scalar(
            "SELECT id FROM leave_requests WHERE employee_id = ? AND reason = 'Long weekend trip'", (self.aarav,)
        )
        self.assertIsNotNone(request_id)

        self.login_admin()
        self.assertIn("Long weekend trip", self.get_main("/leave?status=pending"))

        response = self.post(
            f"/leave/{request_id}/review", {"action": "reject", "note": "Release week"}, follow_redirects=True
        )
        self.assertFlash(response, "Declined Aarav Nair's Annual Leave request.")

        req = self.query("SELECT * FROM leave_requests WHERE id = ?", (request_id,))[0]
        self.assertEqual(req["status"], "rejected")
        self.assertEqual(req["reviewed_by"], self.priya)
        self.assertEqual(req["review_note"], "Release week")
        self.assertIsNotNone(req["reviewed_at"])
        self.assertEqual(self.al_used(self.aarav), used_before)  # declining never touches balances

        # Approving (or rejecting again) a decided request is refused.
        response = self.post(f"/leave/{request_id}/review", {"action": "approve"}, follow_redirects=True)
        self.assertFlash(response, "This request has already been rejected.")
        self.assertEqual(self.scalar("SELECT status FROM leave_requests WHERE id = ?", (request_id,)), "rejected")
        self.assertEqual(self.al_used(self.aarav), used_before)

        response = self.post(f"/leave/{request_id}/review", {"action": "reject"}, follow_redirects=True)
        self.assertFlash(response, "This request has already been rejected.")

        # Unknown action and unknown request.
        response = self.post(f"/leave/{request_id}/review", {"action": "maybe"}, follow_redirects=True)
        self.assertFlash(response, "Unknown review action.")
        response = self.post("/leave/999999/review", {"action": "approve"}, follow_redirects=True)
        self.assertFlash(response, "Leave request not found.")

    def test_approve_blocked_when_balance_is_insufficient(self):
        other = self.other_active_user()
        emp_id = other["employee_id"]
        name = f"{other['first_name']} {other['last_name']}"
        year = self.year if self.today.month < 11 else self.year + 1
        earliest = date(year, 1, 2) if year != self.year else self.today + timedelta(days=1)
        latest = min(date(year, 12, 31), self.today + timedelta(days=365)) if year != self.year else date(year, 12, 31)
        start, end = self.find_free_span(emp_id, 2, earliest=earliest, latest=latest)

        self.ensure_balance_row(emp_id, year)
        self.execute(
            "UPDATE leave_balances SET used = allocated - 1 WHERE employee_id = ? AND leave_type_id = ? AND year = ?",
            (emp_id, self.al, year),
        )
        request_id = self.insert_request(emp_id, self.al, start, end, 2, "Two days off")

        self.login_admin()
        response = self.post(f"/leave/{request_id}/review", {"action": "approve", "note": ""}, follow_redirects=True)
        self.assertFlash(
            response,
            f"{name} only has 1 day(s) of Annual Leave left for {year}. Reject or adjust the request instead.",
        )
        self.assertEqual(self.scalar("SELECT status FROM leave_requests WHERE id = ?", (request_id,)), "pending")
        row = self.query(
            "SELECT allocated, used FROM leave_balances WHERE employee_id = ? AND leave_type_id = ? AND year = ?",
            (emp_id, self.al, year),
        )[0]
        self.assertEqual(row["used"], row["allocated"] - 1)

    def test_employee_cannot_review_leave(self):
        pending_id = self.scalar("SELECT id FROM leave_requests WHERE status = 'pending' ORDER BY id LIMIT 1")
        self.login_employee()
        response = self.post(f"/leave/{pending_id}/review", {"action": "approve"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.scalar("SELECT status FROM leave_requests WHERE id = ?", (pending_id,)), "pending")

    # -- cancelling ------------------------------------------------------------
    def test_employee_cancels_own_pending_request_and_permissions(self):
        client = self.app.test_client()
        self.login_employee(client=client)
        start, end = self.free_span(self.aarav, 2)
        self.submit_request(client, self.al, start, end, "Trip to Coorg")
        request_id = self.scalar("SELECT id FROM leave_requests WHERE employee_id = ? AND reason = 'Trip to Coorg'", (self.aarav,))
        used_before = self.al_used(self.aarav)

        # Another employee can't cancel it.
        other = self.other_active_user()
        other_client = self.app.test_client()
        self.login_employee(other["email"], DEFAULT_PASSWORD, client=other_client)
        response = self.post(f"/leave/{request_id}/cancel", {}, client=other_client, follow_redirects=True)
        self.assertFlash(response, "You can only cancel your own leave requests.")
        self.assertEqual(self.scalar("SELECT status FROM leave_requests WHERE id = ?", (request_id,)), "pending")

        # The owner can, and a pending cancellation leaves balances alone.
        response = self.post(f"/leave/{request_id}/cancel", {"next": "/leave"}, client=client, follow_redirects=True)
        self.assertFlash(response, "The leave request has been cancelled.")
        self.assertEqual(self.scalar("SELECT status FROM leave_requests WHERE id = ?", (request_id,)), "cancelled")
        self.assertEqual(self.al_used(self.aarav), used_before)

        # Cancelling twice explains itself; unknown ids are handled.
        response = self.post(f"/leave/{request_id}/cancel", {}, client=client, follow_redirects=True)
        self.assertFlash(response, "This request is already cancelled.")
        response = self.post("/leave/999999/cancel", {}, client=client, follow_redirects=True)
        self.assertFlash(response, "Leave request not found.")

    def test_cancelling_approved_future_leave_refunds_balance(self):
        other = self.other_active_user()
        emp_id = other["employee_id"]
        client = self.app.test_client()
        self.login_employee(other["email"], DEFAULT_PASSWORD, client=client)
        start, end = self.free_span(emp_id, 2)
        year = start.year
        self.submit_request(client, self.al, start, end, "A short break")
        request_id = self.scalar("SELECT id FROM leave_requests WHERE employee_id = ? AND reason = 'A short break'", (emp_id,))

        self.login_admin()
        response = self.post(f"/leave/{request_id}/review", {"action": "approve"}, follow_redirects=True)
        self.assertFlash(response, f"Approved 2 days of Annual Leave for {other['first_name']} {other['last_name']}.")
        used_after_approval = self.al_used(emp_id, year)
        self.assertEqual(used_after_approval, 2.0)

        # The employee cancels the approved future leave themselves; days are refunded.
        response = self.post(f"/leave/{request_id}/cancel", {}, client=client, follow_redirects=True)
        self.assertFlash(response, "The leave request has been cancelled.")
        self.assertEqual(self.scalar("SELECT status FROM leave_requests WHERE id = ?", (request_id,)), "cancelled")
        self.assertEqual(self.al_used(emp_id, year), 0.0)

    def test_admin_can_cancel_employee_leave_and_started_leave_is_locked(self):
        other = self.other_active_user()
        emp_id = other["employee_id"]
        name = f"{other['first_name']} {other['last_name']}"
        self.login_admin()

        # Admin cancels a pending request on the employee's behalf.
        start, end = self.free_span(emp_id, 1)
        request_id = self.insert_request(emp_id, self.cl, start, end, 1, "Personal errand")
        response = self.post(f"/leave/{request_id}/cancel", {}, follow_redirects=True)
        self.assertFlash(response, "The leave request has been cancelled.")
        self.assertEqual(self.scalar("SELECT status FROM leave_requests WHERE id = ?", (request_id,)), "cancelled")

        # Approved leave that has already started can't be cancelled by the employee.
        started_id = self.insert_request(
            emp_id, self.sl, self.today - timedelta(days=1), self.today + timedelta(days=1), 1, "Migraine recovery",
            status="approved",
        )
        client = self.app.test_client()
        self.login_employee(other["email"], DEFAULT_PASSWORD, client=client)
        response = self.post(f"/leave/{started_id}/cancel", {}, client=client, follow_redirects=True)
        self.assertFlash(response, "Approved leave that has already started can't be cancelled. Please contact HR.")
        self.assertEqual(self.scalar("SELECT status FROM leave_requests WHERE id = ?", (started_id,)), "approved")

        # Admin cancelling an employee's approved future leave refunds the paid balance.
        # (self.client is still signed in as the admin.)
        approved_future = self.insert_request(
            emp_id, self.sl, *(self.free_span(emp_id, 2) + (2, "Planned procedure")),
        )
        start2, end2 = self.query("SELECT start_date, end_date FROM leave_requests WHERE id = ?", (approved_future,))[0]
        year2 = int(start2[:4])
        self.ensure_balance_row(emp_id, year2)
        sl_used_before = float(
            self.scalar(
                "SELECT used FROM leave_balances WHERE employee_id = ? AND leave_type_id = ? AND year = ?",
                (emp_id, self.sl, year2),
            )
        )
        response = self.post(f"/leave/{approved_future}/review", {"action": "approve"}, follow_redirects=True)
        self.assertFlash(response, f"Approved 2 days of Sick Leave for {name}.")
        sl_used_after = float(
            self.scalar(
                "SELECT used FROM leave_balances WHERE employee_id = ? AND leave_type_id = ? AND year = ?",
                (emp_id, self.sl, year2),
            )
        )
        self.assertEqual(sl_used_after, sl_used_before + 2)

        response = self.post(f"/leave/{approved_future}/cancel", {}, follow_redirects=True)
        self.assertFlash(response, "The leave request has been cancelled.")
        self.assertEqual(self.scalar("SELECT status FROM leave_requests WHERE id = ?", (approved_future,)), "cancelled")
        sl_used_final = float(
            self.scalar(
                "SELECT used FROM leave_balances WHERE employee_id = ? AND leave_type_id = ? AND year = ?",
                (emp_id, self.sl, year2),
            )
        )
        self.assertEqual(sl_used_final, sl_used_before)


if __name__ == "__main__":
    unittest.main()
