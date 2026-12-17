import copy
import unittest
from test import test_work as fixtures


class CommunicationCategoryTests(unittest.TestCase):
    def setUp(self):
        fixtures.WorkTests.setUp(self)

    def tearDown(self):
        fixtures.WorkTests.tearDown(self)

    def event(self, identifier="$event", **extra):
        return {"event_id": identifier, "room_id": "!shared", "body": "Original historical body", **extra}

    def linked_task(self, category, root="$root"):
        p = self.store.create_project("rad", True, {"title": "Linked", "goal": "Known purpose", "category": category})
        return self.store.create_task("codex", p["id"], {"title": "Link", "acceptance": "Source",
            "room_id": "!shared", "thread_root": root}, {"codex"})

    def test_annotations_preserve_matrix_body(self):
        events = [self.event()]
        original = copy.deepcopy(events)
        self.store.set_event_category("rad", True, "!shared", "$event", "personal", "Rad reviewed this message")
        enriched = self.store.categorize_events(events)
        self.assertEqual(events, original)
        self.assertEqual(enriched[0]["category"], "personal")
        self.assertEqual(enriched[0]["body"], "Original historical body")
        self.assertEqual(fixtures.work.WorkStore(self.path).categorize_events(events)[0]["category"], "personal")

    def test_conflicting_thread_categories_need_review(self):
        self.linked_task("personal")
        self.linked_task("climate_central")
        event = self.store.categorize_events([self.event("$reply", thread_root="$root")])[0]
        self.assertEqual(event["category"], "")
        self.assertEqual(event["category_source"], "conflicting project associations")

    def test_reply_inherits_unambiguous_thread_category(self):
        self.linked_task("climate_central")
        events = [self.event("$root"), self.event("$reply", thread_root="$root")]
        self.assertEqual([e["category"] for e in self.store.categorize_events(events)], ["climate_central", "climate_central"])
        self.store.set_event_category("rad", True, "!shared", "$root", "personal", "Reviewed root")
        self.assertEqual(self.store.categorize_events(events)[1]["category"], "personal")

    def test_unknown_association_is_not_erased_by_known_association(self):
        self.linked_task("climate_central")
        self.linked_task("")
        self.assertEqual(self.store.categorize_events([self.event("$root")])[0]["category"], "")

    def test_human_only_annotations(self):
        with self.assertRaises(fixtures.work.WorkError) as raised:
            self.store.set_event_category("codex", False, "!shared", "$event", "personal", "Agent guess")
        self.assertEqual(raised.exception.status, 403)
        with self.assertRaises((ValueError, fixtures.work.WorkError)):
            self.store.set_event_category("rad", True, "!shared", "$event", "personal", "")

    def test_filter_precedes_communication_limit(self):
        self.store.set_event_category("rad", True, "!shared", "$old", "climate_central", "Employer record")
        events = [self.event("$old")] + [self.event(f"$new{i}") for i in range(200)]
        self.assertEqual([e["event_id"] for e in self.store.categorize_events(events, "climate_central", 150)], ["$old"])

    def test_malformed_declared_category_remains_unclassified(self):
        self.assertEqual(self.store.categorize_events([self.event(declared_category=["personal"])])[0]["category"], "")
