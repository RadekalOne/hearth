import json
import unittest
from test import test_dashboard_auth as fixtures


class CategoryAPITests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.DashboardAuthTests.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        fixtures.DashboardAuthTests.tearDownClass.__func__(cls)

    async def asyncSetUp(self):
        await fixtures.DashboardAuthTests.asyncSetUp(self)

    async def asyncTearDown(self):
        await fixtures.DashboardAuthTests.asyncTearDown(self)

    async def test_category_export_import_roundtrip(self):
        saved = self.memory.memory_add("category-api", "facts", "Employer procurement evidence", source="Rad's category test instruction", category="climate_central")
        headers = {"Authorization": "Bearer admin-test-token"}
        exported = await self.client.get("/api/export?wing=category-api", headers=headers)
        rows = [json.loads(line) for line in exported.text.splitlines()]
        self.assertEqual(rows[0]["category"], "climate_central")
        self.memory.drawers.delete(ids=[saved["drawer_id"]])
        restored = await self.client.post("/api/import", headers=headers, json={"drawers": rows})
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertEqual(self.memory.memory_get(saved["drawer_id"])["category"], "climate_central")

    async def test_invalid_category_filter_is_400(self):
        headers = {"Authorization": "Bearer codex-test-token"}
        for route in ("/api/recent", "/api/taxonomy", "/api/status"):
            response = await self.client.get(route + "?category=wrong", headers=headers)
            self.assertEqual(response.status_code, 400, response.text)
