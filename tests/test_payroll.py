"""Payroll processing, payslips, exports and access control."""
from __future__ import annotations

import re
import unittest
from datetime import date, timedelta

from ems.utils import compute_salary, inr, month_bounds, month_label, shift_month, working_days_between
from tests.helpers import (
    ADMIN_EMAIL,
    PeopleDeskTestCase,
    parse_csv,
)


class PayrollTests(PeopleDeskTestCase):
    def setUp(self):
        super().setUp()
        self.priya = self.scalar("SELECT employee_id FROM users WHERE email = ?", (ADMIN_EMAIL,))
        self.aarav = self.employee_id("aarav.nair@arkalabs.test")
        self.current_ym = date.today().strftime("%Y-%m")
        self.current_label = month_label(self.current_ym)

    def run_payroll(self, month=None, follow=False):
        return self.post("/payroll/run", {"month": month if month is not None else self.current_ym}, follow_redirects=follow)

    def create_current_run(self) -> int:
        response = self.run_payroll()
        self.assertEqual(response.status_code, 302)
        match = re.search(r"/payroll/(\d+)$", response.headers["Location"])
        self.assertIsNotNone(match, response.headers["Location"])
        return int(match.group(1))

    # -- index & run creation --------------------------------------------------
    def test_index_shows_estimate_and_paid_history(self):
        self.login_admin()
        text = self.get_main("/payroll")
        self.assertIn("Payroll", text)
        self.assertIn(f"{self.current_label} payroll is ready to run.", text)
        self.assertIn("Payroll history", text)

        runs = self.query("SELECT * FROM payroll_runs ORDER BY month DESC")
        self.assertEqual(len(runs), 3)
        self.assertTrue(all(r["status"] == "paid" for r in runs))
        for run in runs:
            self.assertIn(month_label(run["month"]), text)
        self.assertNotIn(self.current_ym, [r["month"] for r in runs])

    def test_run_payroll_generates_payslips_with_correct_amounts(self):
        self.login_admin()
        slips_before = self.scalar("SELECT COUNT(*) FROM payslips")
        _, month_end = month_bounds(self.current_ym)
        expected_count = self.scalar(
            "SELECT COUNT(*) FROM employees WHERE status IN ('active', 'probation') AND join_date <= ?",
            (month_end.isoformat(),),
        )

        response = self.run_payroll()
        self.assertEqual(response.status_code, 302)
        match = re.search(r"/payroll/(\d+)$", response.headers["Location"])
        self.assertIsNotNone(match)
        run_id = int(match.group(1))

        run = self.query("SELECT * FROM payroll_runs WHERE id = ?", (run_id,))[0]
        self.assertEqual(run["month"], self.current_ym)
        self.assertEqual(run["status"], "processed")
        self.assertEqual(run["processed_by"], self.priya)
        self.assertIsNotNone(run["processed_at"])
        self.assertIsNone(run["paid_at"])

        slips = self.query("SELECT * FROM payslips WHERE payroll_run_id = ?", (run_id,))
        self.assertEqual(len(slips), expected_count)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM payslips"), slips_before + expected_count)

        # Inactive leavers are not paid; active and probation employees are.
        self.assertNotIn(
            self.scalar("SELECT id FROM employees WHERE status = 'inactive' LIMIT 1"),
            {s["employee_id"] for s in slips},
        )
        self.assertIn(self.priya, {s["employee_id"] for s in slips})

        # Priya's payslip follows the documented salary structure exactly.
        priya_slip = next(s for s in slips if s["employee_id"] == self.priya)
        calc = compute_salary(2800000, 0.0)
        for field in ("basic", "hra", "allowances", "gross", "pf", "tax", "professional_tax", "leave_deduction", "net_pay"):
            self.assertAlmostEqual(priya_slip[field], calc[field], places=2, msg=field)
        self.assertEqual(priya_slip["unpaid_leave_days"], 0.0)
        self.assertEqual(priya_slip["working_days"], 22)
        self.assertEqual(priya_slip["other_deductions"], 0.0)

        # Totals stored on the run match the sum of its payslips.
        total_net = round(sum(s["net_pay"] for s in slips), 2)
        total_gross = round(sum(s["gross"] for s in slips), 2)
        detail = self.client.get(f"/payroll/{run_id}")
        self.assertEqual(detail.status_code, 200)
        self.assertFlash(detail, f"{self.current_label} payroll processed for {expected_count} employees.")
        self.assertIn(f"{self.current_label} payroll", detail.get_data(as_text=True))
        self.assertIn(f"{expected_count} payslips", detail.get_data(as_text=True))
        self.assertAlmostEqual(self.scalar("SELECT SUM(gross) FROM payslips WHERE payroll_run_id = ?", (run_id,)), total_gross, places=2)
        self.assertAlmostEqual(self.scalar("SELECT SUM(net_pay) FROM payslips WHERE payroll_run_id = ?", (run_id,)), total_net, places=2)

        # Payroll index now reports the processed run instead of the estimate.
        index = self.get_main("/payroll")
        self.assertIn(f"{self.current_label} payroll is processed.", index)
        self.assertNotIn(f"{self.current_label} payroll is ready to run.", index)

        # Activity feed recorded the run.
        self.assertGreaterEqual(
            self.scalar("SELECT COUNT(*) FROM activities WHERE kind = 'payroll' AND text LIKE ?", (f"{self.current_label} payroll processed%",)),
            1,
        )

    def test_processing_an_older_month_only_pays_employees_who_had_joined(self):
        self.login_admin()
        month = shift_month(self.current_ym, -5)  # outside the three seeded history months
        self.assertIsNone(self.scalar("SELECT id FROM payroll_runs WHERE month = ?", (month,)))
        _, month_end = month_bounds(month)
        expected = self.scalar(
            "SELECT COUNT(*) FROM employees WHERE status IN ('active', 'probation') AND join_date <= ?",
            (month_end.isoformat(),),
        )
        active_now = self.scalar("SELECT COUNT(*) FROM employees WHERE status IN ('active', 'probation')")
        self.assertLess(expected, active_now)  # recent joiners are excluded for the older cycle

        response = self.run_payroll(month)
        self.assertEqual(response.status_code, 302)
        run_id = int(re.search(r"/payroll/(\d+)$", response.headers["Location"]).group(1))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM payslips WHERE payroll_run_id = ?", (run_id,)), expected)
        self.assertEqual(self.scalar("SELECT month FROM payroll_runs WHERE id = ?", (run_id,)), month)

    def test_duplicate_future_and_invalid_months_are_rejected(self):
        self.login_admin()
        self.create_current_run()
        runs_count = self.scalar("SELECT COUNT(*) FROM payroll_runs")
        payslips_count = self.scalar("SELECT COUNT(*) FROM payslips")
        self.assertEqual(runs_count, 4)

        # Duplicate month.
        response = self.run_payroll(follow=True)
        self.assertFlash(response, f"Payroll for {self.current_label} has already been processed.")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM payroll_runs"), runs_count)

        # Future month.
        next_month = shift_month(self.current_ym, 1)
        response = self.run_payroll(next_month, follow=True)
        self.assertFlash(response, "Future months can't be processed yet.")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM payroll_runs"), runs_count)

        # Malformed or out-of-range months.
        for bad in ("2026-13", "2026-00", "2026-1", "notamonth", "202601"):
            response = self.run_payroll(bad, follow=True)
            self.assertFlash(response, "Please choose a valid payroll month.")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM payroll_runs"), runs_count)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM payslips"), payslips_count)

        # Seeded months are protected too.
        seeded = self.query("SELECT month FROM payroll_runs WHERE month != ? ORDER BY month DESC LIMIT 1", (self.current_ym,))[0]
        response = self.run_payroll(seeded["month"], follow=True)
        self.assertFlash(response, f"Payroll for {month_label(seeded['month'])} has already been processed.")

    # -- mark paid --------------------------------------------------------------
    def test_mark_payroll_paid_and_repeat_attempt(self):
        self.login_admin()
        run_id = self.create_current_run()

        response = self.post(f"/payroll/{run_id}/pay", {}, follow_redirects=True)
        self.assertFlash(response, f"{self.current_label} payroll is now marked as paid.")
        run = self.query("SELECT * FROM payroll_runs WHERE id = ?", (run_id,))[0]
        self.assertEqual(run["status"], "paid")
        self.assertIsNotNone(run["paid_at"])
        page = self.get_main(f"/payroll/{run_id}")
        self.assertIn(f"{self.current_label} payroll", page)

        # Repeating is refused and leaves the run untouched.
        paid_at = run["paid_at"]
        response = self.post(f"/payroll/{run_id}/pay", {}, follow_redirects=True)
        self.assertFlash(response, f"Payroll for {self.current_label} is already marked as paid.")
        self.assertEqual(self.scalar("SELECT status FROM payroll_runs WHERE id = ?", (run_id,)), "paid")
        self.assertEqual(self.scalar("SELECT paid_at FROM payroll_runs WHERE id = ?", (run_id,)), paid_at)

        # Seeded runs are already paid.
        seeded = self.query("SELECT id, month FROM payroll_runs WHERE month != ? ORDER BY month DESC LIMIT 1", (self.current_ym,))[0]
        response = self.post(f"/payroll/{seeded['id']}/pay", {}, follow_redirects=True)
        self.assertFlash(response, f"Payroll for {month_label(seeded['month'])} is already marked as paid.")

        # Unknown runs flash an error and the detail page 404s.
        response = self.post("/payroll/999999/pay", {})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/payroll/999999"))
        self.assertEqual(self.client.get("/payroll/999999").status_code, 404)

    # -- exports ----------------------------------------------------------------
    def test_run_csv_export(self):
        self.login_admin()
        run_id = self.create_current_run()
        slip_count = self.scalar("SELECT COUNT(*) FROM payslips WHERE payroll_run_id = ?", (run_id,))

        response = self.client.get(f"/payroll/{run_id}/export")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers["Content-Type"].startswith("text/csv"))
        self.assertIn(f"payroll-{self.current_ym}.csv", response.headers["Content-Disposition"])

        rows = parse_csv(response.data)
        expected_headers = [
            "Month", "Employee ID", "Employee", "Department", "Basic", "HRA", "Allowances", "Gross",
            "PF", "TDS", "Professional Tax", "Leave Deduction", "Other Deductions", "Total Deductions",
            "Net Pay", "Unpaid Leave Days", "Status",
        ]
        self.assertEqual(rows[0], expected_headers)
        self.assertEqual(len(rows) - 1, slip_count)
        for row in rows[1:]:
            self.assertEqual(row[0], self.current_ym)
            self.assertEqual(row[-1], "processed")
            basic, hra, allowances, gross = (float(v) for v in row[4:8])
            pf, tds, pt, leave_deduction, other, total_deductions, net = (float(v) for v in row[8:15])
            self.assertAlmostEqual(basic + hra + allowances, gross, places=2)
            self.assertAlmostEqual(pf + tds + pt + leave_deduction + other, total_deductions, places=2)
            self.assertAlmostEqual(gross - total_deductions, net, places=2)

        # Marking the run paid is reflected in subsequent exports.
        self.post(f"/payroll/{run_id}/pay", {}, follow_redirects=True)
        paid_rows = parse_csv(self.client.get(f"/payroll/{run_id}/export").data)
        self.assertTrue(all(row[-1] == "paid" for row in paid_rows[1:]))

        self.assertEqual(self.client.get("/payroll/999999/export").status_code, 404)

    # -- employee payslips --------------------------------------------------------
    def test_employee_payslips_and_access_control(self):
        # Create a fresh current-month run so Aarav has an up-to-date payslip too.
        self.login_admin()
        run_id = self.create_current_run()
        self.logout()

        self.login_employee()
        list_page = self.get_main("/payslips")
        self.assertIn("Payslips", list_page)
        slips = self.query(
            """SELECT p.id, p.net_pay, pr.month FROM payslips p JOIN payroll_runs pr ON pr.id = p.payroll_run_id
               WHERE p.employee_id = ? ORDER BY pr.month DESC""",
            (self.aarav,),
        )
        self.assertEqual(len(slips), 4)
        latest = slips[0]
        self.assertEqual(latest["month"], self.current_ym)
        self.assertIn(month_label(latest["month"]), list_page)
        for slip in slips:
            self.assertIn(month_label(slip["month"]), list_page)

        page = self.get_main(f"/payslips/{latest['id']}")
        self.assertIn("Aarav Nair", page)
        self.assertIn(month_label(latest["month"]), page)
        self.assertIn(inr(latest["net_pay"], 2), page)
        self.assertIn("Earnings", page)
        self.assertIn("Deductions", page)

        # Another employee's payslip is off-limits.
        other_slip = self.query("SELECT id FROM payslips WHERE employee_id != ? ORDER BY id LIMIT 1", (self.aarav,))[0]
        self.assertEqual(self.client.get(f"/payslips/{other_slip['id']}").status_code, 403)
        self.assertEqual(self.client.get("/payslips/999999").status_code, 404)

        # Payroll pages stay admin-only.
        self.assertEqual(self.client.get("/payroll").status_code, 403)
        self.assertEqual(self.client.get(f"/payroll/{run_id}").status_code, 403)
        self.assertEqual(self.client.get(f"/payroll/{run_id}/export").status_code, 403)

    def test_salary_calculation_includes_unpaid_leave_for_current_month(self):
        # Insert an approved unpaid leave for Farhan covering the most recent
        # weekdays of the current month that have already passed, so it counts
        # towards the current-month payroll without touching future dates.
        farhan = self.employee_id("farhan.sheikh@arkalabs.test")
        today = date.today()
        elapsed = []
        cursor = today - timedelta(days=1)
        while cursor.month == today.month and len(elapsed) < 2:
            if cursor.weekday() < 5:
                elapsed.append(cursor)
            cursor -= timedelta(days=1)
        if not elapsed:
            self.skipTest("no elapsed weekdays yet this month to test current-month LOP")
        start, end = min(elapsed), max(elapsed)
        expected_unpaid = working_days_between(start, end)

        self.execute(
            """INSERT INTO leave_requests (employee_id, leave_type_id, start_date, end_date, days, reason, status, created_at, reviewed_at)
               VALUES (?, ?, ?, ?, ?, 'Unpaid time off', 'approved', datetime('now', 'localtime'), datetime('now', 'localtime'))""",
            (farhan, self.leave_type_id("LOP"), start.isoformat(), end.isoformat(), float(expected_unpaid)),
        )

        self.login_admin()
        run_id = self.create_current_run()
        slip = self.query(
            "SELECT * FROM payslips WHERE payroll_run_id = ? AND employee_id = ?", (run_id, farhan)
        )[0]
        self.assertEqual(slip["unpaid_leave_days"], float(expected_unpaid))
        calc = compute_salary(self.scalar("SELECT annual_ctc FROM employees WHERE id = ?", (farhan,)), float(expected_unpaid))
        self.assertGreater(calc["leave_deduction"], 0)
        self.assertAlmostEqual(slip["leave_deduction"], calc["leave_deduction"], places=2)
        self.assertAlmostEqual(slip["net_pay"], calc["net_pay"], places=2)

        # Unpaid days are only counted up to today for the current month, so a
        # future-dated unpaid leave request can never reduce this month's pay.
        from contextlib import closing

        from ems.services import _unpaid_days_until

        with closing(self.db()) as conn:
            self.assertEqual(_unpaid_days_until(conn, farhan, self.current_ym, today), float(expected_unpaid))
            earlier = start - timedelta(days=1) if start.weekday() > 0 else start - timedelta(days=3)
            if earlier.month == today.month:
                before_leave = _unpaid_days_until(conn, farhan, self.current_ym, earlier)
                self.assertLess(before_leave, float(expected_unpaid))


if __name__ == "__main__":
    unittest.main()
