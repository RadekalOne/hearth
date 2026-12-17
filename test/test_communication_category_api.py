from unittest.mock import patch
from test import test_category_api as fixtures


class CommunicationCategoryAPITests(fixtures.CategoryAPITests):
    async def test_structured_reply_category(self):
        content = self.memory._thread_reply_content("Approved local fixture reply", "$parent", None, category="personal")
        self.assertEqual(content["org.hearth.category"], "personal")
        self.assertEqual(content["body"], "[Personal] Approved local fixture reply")
        self.assertEqual(content["m.relates_to"]["event_id"], "$parent")

    async def test_annotation_route_roles_origin_and_filter(self):
        events = [{"event_id": "$observed", "room_id": "!shared", "body": "Original body"}]
        async def fetched(force=False):
            return {"rooms": {"!shared": "Shared"}, "events": events, "generated_at": "fixture"}
        headers = {"Authorization": "Bearer admin-test-token"}
        body = {"room_id": "!shared", "event_id": "$observed", "category": "personal", "source": "Rad reviewed this event"}
        path = "/api/work/communication/category"
        with patch.object(self.memory, "_fetch_room_events", fetched):
            self.assertEqual((await self.client.post(path, json=body, headers={"Authorization":"Bearer codex-test-token"})).status_code, 403)
            self.assertEqual((await self.client.post(path, json=body, headers={**headers,"Origin":"https://evil.test"})).status_code, 403)
            response = await self.client.post(path, json=body, headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            selected = await self.client.get("/api/work/communication?category=personal", headers=headers)
            self.assertEqual(selected.json()["events"][0]["body"], "Original body")
            other = await self.client.get("/api/work/communication?category=climate_central", headers=headers)
            self.assertEqual(other.json()["events"], [])
            missing = await self.client.post(path, json={**body, "event_id":"$notobserved"}, headers=headers)
            self.assertEqual(missing.status_code, 404)
