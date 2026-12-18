"""Reports, CSV exports, workspace search, announcements and dashboards."""
from __future__ import annotations

import unittest
from datetime import date

from ems.utils import month_bounds, month_label, shift_month
from tests.helpers import ADMIN_EMAIL, PeopleDeskTestCase, parse_csv


class ReportsAndSearchTests(PeopleDeskTestCase):
    def setUp(self):
        super().setUp()
        self.priya = self.scalar("SELECT employee_id FROM users WHERE email = ?", (ADMIN_EMAIL,))
        self.aarav = self.employee_id("aarav.nair@arkalabs.test")
        self.today = date.today()
        self.current_ym = self.today.strftime("%Y-%m")

    # -- reports page -----------------------------------------------------------
    def test_reports_page_is_admin_only_and_shows_sections(self):
        employee_client = self.app.test_client()
        self.login_employee(client=employee_client)
        response = employee_client.get("/reports")
        self.assertEqual(response.status_code, 403)
        self.assertIn("Not available for your role", response.get_data(as_text=True))

        self.login_admin()
        text = self.get_main("/reports")
        self.assertIn("Workforce", text)
        for heading in (
            "Attendance trend", "Headcount by department", "Payroll trend",
            "Team make-up", "Leave usage", "Export centre",
        ):
            self.assertIn(heading, text)
        # Every export endpoint is linked from the export centre.
        for path in (
            "/reports/export/employees.csv",
            "/reports/export/attendance.csv",
            "/reports/export/leave.csv",
            "/reports/export/payroll.csv",
        ):
            self.assertIn(path, text)
        # Department names from the org appear in the breakdown.
        for name in ("Engineering", "People & Culture", "Operations"):
            self.assertIn(name, text)

    # -- employees.csv ------------------------------------------------------------
    def test_employees_csv_export(self):
        self.login_admin()
        response = self.client.get("/reports/export/employees.csv")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers["Content-Type"].startswith("text/csv"))
        self.assertIn(f"employees-{self.today.isoformat()}.csv", response.headers["Content-Disposition"])

        rows = parse_csv(response.data)
        self.assertEqual(rows[0], [
            "Employee ID", "Name", "Work Email", "Phone", "Department", "Job Title", "Manager",
            "Employment Type", "Work Mode", "Status", "Join Date", "Exit Date", "Annual CTC (INR)", "Location",
        ])
        total = self.scalar("SELECT COUNT(*) FROM employees")
        self.assertEqual(len(rows) - 1, total)

        by_email = {row[2]: row for row in rows[1:]}
        priya = by_email["priya.raghavan@arkalabs.test"]
        self.assertEqual(priya[0], "PD-001")
        self.assertEqual(priya[1], "Priya Raghavan")
        self.assertEqual(priya[4], "People & Culture")
        self.assertEqual(priya[5], "Head of People & Culture")
        self.assertEqual(priya[6], "")
        self.assertEqual(priya[8], "Hybrid")
        self.assertEqual(priya[9], "Active")
        self.assertEqual(priya[11], "")
        self.assertEqual(priya[12], "2800000")
        self.assertEqual(priya[13], "Bengaluru")

        # The demo employee's work email (not the sign-in alias) is exported.
        self.assertIn("aarav.nair@arkalabs.test", by_email)
        self.assertNotIn("employee@peopledesk.test", by_email)
        # A manager relationship is resolved to a name.
        rohan = by_email["rohan.iyer@arkalabs.test"]
        self.assertEqual(rohan[6], "Arjun Mehta")

        # Inactive leavers keep their exit date and status.
        karan = by_email["karan.bedi@arkalabs.test"]
        self.assertEqual(karan[9], "Inactive")
        self.assertNotEqual(karan[11], "")
        neel = by_email["neel.verma@arkalabs.test"]
        self.assertEqual(neel[7], "Intern")
        self.assertEqual(neel[9], "Probation")

    # -- attendance.csv -------------------------------------------------------------
    def test_attendance_csv_export_for_month(self):
        self.login_admin()
        response = self.client.get("/reports/export/attendance.csv")
        self.assertEqual(response.status_code, 200)
        self.assertIn(f"attendance-{self.current_ym}.csv", response.headers["Content-Disposition"])
        rows = parse_csv(response.data)
        self.assertEqual(rows[0], ["Date", "Employee ID", "Employee", "Department", "Status", "Check In", "Check Out", "Hours", "Notes"])

        start, end = month_bounds(self.current_ym)
        expected = self.scalar(
            "SELECT COUNT(*) FROM attendance WHERE work_date >= ? AND work_date <= ?",
            (start.isoformat(), end.isoformat()),
        )
        self.assertEqual(len(rows) - 1, expected)
        self.assertTrue(all(row[0].startswith(self.current_ym) for row in rows[1:]))

        # Today's on-leave records carry their leave type as the note.
        today_rows = {row[2]: row for row in rows[1:] if row[0] == self.today.isoformat()}
        self.assertEqual(today_rows["Zoya Khan"][4], "On leave")
        self.assertEqual(today_rows["Zoya Khan"][8], "Casual Leave")
        self.assertEqual(today_rows["Nandini Reddy"][4], "On leave")
        self.assertEqual(today_rows["Nandini Reddy"][8], "Annual Leave")

        # An explicit prior month is honoured.
        previous = shift_month(self.current_ym, -1)
        p_start, p_end = month_bounds(previous)
        prev_rows = parse_csv(self.client.get(f"/reports/export/attendance.csv?month={previous}").data)
        expected_prev = self.scalar(
            "SELECT COUNT(*) FROM attendance WHERE work_date >= ? AND work_date <= ?",
            (p_start.isoformat(), p_end.isoformat()),
        )
        self.assertEqual(len(prev_rows) - 1, expected_prev)
        self.assertTrue(all(row[0].startswith(previous) for row in prev_rows[1:]))

        # A malformed month falls back to the current month.
        bad = self.client.get("/reports/export/attendance.csv?month=2026-13")
        self.assertEqual(bad.status_code, 200)
        self.assertIn(f"attendance-{self.current_ym}.csv", bad.headers["Content-Disposition"])

    # -- leave.csv ------------------------------------------------------------------
    def test_leave_csv_export(self):
        self.login_admin()
        response = self.client.get("/reports/export/leave.csv")
        self.assertEqual(response.status_code, 200)
        self.assertIn(f"leave-requests-{self.today.isoformat()}.csv", response.headers["Content-Disposition"])
        rows = parse_csv(response.data)
        self.assertEqual(rows[0], [
            "Request ID", "Employee ID", "Employee", "Department", "Leave Type", "Start Date", "End Date",
            "Working Days", "Reason", "Status", "Reviewed By", "Reviewed At", "Created At",
        ])
        expected = self.scalar("SELECT COUNT(*) FROM leave_requests")
        self.assertEqual(len(rows) - 1, expected)

        by_reason = {row[8]: row for row in rows[1:]}
        pending = by_reason["Scheduled dental procedure and recovery."]
        self.assertEqual(pending[2], "Rohan Iyer")
        self.assertEqual(pending[3], "Engineering")
        self.assertEqual(pending[4], "Sick Leave")
        self.assertEqual(pending[7], "1")
        self.assertEqual(pending[9], "pending")
        self.assertEqual(pending[10], "")
        self.assertEqual(pending[11], "")
        self.assertNotEqual(pending[12], "")

        rejected = by_reason["Personal errand during release week"]
        self.assertEqual(rejected[9], "rejected")
        self.assertEqual(rejected[10], "Priya Raghavan")
        self.assertNotEqual(rejected[11], "")

        approved = by_reason["Family function in Hyderabad"]
        self.assertEqual(approved[9], "approved")
        self.assertEqual(approved[10], "Priya Raghavan")

        cancelled = by_reason["Earlier plan for a long weekend"]
        self.assertEqual(cancelled[9], "cancelled")

    # -- payroll.csv ------------------------------------------------------------------
    def test_payroll_csv_export_and_fallbacks(self):
        self.login_admin()
        runs = self.query(
            """SELECT pr.id, pr.month, pr.status, COUNT(p.id) AS slip_count
               FROM payroll_runs pr LEFT JOIN payslips p ON p.payroll_run_id = pr.id
               GROUP BY pr.id ORDER BY pr.month DESC"""
        )
        self.assertGreaterEqual(len(runs), 3)
        latest = runs[0]

        # No run parameter: the latest run is exported.
        response = self.client.get("/reports/export/payroll.csv")
        self.assertEqual(response.status_code, 200)
        self.assertIn(f"payroll-{latest['month']}.csv", response.headers["Content-Disposition"])
        rows = parse_csv(response.data)
        self.assertEqual(rows[0], [
            "Month", "Employee ID", "Employee", "Department", "Basic", "HRA", "Allowances", "Gross",
            "PF", "TDS", "Professional Tax", "Leave Deduction", "Other Deductions", "Total Deductions",
            "Net Pay", "Unpaid Leave Days", "Run Status",
        ])
        self.assertEqual(len(rows) - 1, latest["slip_count"])
        self.assertTrue(all(row[0] == latest["month"] for row in rows[1:]))
        self.assertTrue(all(row[-1] == latest["status"] for row in rows[1:]))
        for row in rows[1:]:
            gross = float(row[7])
            deductions = float(row[13])
            net = float(row[14])
            self.assertAlmostEqual(gross - deductions, net, places=2)

        # Explicit older run id.
        older = runs[-1]
        explicit = self.client.get(f"/reports/export/payroll.csv?run={older['id']}")
        self.assertEqual(explicit.status_code, 200)
        self.assertIn(f"payroll-{older['month']}.csv", explicit.headers["Content-Disposition"])
        explicit_rows = parse_csv(explicit.data)
        self.assertEqual(len(explicit_rows) - 1, older["slip_count"])
        self.assertTrue(all(row[0] == older["month"] for row in explicit_rows[1:]))

        # Unknown or malformed run ids fall back to the latest run.
        for bad in ("999999", "abc", ""):
            fallback = self.client.get(f"/reports/export/payroll.csv?run={bad}")
            self.assertEqual(fallback.status_code, 200)
            self.assertIn(f"payroll-{latest['month']}.csv", fallback.headers["Content-Disposition"])

        # With no runs at all, the export redirects back with an explanation.
        self.execute("DELETE FROM payslips")
        self.execute("DELETE FROM payroll_runs")
        empty = self.client.get("/reports/export/payroll.csv", follow_redirects=True)
        self.assertEqual(empty.status_code, 200)
        self.assertFlash(empty, "There are no payroll runs to export yet. Run payroll first.")

    # -- search API ---------------------------------------------------------------------
    def test_search_api_for_employees_and_departments(self):
        self.login_employee()

        response = self.client.get("/api/search?q=priya")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["query"], "priya")
        self.assertEqual(len(data["employees"]), 1)
        person = data["employees"][0]
        self.assertEqual(person["name"], "Priya Raghavan")
        self.assertEqual(person["code"], "PD-001")
        self.assertEqual(person["designation"], "Head of People & Culture")
        self.assertEqual(person["department"], "People & Culture")
        self.assertEqual(person["status"], "active")
        self.assertEqual(person["initials"], "PR")
        self.assertEqual(person["url"], f"/employees/{self.priya}")
        self.assertIsInstance(person["tone"], int)
        # Contact details never leak through search results.
        self.assertNotIn("email", person)
        self.assertNotIn("priya.raghavan", response.get_data(as_text=True))
        self.assertEqual(data["departments"], [])

        # Department match: employees in that team plus the department entry.
        dept = self.query("SELECT * FROM departments WHERE code = 'PPL'")[0]
        headcount = self.scalar(
            "SELECT COUNT(*) FROM employees WHERE department_id = ? AND status IN ('active', 'probation')", (dept["id"],)
        )
        data = self.client.get("/api/search?q=people").get_json()
        self.assertEqual(len(data["departments"]), 1)
        entry = data["departments"][0]
        self.assertEqual(entry["name"], "People & Culture")
        self.assertEqual(entry["code"], "PPL")
        self.assertEqual(entry["headcount"], headcount)
        self.assertEqual(entry["url"], f"/employees?department={dept['id']}")  # employees browse the directory
        names = {e["name"] for e in data["employees"]}
        self.assertTrue({"Priya Raghavan", "Neha Kulkarni", "Vikram Desai"} <= names)

        # Employee ID codes and designations are searchable too.
        data = self.client.get("/api/search?q=PD-009").get_json()
        self.assertEqual([e["name"] for e in data["employees"]], ["Meera Krishnan"])

        # Inactive leavers are hidden from employees.
        data = self.client.get("/api/search?q=karan").get_json()
        self.assertEqual(data["employees"], [])

        # Query with no matches and blank query.
        empty = self.client.get("/api/search?q=zzzzzz").get_json()
        self.assertEqual(empty, {"query": "zzzzzz", "employees": [], "departments": []})
        blank = self.client.get("/api/search?q=%20%20").get_json()
        self.assertEqual(blank, {"query": "", "employees": [], "departments": []})

        # Result limits keep the dropdown manageable.
        capped = self.client.get("/api/search?q=a").get_json()
        self.assertEqual(len(capped["employees"]), 6)
        self.assertLessEqual(len(capped["departments"]), 4)

    def test_search_api_for_admins_includes_inactive_and_admin_links(self):
        self.login_admin()
        data = self.client.get("/api/search?q=karan").get_json()
        self.assertEqual([e["name"] for e in data["employees"]], ["Karan Bedi"])
        self.assertEqual(data["employees"][0]["status"], "inactive")
        karan = self.scalar("SELECT id FROM employees WHERE email = 'karan.bedi@arkalabs.test'")
        self.assertEqual(data["employees"][0]["url"], f"/employees/{karan}")

        dept = self.query("SELECT * FROM departments WHERE code = 'ENG'")[0]
        data = self.client.get("/api/search?q=ENG").get_json()
        engineering = next(d for d in data["departments"] if d["name"] == "Engineering")
        self.assertEqual(engineering["url"], "/departments")
        self.assertEqual(engineering["headcount"], self.scalar(
            "SELECT COUNT(*) FROM employees WHERE department_id = ? AND status IN ('active', 'probation')", (dept["id"],)
        ))

        # Admin search via the API never returns email either.
        raw = self.client.get("/api/search?q=aarav").get_data(as_text=True)
        self.assertNotIn("email", raw)

    # -- announcements ---------------------------------------------------------------------
    def test_announcements_create_validate_and_delete(self):
        self.login_admin()
        before = self.scalar("SELECT COUNT(*) FROM announcements")

        response = self.post("/announcements", {
            "title": "Diwali holiday calendar",
            "body": "The office will be closed next Friday for Diwali. Enjoy the long weekend!",
            "category": "Policy",
            "pinned": "1",
            "next": "/dashboard",
        }, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertFlash(response, "Notice posted to the company board.")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM announcements"), before + 1)

        row = self.query("SELECT * FROM announcements ORDER BY id DESC LIMIT 1")[0]
        self.assertEqual(row["title"], "Diwali holiday calendar")
        self.assertEqual(row["category"], "Policy")
        self.assertEqual(row["pinned"], 1)
        self.assertEqual(row["author_id"], self.priya)

        # Pinned notices appear on the admin dashboard.
        dashboard = self.get_main("/dashboard")
        self.assertIn("Diwali holiday calendar", dashboard)
        self.assertIn("Pinned", dashboard)

        # An unknown category falls back to "Update" and an unsafe next is ignored.
        response = self.post("/announcements", {
            "title": "Parking reminder",
            "body": "Please use the basement bays while the front lot is resurfaced.",
            "category": "Gossip",
            "next": "https://evil.example/phish",
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/dashboard"))
        row = self.query("SELECT * FROM announcements ORDER BY id DESC LIMIT 1")[0]
        self.assertEqual(row["category"], "Update")
        self.assertEqual(row["pinned"], 0)

        # Validation errors leave the board untouched.
        count = self.scalar("SELECT COUNT(*) FROM announcements")
        cases = [
            ({"title": "Hi", "body": "A perfectly fine message."}, "Please give the notice a title (at least 3 characters)."),
            ({"title": "Fine title", "body": "Hey"}, "Please write a short message (at least 5 characters)."),
            ({"title": "x" * 121, "body": "A perfectly fine message."}, "Please keep the title under 120 and the message under 1000 characters."),
            ({"title": "Fine title", "body": "x" * 1001}, "Please keep the title under 120 and the message under 1000 characters."),
        ]
        for data, message in cases:
            payload = {"category": "Update", **data}
            response = self.post("/announcements", payload, follow_redirects=True)
            self.assertFlash(response, message)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM announcements"), count)

        # Delete an existing notice and handle a missing one.
        target_id = row["id"]
        response = self.post(f"/announcements/{target_id}/delete", {}, follow_redirects=True)
        self.assertFlash(response, "Notice removed.")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM announcements WHERE id = ?", (target_id,)), 0)

        response = self.post("/announcements/999999/delete", {}, follow_redirects=True)
        self.assertFlash(response, "Notice not found.")

        # Employees cannot post or delete notices.
        employee_client = self.app.test_client()
        self.login_employee(client=employee_client)
        token = self.token(client=employee_client)
        self.assertEqual(employee_client.post("/announcements", data={
            "title": "Not allowed", "body": "Employees cannot post notices.", "_csrf_token": token,
        }).status_code, 403)
        self.assertEqual(employee_client.post("/announcements/1/delete", data={"_csrf_token": token}).status_code, 403)

    # -- dashboards ---------------------------------------------------------------------------
    def test_dashboards_render_for_each_role(self):
        # Signed out: root sends you to login.
        response = self.client.get("/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])

        self.login_admin()
        response = self.client.get("/")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/dashboard"))

        admin_dash = self.get_main("/dashboard")
        for heading in ("Attendance pulse", "Notice board", "Headcount by team", "Celebrations ahead", "Recent activity"):
            self.assertIn(heading, admin_dash)
        self.assertIn("Quarterly town hall & Values Awards", admin_dash)
        self.assertIn("Scheduled dental procedure and recovery.", admin_dash)  # pending queue preview
        self.assertIn("Leave requests", admin_dash)

        self.logout()
        self.login_employee()
        emp_dash = self.get_main("/dashboard")
        for heading in ("Leave balances", "Notice board", "Team time off", "Celebrations ahead"):
            self.assertIn(heading, emp_dash)
        self.assertIn("Quarterly town hall & Values Awards", emp_dash)
        self.assertIn("Aarav", emp_dash)
        # Admin-only queue details and other people's reasons are not shown.
        self.assertNotIn("Scheduled dental procedure and recovery.", emp_dash)
        self.assertNotIn("Personal errand during release week", emp_dash)
        self.assertNotIn("Payroll history", emp_dash)

    def test_employee_directory_and_profile_render_for_colleagues(self):
        self.login_employee()
        directory = self.get_main("/employees?q=priya")
        self.assertIn("Priya Raghavan", directory)
        self.assertNotIn("Add employee", directory)
        profile = self.get_main(f"/employees/{self.priya}")
        self.assertIn("Priya Raghavan", profile)
        self.assertNotIn("Annual CTC", profile)

    def test_not_found_and_bad_request_pages(self):
        self.login_admin()
        response = self.client.get("/no-such-page")
        self.assertEqual(response.status_code, 404)
        self.assertIn("couldn't find that page", response.get_data(as_text=True).replace("&#39;", "'"))
        self.assertEqual(self.client.get(f"/employees/999999").status_code, 404)
        self.assertEqual(self.client.get("/departments/999999/edit").status_code, 404)
        # Unknown HTTP method on a POST-only endpoint is still a friendly error page.
        self.assertEqual(self.client.get("/attendance/update").status_code, 405)


if __name__ == "__main__":
    unittest.main()
