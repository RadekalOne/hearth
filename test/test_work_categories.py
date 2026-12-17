import unittest
from test import test_work as fixtures


class WorkCategoryTests(unittest.TestCase):
    def setUp(self):
        fixtures.WorkTests.setUp(self)

    def tearDown(self):
        fixtures.WorkTests.tearDown(self)

    def test_project_category_persists(self):
        p = self.store.create_project("rad", True, {"title": "Employer project", "goal": "CC goal", "category": "climate_central"})
        self.assertEqual(self.store.snapshot(category="climate_central")["projects"][0]["category"], "climate_central")
        self.assertEqual(fixtures.work.WorkStore(self.path).snapshot(category="climate_central")["projects"][0]["id"], p["id"])

    def test_task_category_inherits_and_override_is_audited(self):
        p = self.store.set_project_category("rad", True, self.project["id"], "personal", 1)
        t = fixtures.WorkTests.task(self)
        self.assertEqual(self.store.snapshot()["tasks"][0]["effective_category"], "personal")
        self.store.set_task_category("rad", True, t["id"], "climate_central", 1)
        board = self.store.snapshot(category="climate_central")
        self.assertEqual(board["tasks"][0]["effective_category"], "climate_central")
        self.assertEqual(board["projects"][0]["id"], p["id"])
        self.assertEqual(board["activity"][0]["kind"], "category_changed")

    def test_category_edit_revision_conflict(self):
        self.store.set_project_category("rad", True, self.project["id"], "personal", 1)
        with self.assertRaises(fixtures.work.WorkError) as raised:
            self.store.set_project_category("rad", True, self.project["id"], "climate_central", 1)
        self.assertEqual(raised.exception.status, 409)

    def test_category_management_requires_human(self):
        with self.assertRaises(fixtures.work.WorkError) as raised:
            self.store.set_project_category("codex", False, self.project["id"], "personal", 1)
        self.assertEqual(raised.exception.status, 403)

    def test_filtered_board_dependency_integrity(self):
        self.store.set_project_category("rad", True, self.project["id"], "personal", 1)
        first = fixtures.WorkTests.task(self)
        second = fixtures.WorkTests.task(self, dependencies=[first["id"]])
        self.store.set_task_category("rad", True, second["id"], "climate_central", 1)
        board = self.store.snapshot(category="climate_central")
        self.assertEqual([t["id"] for t in board["tasks"]], [second["id"]])
        self.assertEqual(board["tasks"][0]["waiting_on"], [first["id"]])
        self.assertEqual(board["tasks"][0]["external_dependencies"][0]["effective_category"], "personal")

    def test_unclassified_project_and_invalid_category(self):
        self.assertEqual(self.store.snapshot(category="personal")["projects"], [])
        self.assertEqual(len(self.store.snapshot(category="unclassified")["projects"]), 1)
        with self.assertRaises((ValueError, fixtures.work.WorkError)):
            self.store.create_project("rad", True, {"title": "bad", "goal": "bad", "category": "employer"})

    def test_category_filter_precedes_activity_limit(self):
        self.store.set_project_category("rad", True, self.project["id"], "personal", 1)
        first = fixtures.WorkTests.task(self)
        second = fixtures.WorkTests.task(self)
        self.store.set_task_category("rad", True, second["id"], "climate_central", 1)
        self.store.comment("codex", second["id"], "Employer note")
        for index in range(205):
            self.store.comment("codex", first["id"], f"Personal note {index}")
        history = self.store.snapshot(category="climate_central")["activity"]
        self.assertTrue(any(e["kind"] == "comment" and e["data"]["body"] == "Employer note" for e in history))
