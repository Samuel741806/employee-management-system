"""Employee directory, profile, create/edit and CSV export."""
from __future__ import annotations

import html
import unittest
from datetime import date, timedelta

from ems.utils import inr
from tests.helpers import (
    ADMIN_EMAIL,
    DEFAULT_PASSWORD,
    EMPLOYEE_EMAIL,
    PeopleDeskTestCase,
    parse_csv,
)


class EmployeeTests(PeopleDeskTestCase):
    def valid_form(self, **overrides):
        dept_id = self.scalar("SELECT id FROM departments ORDER BY id LIMIT 1")
        data = {
            "first_name": "Nisha",
            "last_name": "Testhire",
            "email": "nisha.testhire@arkalabs.test",
            "phone": "+91 98450 12345",
            "date_of_birth": "1996-04-12",
            "location": "Bengaluru",
            "address": "12 Test Lane, Bengaluru",
            "designation": "Data Analyst",
            "department_id": str(dept_id),
            "manager_id": "",
            "employment_type": "Full-time",
            "work_mode": "Hybrid",
            "status": "active",
            "join_date": date.today().isoformat(),
            "exit_date": "",
            "annual_ctc": "1350000",
            "bio": "Turns messy spreadsheets into decisions.",
            "emergency_name": "Ravi Krishnan",
            "emergency_phone": "+91 98450 12346",
        }
        data.update(overrides)
        return data

    # -- directory & profile ------------------------------------------------
    def test_directory_lists_filters_and_paginates(self):
        self.login_admin()
        first = self.query(
            """SELECT first_name, last_name FROM employees
               WHERE status = 'active' ORDER BY first_name COLLATE NOCASE, last_name COLLATE NOCASE LIMIT 1"""
        )[0]
        text = self.get_main("/employees")
        self.assertIn(f"{first['first_name']} {first['last_name']}", text)
        self.assertEqual(self.client.get("/employees?page=2").status_code, 200)

        text = self.get_main("/employees?q=priya")
        self.assertIn("Priya Raghavan", text)
        self.assertNotIn("Aarav Nair", text)

        text = self.get_main("/employees?q=aarav")
        self.assertIn("Aarav Nair", text)
        self.assertNotIn("Priya Raghavan", text)

        inactive = self.query("SELECT first_name, last_name FROM employees WHERE status = 'inactive' LIMIT 1")[0]
        text = self.get_main("/employees?status=inactive")
        self.assertIn(f"{inactive['first_name']} {inactive['last_name']}", text)
        self.assertNotIn("Aarav Nair", text)

        aarav = self.employee_id("aarav.nair@arkalabs.test")
        dept_id = self.scalar("SELECT department_id FROM employees WHERE id = ?", (aarav,))
        text = self.get_main(f"/employees?department={dept_id}")
        self.assertIn("Aarav Nair", text)

    def test_employee_can_browse_directory_and_public_profiles(self):
        priya = self.scalar("SELECT employee_id FROM users WHERE email = ?", (ADMIN_EMAIL,))
        priya_ctc = self.scalar("SELECT annual_ctc FROM employees WHERE id = ?", (priya,))

        self.login_employee()
        directory = self.get_text("/employees")
        self.assertNotIn("Add employee", directory)

        # Another colleague's profile is visible, but compensation and private data are hidden.
        text = self.get_main(f"/employees/{priya}")
        self.assertIn("Priya Raghavan", text)
        self.assertIn("Directory profile", text)
        self.assertNotIn("Annual CTC", text)
        self.assertNotIn(inr(priya_ctc), text)
        self.assertNotIn("Leave balances", text)
        self.assertNotIn("Recent attendance", text)
        self.assertNotIn("Leave history", text)
        self.assertNotIn("Emergency contact", text)

        # Own profile shows the private sections.
        aarav = self.employee_id("aarav.nair@arkalabs.test")
        own = self.get_main(f"/employees/{aarav}")
        self.assertIn("Compensation", own)
        self.assertIn("Leave balances", own)
        self.assertIn("Aarav Nair", own)

    def test_admin_profile_shows_private_sections(self):
        self.login_admin()
        aarav = self.employee_id("aarav.nair@arkalabs.test")
        aarav_ctc = self.scalar("SELECT annual_ctc FROM employees WHERE id = ?", (aarav,))
        text = self.get_main(f"/employees/{aarav}")
        self.assertIn("Compensation", text)
        self.assertIn("Annual CTC", text)
        self.assertIn(inr(aarav_ctc), text)
        self.assertIn("Emergency contact", text)
        self.assertEqual(self.client.get(f"/employees/{aarav}/edit").status_code, 200)

    # -- create -------------------------------------------------------------
    def test_create_employee_creates_login_balances_and_profile(self):
        self.login_admin()
        before = self.scalar("SELECT COUNT(*) FROM employees")
        response = self.post("/employees/new", self.valid_form())
        self.assertEqual(response.status_code, 302)
        self.assertRegex(response.headers["Location"], r"/employees/\d+$")

        new_id = self.scalar("SELECT id FROM employees WHERE email = ?", ("nisha.testhire@arkalabs.test",))
        self.assertIsNotNone(new_id)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM employees"), before + 1)

        emp = self.query("SELECT * FROM employees WHERE id = ?", (new_id,))[0]
        self.assertEqual(emp["first_name"], "Nisha")
        self.assertEqual(emp["last_name"], "Testhire")
        self.assertEqual(emp["designation"], "Data Analyst")
        self.assertEqual(emp["employment_type"], "Full-time")
        self.assertEqual(emp["work_mode"], "Hybrid")
        self.assertEqual(emp["status"], "active")
        self.assertAlmostEqual(emp["annual_ctc"], 1350000.0)
        self.assertTrue(emp["emp_code"].startswith("PD-"))
        self.assertIsNone(emp["exit_date"])

        user = self.query("SELECT * FROM users WHERE employee_id = ?", (new_id,))[0]
        self.assertEqual(user["email"], "nisha.testhire@arkalabs.test")
        self.assertEqual(user["role"], "employee")

        balance_count = self.scalar("SELECT COUNT(*) FROM leave_balances WHERE employee_id = ? AND year = ?", (new_id, date.today().year))
        self.assertEqual(balance_count, self.scalar("SELECT COUNT(*) FROM leave_types"))

        page = self.client.get(response.headers["Location"])
        self.assertEqual(page.status_code, 200)
        self.assertFlash(page, "was added as", "nisha.testhire@arkalabs.test", f"temporary password {DEFAULT_PASSWORD}")

        # The new teammate can sign in immediately with the temporary password.
        fresh = self.app.test_client()
        login = self.login("nisha.testhire@arkalabs.test", DEFAULT_PASSWORD, client=fresh)
        self.assertEqual(login.status_code, 302)
        dashboard = fresh.get("/dashboard")
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn("Nisha", dashboard.get_data(as_text=True))

    def test_create_employee_with_admin_access(self):
        self.login_admin()
        response = self.post("/employees/new", self.valid_form(give_admin="1"))
        self.assertEqual(response.status_code, 302)
        new_id = self.scalar("SELECT id FROM employees WHERE email = ?", ("nisha.testhire@arkalabs.test",))
        user = self.query("SELECT * FROM users WHERE employee_id = ?", (new_id,))[0]
        self.assertEqual(user["role"], "admin")
        page = self.client.get(response.headers["Location"])
        self.assertFlash(page, "with HR admin access")

        admin_client = self.app.test_client()
        self.assertEqual(self.login("nisha.testhire@arkalabs.test", DEFAULT_PASSWORD, client=admin_client).status_code, 302)
        self.assertEqual(admin_client.get("/departments").status_code, 200)

    def test_create_employee_validation_errors(self):
        self.login_admin()
        before = self.scalar("SELECT COUNT(*) FROM employees")

        response = self.post("/employees/new", {})
        self.assertEqual(response.status_code, 422)
        text = response.get_data(as_text=True)
        for message in (
            "First name is required",
            "Last name is required",
            "Enter a valid work email address",
            "Choose a department",
            "Job title is required",
            "Join date is required",
        ):
            self.assertIn(message, text)

        # Duplicate work email of an existing employee.
        response = self.post("/employees/new", self.valid_form(email="aarav.nair@arkalabs.test"))
        self.assertEqual(response.status_code, 422)
        self.assertIn("Another employee already uses that work email.", response.get_data(as_text=True))

        # Email that belongs to a login account (the admin's sign-in address is not a work email).
        response = self.post("/employees/new", self.valid_form(email=ADMIN_EMAIL))
        self.assertEqual(response.status_code, 422)
        self.assertIn("That email is already tied to another login account.", response.get_data(as_text=True))

        # Invalid email, bad CTC, future join date, new employee marked inactive, bad manager, bad DOB.
        response = self.post("/employees/new", self.valid_form(
            email="not-an-email",
            annual_ctc="abc",
            join_date=(date.today() + timedelta(days=200)).isoformat(),
            status="inactive",
            manager_id="999999",
            date_of_birth=date.today().isoformat(),
            department_id="999999",
        ))
        self.assertEqual(response.status_code, 422)
        text = html.unescape(response.get_data(as_text=True))
        for message in (
            "Annual CTC must be a valid non-negative number.",
            "Join date can't be more than six months in the future.",
            "New employees should start as Active or Probation.",
            "Choose a valid manager.",
            "Date of birth must be a valid past date.",
            "Choose a department.",
        ):
            self.assertIn(message, text)

        self.assertEqual(self.scalar("SELECT COUNT(*) FROM employees"), before)

    # -- edit ---------------------------------------------------------------
    def test_edit_employee_updates_profile_and_login_email(self):
        self.login_admin()
        self.assertEqual(self.post("/employees/new", self.valid_form()).status_code, 302)
        new_id = self.scalar("SELECT id FROM employees WHERE email = ?", ("nisha.testhire@arkalabs.test",))

        payload = self.employee_payload(
            new_id,
            designation="Senior Data Analyst",
            work_mode="Remote",
            annual_ctc="18,00,000",
            status="probation",
            email="nisha.renamed@arkalabs.test",
            phone="+91 90000 00000",
            manager_id=str(self.scalar("SELECT id FROM employees WHERE email = 'aarav.nair@arkalabs.test'")),
        )
        response = self.post(f"/employees/{new_id}/edit", payload)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith(f"/employees/{new_id}"))
        page = self.client.get(response.headers["Location"])
        self.assertFlash(page, "profile has been updated")

        emp = self.query("SELECT * FROM employees WHERE id = ?", (new_id,))[0]
        self.assertEqual(emp["designation"], "Senior Data Analyst")
        self.assertEqual(emp["work_mode"], "Remote")
        self.assertEqual(emp["status"], "probation")
        self.assertAlmostEqual(emp["annual_ctc"], 1800000.0)
        self.assertEqual(emp["email"], "nisha.renamed@arkalabs.test")
        self.assertEqual(emp["phone"], "+91 90000 00000")
        self.assertIsNone(emp["exit_date"])

        user = self.query("SELECT * FROM users WHERE employee_id = ?", (new_id,))[0]
        self.assertEqual(user["email"], "nisha.renamed@arkalabs.test")
        self.assertEqual(user["role"], "employee")

        # Login follows the new email; the old address stops working.
        old_client = self.app.test_client()
        self.assertEqual(self.login("nisha.testhire@arkalabs.test", DEFAULT_PASSWORD, client=old_client).status_code, 401)
        new_client = self.app.test_client()
        self.assertEqual(self.login("nisha.renamed@arkalabs.test", DEFAULT_PASSWORD, client=new_client).status_code, 302)

    def test_admin_cannot_deactivate_or_demote_themselves(self):
        self.login_admin()
        priya = self.scalar("SELECT employee_id FROM users WHERE email = ?", (ADMIN_EMAIL,))

        response = self.post(f"/employees/{priya}/edit", self.employee_payload(priya, status="inactive"))
        self.assertEqual(response.status_code, 422)
        self.assertIn("can't deactivate your own employee profile", html.unescape(response.get_data(as_text=True)))
        self.assertEqual(self.scalar("SELECT status FROM employees WHERE id = ?", (priya,)), "active")

        without_admin = self.employee_payload(priya)
        without_admin.pop("give_admin", None)
        response = self.post(f"/employees/{priya}/edit", without_admin)
        self.assertEqual(response.status_code, 422)
        self.assertIn("can't remove your own HR admin access", html.unescape(response.get_data(as_text=True)))
        self.assertEqual(self.scalar("SELECT role FROM users WHERE employee_id = ?", (priya,)), "admin")

        # An employee cannot be their own manager.
        response = self.post(f"/employees/{priya}/edit", self.employee_payload(priya, manager_id=str(priya)))
        self.assertEqual(response.status_code, 422)
        self.assertIn("can't be their own manager", html.unescape(response.get_data(as_text=True)))

    def test_promote_and_demote_employee_admin_access(self):
        other = self.other_active_user()
        emp_id = other["employee_id"]

        self.login_admin()
        response = self.post(f"/employees/{emp_id}/edit", self.employee_payload(emp_id, give_admin="1"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.scalar("SELECT role FROM users WHERE employee_id = ?", (emp_id,)), "admin")

        colleague = self.app.test_client()
        self.assertEqual(self.login(other["email"], DEFAULT_PASSWORD, client=colleague).status_code, 302)
        self.assertEqual(colleague.get("/departments").status_code, 200)

        # Demote again: the same session keeps working but loses admin pages.
        demote_payload = self.employee_payload(emp_id)
        demote_payload.pop("give_admin", None)
        response = self.post(f"/employees/{emp_id}/edit", demote_payload)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.scalar("SELECT role FROM users WHERE employee_id = ?", (emp_id,)), "employee")
        self.assertEqual(colleague.get("/departments").status_code, 403)
        self.assertEqual(colleague.get("/dashboard").status_code, 200)

    def test_deactivating_employee_blocks_login_and_revokes_sessions(self):
        other = self.other_active_user()
        emp_id = other["employee_id"]
        session = self.app.test_client()
        self.assertEqual(self.login(other["email"], DEFAULT_PASSWORD, client=session).status_code, 302)

        self.login_admin()
        response = self.post(f"/employees/{emp_id}/edit", self.employee_payload(emp_id, status="inactive"))
        self.assertEqual(response.status_code, 302)

        emp = self.query("SELECT * FROM employees WHERE id = ?", (emp_id,))[0]
        self.assertEqual(emp["status"], "inactive")
        self.assertEqual(emp["exit_date"], date.today().isoformat())

        # Existing session is signed out on the next request.
        after = session.get("/dashboard")
        self.assertEqual(after.status_code, 302)
        self.assertIn("/login", after.headers["Location"])

        # Fresh login is refused.
        fresh = self.app.test_client()
        response = self.login(other["email"], DEFAULT_PASSWORD, client=fresh)
        self.assertEqual(response.status_code, 403)
        self.assertFlash(response, "no longer active")

    def test_editing_employee_without_login_recreates_account(self):
        self.login_admin()
        self.assertEqual(self.post("/employees/new", self.valid_form()).status_code, 302)
        new_id = self.scalar("SELECT id FROM employees WHERE email = ?", ("nisha.testhire@arkalabs.test",))
        self.execute("DELETE FROM users WHERE employee_id = ?", (new_id,))

        response = self.post(f"/employees/{new_id}/edit", self.employee_payload(new_id, give_admin="1"))
        self.assertEqual(response.status_code, 302)
        user = self.query("SELECT * FROM users WHERE employee_id = ?", (new_id,))[0]
        self.assertEqual(user["role"], "admin")
        self.assertEqual(user["email"], "nisha.testhire@arkalabs.test")

    def test_edit_missing_employee_returns_404(self):
        self.login_admin()
        self.assertEqual(self.client.get("/employees/999999/edit").status_code, 404)
        self.assertEqual(self.post("/employees/999999/edit", self.valid_form()).status_code, 404)

    # -- export -------------------------------------------------------------
    def test_export_employees_csv(self):
        self.login_admin()
        response = self.client.get("/employees/export")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers["Content-Type"].startswith("text/csv"))
        self.assertIn("attachment", response.headers["Content-Disposition"])
        self.assertIn(".csv", response.headers["Content-Disposition"])

        rows = parse_csv(response.data)
        self.assertEqual(rows[0][:6], ["Employee ID", "First Name", "Last Name", "Work Email", "Phone", "Department"])
        self.assertIn("Annual CTC (INR)", rows[0])
        total = self.scalar("SELECT COUNT(*) FROM employees")
        self.assertEqual(len(rows) - 1, total)
        emails = [row[3] for row in rows[1:]]
        self.assertIn("priya.raghavan@arkalabs.test", emails)
        self.assertIn("aarav.nair@arkalabs.test", emails)


if __name__ == "__main__":
    unittest.main()
