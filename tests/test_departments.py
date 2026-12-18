"""Department management (admin only)."""
from __future__ import annotations

import html
import unittest

from tests.helpers import PeopleDeskTestCase


class DepartmentTests(PeopleDeskTestCase):
    def setUp(self):
        super().setUp()
        self.login_admin()

    def save(self, follow=True, **data):
        payload = {"name": "Research & Innovation", "code": "RNI", "description": "Applied AI bets.", "color": "#4A68D8", "head_id": ""}
        payload.update(data)
        return self.post("/departments/save", payload, follow_redirects=follow)

    def test_index_lists_departments(self):
        response = self.client.get("/departments")
        self.assertEqual(response.status_code, 200)
        text = response.get_data(as_text=True)
        self.assertIn("Engineering", text)
        self.assertIn("Customer Success", text)
        self.assertIn("Departments", text)

    def test_create_department(self):
        dept_count = self.scalar("SELECT COUNT(*) FROM departments")
        head = self.employee_id("aarav.nair@arkalabs.test")
        response = self.save(code="rni", color="#d95d39", head_id=str(head))
        self.assertEqual(response.status_code, 200)  # followed redirect
        self.assertFlash(response, "Research & Innovation has been added as a department.")

        self.assertEqual(self.scalar("SELECT COUNT(*) FROM departments"), dept_count + 1)
        row = self.query("SELECT * FROM departments WHERE name = 'Research & Innovation'")[0]
        self.assertEqual(row["code"], "RNI")
        self.assertEqual(row["color"], "#D95D39")
        self.assertEqual(row["description"], "Applied AI bets.")
        self.assertEqual(row["head_id"], head)

    def test_update_department(self):
        dept = self.query("SELECT * FROM departments WHERE name = 'Engineering'")[0]
        response = self.save(id=str(dept["id"]), name="Engineering", code="ENG", description="Updated description", color="#112233", head_id="")
        self.assertEqual(response.status_code, 200)
        self.assertFlash(response, "Engineering has been updated.")

        row = self.query("SELECT * FROM departments WHERE id = ?", (dept["id"],))[0]
        self.assertEqual(row["description"], "Updated description")
        self.assertEqual(row["color"], "#112233")
        self.assertIsNone(row["head_id"])  # clearing the head works

    def test_validation_errors_do_not_change_data(self):
        before = self.scalar("SELECT COUNT(*) FROM departments")
        cases = [
            ({"name": "A"}, "Department name must be between 2 and 60 characters."),
            ({"code": "X"}, "Department code should be"),
            ({"code": "TOOLONG"}, "Department code should be"),
            ({"color": "blue"}, "Pick a valid accent colour."),
            ({"description": "x" * 321}, "Keep the description under 320 characters."),
            ({"head_id": "999999"}, "Choose an active employee as department head."),
        ]
        for overrides, message in cases:
            response = self.save(**overrides)
            self.assertEqual(response.status_code, 200, overrides)
            self.assertIn(message, html.unescape(response.get_data(as_text=True)), overrides)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM departments"), before)

        # Duplicate name is rejected.
        response = self.save(name="engineering")
        self.assertFlash(response, "A department with that name already exists.")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM departments"), before)

        # Inactive employees cannot be picked as head.
        inactive_id = self.scalar("SELECT id FROM employees WHERE status = 'inactive' LIMIT 1")
        response = self.save(head_id=str(inactive_id))
        self.assertFlash(response, "Choose an active employee as department head.")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM departments"), before)

    def test_unknown_or_malformed_department_ids(self):
        before = self.scalar("SELECT COUNT(*) FROM departments")
        response = self.save(id="999999")
        self.assertFlash(response, "couldn't be found.")
        response = self.save(id="not-a-number")
        self.assertFlash(response, "couldn't be found.")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM departments"), before)

    def test_delete_blocked_while_department_has_members(self):
        dept = self.query("SELECT * FROM departments WHERE name = 'Engineering'")[0]
        members = self.scalar("SELECT COUNT(*) FROM employees WHERE department_id = ?", (dept["id"],))
        self.assertGreater(members, 0)

        response = self.post(f"/departments/{dept['id']}/delete", {}, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertFlash(response, f"Engineering still has {members} employee")
        self.assertIn("Move them to another department before deleting it.", html.unescape(response.get_data(as_text=True)))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM departments WHERE id = ?", (dept["id"],)), 1)

    def test_delete_empty_department_and_missing_department(self):
        self.assertEqual(self.save().status_code, 200)
        dept_id = self.scalar("SELECT id FROM departments WHERE name = 'Research & Innovation'")

        response = self.post(f"/departments/{dept_id}/delete", {}, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertFlash(response, "Research & Innovation has been removed.")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM departments WHERE id = ?", (dept_id,)), 0)

        response = self.post(f"/departments/{dept_id}/delete", {}, follow_redirects=True)
        self.assertFlash(response, "couldn't be found.")


if __name__ == "__main__":
    unittest.main()
