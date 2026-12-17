"""Category boundaries across real Chroma writes, retrieval and retries."""
import unittest
from test import test_memory_service as base_tests


class MemoryCategoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base_tests.MemoryServiceTests.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        base_tests.MemoryServiceTests.tearDownClass.__func__(cls)

    def setUp(self):
        self.memory.drawers.delete(where={"wing": "category-test"})
        self.memory._invalidate_metadata_cache()

    def add(self, content="Climate Central staff laptop standards", **extra):
        return self.memory.memory_add("category-test", "facts", content,
                                      source="Rad instructed this in a category test", **extra)

    def test_category_validation(self):
        self.assertIn("category", self.memory.memory_add.__annotations__)
        for value in ("wrong", "Personal", None):
            with self.assertRaises(ValueError):
                self.add(category=value)

    def test_filtered_search_before_limit(self):
        personal = self.add(category="personal")
        cc = self.add("Climate Central staff laptop standards updated", category="climate_central")
        unknown = self.add("Climate Central staff laptop standards legacy")
        found = self.memory.memory_search("Climate Central staff laptop standards", wing="category-test", limit=1,
                                          category="climate_central", max_distance=0)
        self.assertEqual([r["drawer_id"] for r in found["results"]], [cc["drawer_id"]])
        for identifier in (personal["drawer_id"], unknown["drawer_id"]):
            exact = self.memory.memory_search(identifier, wing="category-test", category="climate_central")
            self.assertNotIn(identifier, [r["drawer_id"] for r in exact["results"]])

    def test_unclassified_and_mixed_excluded(self):
        legacy = self.add("Personal hobbies and Climate Central devices in a mixed profile")
        for cat in ("personal", "climate_central"):
            self.assertEqual(self.memory.memory_search(legacy["drawer_id"], wing="category-test", category=cat)["results"], [])
        self.assertEqual(self.memory.memory_search(legacy["drawer_id"], wing="category-test", category="unclassified")["results"][0]["drawer_id"], legacy["drawer_id"])

    def test_legacy_retry_survives_category_upgrade(self):
        saved = self.add(idempotency_key="categories-legacy")
        # Legacy fingerprint is retained even if the drawer is classified later.
        got = self.memory.drawers.get(ids=[saved["drawer_id"]], include=["metadatas"])
        self.memory.drawers.update(ids=got["ids"], metadatas=[{**got["metadatas"][0], "category": "personal"}])
        retry = self.add(idempotency_key="categories-legacy")
        self.assertTrue(retry["replayed"])
        self.assertEqual(retry["drawer_id"], saved["drawer_id"])

    def test_explicit_category_changes_retry_payload(self):
        saved = self.add(category="personal", idempotency_key="categories-explicit")
        self.assertEqual(self.add(category="personal", idempotency_key="categories-explicit")["drawer_id"], saved["drawer_id"])
        with self.assertRaisesRegex(ValueError, "different payload"):
            self.add(category="climate_central", idempotency_key="categories-explicit")

    def test_supersession_preserves_category_context(self):
        old = self.add(category="personal")
        with self.assertRaisesRegex(ValueError, "category"):
            self.add("Corrected laptop standards", supersedes=old["drawer_id"], category="climate_central")
        corrected = self.add("Corrected laptop standards", supersedes=old["drawer_id"])
        self.assertEqual(self.memory.memory_get(corrected["drawer_id"])["category"], "personal")

    def test_taxonomy_and_recent_filter_before_limit(self):
        self.add(category="personal")
        self.add(category="climate_central")
        self.add("Legacy mixed reference")
        self.assertEqual(self.memory.api_recent(wing="category-test", category="personal", limit=1)["entries"][0]["category"], "personal")
        wings = self.memory.taxonomy(category="personal")["wings"]
        self.assertEqual(next(w for w in wings if w["wing"] == "category-test")["total"], 1)
        self.assertIn("unclassified", self.memory.status()["categories"])

    def test_diary_category_is_explicit(self):
        saved = self.memory.diary_write("anonymous", "Personal category diary", category="personal")
        self.assertEqual(self.memory.memory_get(saved["drawer_id"])["category"], "personal")
