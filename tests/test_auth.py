"""Authentication, session security, CSRF and role-based access control."""
from __future__ import annotations

import unittest
from urllib.parse import unquote

from tests.helpers import (
    ADMIN_EMAIL,
    ADMIN_PASSWORD,
    DEFAULT_PASSWORD,
    EMPLOYEE_EMAIL,
    EMPLOYEE_PASSWORD,
    PeopleDeskTestCase,
)


class AuthTests(PeopleDeskTestCase):
    def test_login_page_shows_demo_accounts(self):
        response = self.client.get("/login")
        self.assertEqual(response.status_code, 200)
        text = response.get_data(as_text=True)
        self.assertIn(ADMIN_EMAIL, text)
        self.assertIn(EMPLOYEE_EMAIL, text)
        self.assertIn("PeopleDesk", text)

    def test_protected_pages_redirect_to_login(self):
        for path in (
            "/", "/dashboard", "/employees", "/departments", "/attendance",
            "/leave", "/payroll", "/reports", "/payslips", "/account",
        ):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 302, path)
            self.assertIn("/login", response.headers["Location"])

        response = self.client.get("/leave?status=pending")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login?next=/leave?status=pending", unquote(response.headers["Location"]))

    def test_api_requires_login_and_returns_json_401(self):
        response = self.client.get("/api/search?q=priya")
        self.assertEqual(response.status_code, 401)
        self.assertTrue(response.is_json)
        self.assertIn("Authentication required", response.get_json()["error"])

    def test_invalid_login_returns_401(self):
        response = self.login(ADMIN_EMAIL, "wrong-password")
        self.assertEqual(response.status_code, 401)
        self.assertFlash(response, "combination doesn't match our records")
        # still signed out
        self.assertEqual(self.client.get("/dashboard").status_code, 302)

    def test_unknown_email_returns_401(self):
        response = self.login("nobody@peopledesk.test", "Whatever@123")
        self.assertEqual(response.status_code, 401)
        self.assertFlash(response, "doesn't match our records")

    def test_admin_login_and_logout(self):
        response = self.login_admin()
        self.assertTrue(response.headers["Location"].endswith("/dashboard"))

        dashboard = self.client.get("/dashboard")
        self.assertEqual(dashboard.status_code, 200)
        text = self.get_text("/dashboard")
        self.assertIn("Priya", text)
        for label in ("Employees", "Departments", "Payroll", "Reports"):
            self.assertIn(label, text)

        response = self.logout()
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])

        # Session is gone after logout.
        after = self.client.get("/dashboard")
        self.assertEqual(after.status_code, 302)
        self.assertIn("/login", after.headers["Location"])
        login_page = self.client.get("/login")
        self.assertFlash(login_page, "You've been signed out securely.")

    def test_employee_login_gets_self_service_dashboard(self):
        self.login_employee()
        text = self.get_text("/dashboard")
        self.assertIn("Aarav", text)
        self.assertIn("My attendance", text)
        self.assertIn("Payslips", text)
        # Admin-only navigation is not advertised to employees.
        self.assertNotIn("Payroll processing", text)

    def test_login_honours_safe_next_only(self):
        client = self.app.test_client()
        response = self.login(next_url="/leave", client=client)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/leave"))

        client = self.app.test_client()
        response = self.login(next_url="https://evil.example/phish", client=client)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/dashboard"))

        client = self.app.test_client()
        response = self.login(next_url="//evil.example", client=client)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/dashboard"))

    def test_post_requires_valid_csrf_token(self):
        # Missing token on login.
        response = self.client.post("/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
        self.assertEqual(response.status_code, 400)
        self.assertIn("Bad request", response.get_data(as_text=True))

        # Wrong token on login.
        self.token(path="/login")
        response = self.client.post(
            "/login",
            data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD, "_csrf_token": "not-the-token"},
        )
        self.assertEqual(response.status_code, 400)

        # Logged in: admin POST without a token is rejected and changes nothing.
        self.login_admin()
        before = self.scalar("SELECT COUNT(*) FROM departments")
        response = self.client.post("/departments/save", data={
            "name": "Sneaky Team", "code": "SNK", "color": "#4A68D8", "description": "",
        })
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM departments"), before)

        response = self.client.post("/departments/save", data={
            "name": "Sneaky Team", "code": "SNK", "color": "#4A68D8", "description": "",
            "_csrf_token": "stale-or-forged",
        })
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM departments"), before)

    def test_csrf_header_is_accepted_for_api_style_posts(self):
        self.login_employee()
        token = self.token()
        response = self.client.post(
            "/attendance/clock-in",
            data={"mode": "remote"},
            headers={"X-CSRF-Token": token},
        )
        self.assertEqual(response.status_code, 302)
        aarav = self.employee_id("aarav.nair@arkalabs.test")
        row = self.query("SELECT * FROM attendance WHERE employee_id = ? AND work_date = date('now', 'localtime')", (aarav,))
        self.assertEqual(len(row), 1)
        self.assertEqual(row[0]["status"], "remote")

    def test_employee_is_blocked_from_admin_pages_and_actions(self):
        self.login_employee()
        admin_pages = (
            "/departments", "/payroll", "/reports", "/employees/new",
            "/employees/1/edit", "/employees/export",
            "/attendance/export", "/reports/export/employees.csv",
            "/reports/export/attendance.csv", "/reports/export/leave.csv",
            "/reports/export/payroll.csv",
        )
        for path in admin_pages:
            response = self.client.get(path)
            self.assertEqual(response.status_code, 403, path)
            self.assertIn("Not available for your role", response.get_data(as_text=True))

        before = {
            "departments": self.scalar("SELECT COUNT(*) FROM departments"),
            "employees": self.scalar("SELECT COUNT(*) FROM employees"),
            "runs": self.scalar("SELECT COUNT(*) FROM payroll_runs"),
            "pending": self.scalar("SELECT COUNT(*) FROM leave_requests WHERE status = 'pending'"),
        }
        admin_posts = (
            ("/employees/new", {"first_name": "X"}),
            ("/departments/save", {"name": "Nope", "code": "NP", "color": "#4A68D8"}),
            ("/departments/1/delete", {}),
            ("/attendance/update", {"employee_id": "1", "work_date": "2026-01-01", "status": "absent"}),
            ("/leave/1/review", {"action": "approve"}),
            ("/announcements", {"title": "Hi", "body": "Body"}),
            ("/payroll/run", {"month": "2020-01"}),
            ("/payroll/1/pay", {}),
        )
        for path, data in admin_posts:
            response = self.post(path, data)
            self.assertEqual(response.status_code, 403, path)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM departments"), before["departments"])
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM employees"), before["employees"])
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM payroll_runs"), before["runs"])
        self.assertEqual(
            self.scalar("SELECT COUNT(*) FROM leave_requests WHERE status = 'pending'"), before["pending"]
        )

    def test_payslip_access_control(self):
        aarav = self.employee_id("aarav.nair@arkalabs.test")
        own_payslip = self.scalar(
            "SELECT id FROM payslips WHERE employee_id = ? ORDER BY id DESC LIMIT 1", (aarav,)
        )
        other_row = self.query(
            "SELECT id, employee_id FROM payslips WHERE employee_id != ? ORDER BY id LIMIT 1", (aarav,)
        )[0]
        self.assertIsNotNone(own_payslip)

        self.login_employee()
        self.assertEqual(self.client.get(f"/payslips/{own_payslip}").status_code, 200)
        self.assertEqual(self.client.get("/payslips").status_code, 200)
        self.assertEqual(self.client.get(f"/payslips/{other_row['id']}").status_code, 403)
        self.assertEqual(self.client.get("/payslips/999999").status_code, 404)

        admin = self.app.test_client()
        self.login_admin(client=admin)
        self.assertEqual(admin.get(f"/payslips/{other_row['id']}").status_code, 200)
        redirect = admin.get("/payslips")
        self.assertEqual(redirect.status_code, 302)
        self.assertTrue(redirect.headers["Location"].endswith("/payroll"))

    def test_inactive_employee_cannot_login_and_loses_existing_session(self):
        other = self.other_active_user()
        existing = self.app.test_client()
        response = self.login(other["email"], DEFAULT_PASSWORD, client=existing)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(existing.get("/dashboard").status_code, 200)

        self.execute("UPDATE employees SET status = 'inactive' WHERE id = ?", (other["employee_id"],))

        # Existing sessions are revoked on the next request.
        after = existing.get("/dashboard")
        self.assertEqual(after.status_code, 302)
        self.assertIn("/login", after.headers["Location"])

        # New logins are refused with a friendly explanation.
        fresh = self.app.test_client()
        response = self.login(other["email"], DEFAULT_PASSWORD, client=fresh)
        self.assertEqual(response.status_code, 403)
        self.assertFlash(response, "no longer active")

    def test_password_change_flow(self):
        self.login_employee()

        # Wrong current password.
        response = self.post("/account", {
            "current_password": "not-my-password",
            "new_password": "NewPass@2026",
            "confirm_password": "NewPass@2026",
        }, follow_redirects=True)
        self.assertFlash(response, "Your current password is incorrect.")

        # Weak password.
        response = self.post("/account", {
            "current_password": EMPLOYEE_PASSWORD,
            "new_password": "short",
            "confirm_password": "short",
        }, follow_redirects=True)
        self.assertFlash(response, "at least 8 characters and include a letter and a number")

        # Mismatch.
        response = self.post("/account", {
            "current_password": EMPLOYEE_PASSWORD,
            "new_password": "NewPass@2026",
            "confirm_password": "Different@2026",
        }, follow_redirects=True)
        self.assertFlash(response, "The two passwords do not match.")

        # Old password still works on a separate client.
        other_client = self.app.test_client()
        self.assertEqual(self.login(EMPLOYEE_EMAIL, EMPLOYEE_PASSWORD, client=other_client).status_code, 302)

        # Successful change.
        response = self.post("/account", {
            "current_password": EMPLOYEE_PASSWORD,
            "new_password": "NewPass@2026",
            "confirm_password": "NewPass@2026",
        }, follow_redirects=True)
        self.assertFlash(response, "Your password has been updated.")

        # Old password no longer works; the new one does.
        old_client = self.app.test_client()
        self.assertEqual(self.login(EMPLOYEE_EMAIL, EMPLOYEE_PASSWORD, client=old_client).status_code, 401)
        new_client = self.app.test_client()
        self.assertEqual(self.login(EMPLOYEE_EMAIL, "NewPass@2026", client=new_client).status_code, 302)

        # Reusing the current password is rejected.
        response = self.post("/account", {
            "current_password": "NewPass@2026",
            "new_password": "NewPass@2026",
            "confirm_password": "NewPass@2026",
        }, client=new_client, follow_redirects=True)
        self.assertFlash(response, "Please choose a password you haven't used here before.")

        # The original session still works after the password update (token rotated).
        self.assertEqual(self.client.get("/dashboard").status_code, 200)

    def test_security_headers_are_present(self):
        response = self.client.get("/login")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(response.headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(response.headers.get("Referrer-Policy"), "same-origin")
        self.assertIn("camera=()", response.headers.get("Permissions-Policy", ""))
        csp = response.headers.get("Content-Security-Policy", "")
        self.assertIn("default-src 'self'", csp)
        self.assertIn("script-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertIn("form-action 'self'", csp)
        self.assertEqual(response.headers.get("Cache-Control"), "no-store")

    def test_friendly_error_pages(self):
        # 404 while signed out
        response = self.client.get("/definitely-not-a-page")
        self.assertEqual(response.status_code, 404)
        self.assertIn("couldn't find that page", response.get_data(as_text=True).replace("&#39;", "'"))

        self.login_admin()
        self.assertEqual(self.client.get("/definitely-not-a-page").status_code, 404)
        self.assertEqual(self.client.get("/employees/999999").status_code, 404)
        self.assertEqual(self.client.get("/payroll/999999").status_code, 404)
        self.assertEqual(self.client.get("/payroll/999999/export").status_code, 404)


if __name__ == "__main__":
    unittest.main()
