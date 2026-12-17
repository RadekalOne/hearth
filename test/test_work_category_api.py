import unittest
from test import test_category_api as fixtures


class WorkCategoryAPITests(fixtures.CategoryAPITests):
    async def test_category_management_routes_and_revision(self):
        headers = {"Authorization": "Bearer admin-test-token"}
        p = (await self.client.post("/api/work/projects", headers=headers,
             json={"title": "Personal team", "goal": "Hobby work", "category": "personal"})).json()
        path = f'/api/work/projects/{p["id"]}/category'
        body = {"category": "climate_central", "expected_revision": p["revision"]}
        denied = await self.client.post(path, headers={"Authorization": "Bearer codex-test-token"}, json=body)
        self.assertEqual(denied.status_code, 403)
        evil = await self.client.post(path, headers={**headers, "Origin": "https://evil.test"}, json=body)
        self.assertEqual(evil.status_code, 403)
        saved = await self.client.post(path, headers=headers, json=body)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual((await self.client.post(path, headers=headers, json=body)).status_code, 409)
        board = await self.client.get("/api/work?category=personal", headers=headers)
        self.assertEqual(board.json()["projects"], [])

    async def test_context_and_capture_use_effective_category(self):
        headers = {"Authorization": "Bearer admin-test-token"}
        p = (await self.client.post("/api/work/projects", headers=headers,
             json={"title": "Category team", "goal": "Review work", "category": "climate_central", "memory_wing": "api-context"})).json()
        m = self.memory
        personal = m.memory_add("api-context", "facts", "Personal research", source="Rad's context fixture", category="personal")
        cc = m.memory_add("api-context", "facts", "Employer research", source="Rad's context fixture", category="climate_central")
        task = (await self.client.post(f'/api/work/projects/{p["id"]}/tasks', headers=headers,
                json={"title": "Research", "acceptance": "Employer research", "assignee": "codex",
                      "memory_ids": [personal["drawer_id"], cc["drawer_id"]]})).json()
        context = (await self.client.get(f'/api/work/tasks/{task["id"]}/context', headers=headers)).json()
        self.assertNotIn(personal["drawer_id"], [r["drawer_id"] for r in context["memory"]])
        self.assertIn(personal["drawer_id"], [r.get("drawer_id") for r in context["excluded_memory"]])
        m.work_store.action("rad", True, task["id"], {"action": "ready"})
        claim = m.work_store.action("codex", False, task["id"], {"action": "claim"})
        m.work_store.action("codex", False, task["id"], {"action": "review", "claim_id": claim["claim_id"], "summary": "Done", "evidence": ["Verified fixture result"]})
        m.work_store.action("rad", True, task["id"], {"action": "accept"})
        response = await self.client.post(f'/api/work/tasks/{task["id"]}/remember', headers=headers,
                                          json={"content": "Employer task was reviewed with evidence"})
        self.assertEqual(response.status_code, 200, response.text)
        saved = response.json()
        self.assertEqual(m.memory_get(saved["drawer_id"])["category"], "climate_central")
