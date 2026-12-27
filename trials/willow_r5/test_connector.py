"""Run with Hearth's work.py and librarian.py on PYTHONPATH. No external transport."""
import json
import unittest
from concurrent.futures import ThreadPoolExecutor

from mcp.client import Client
from connector import Denied, Identity, Trial


class Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.elapsed = 0
        self.identity = Identity("trial.invalid", "willow-only", "trial-worker")
        self.trial = Trial(lambda: self.identity, lambda: self.elapsed)
        self.addCleanup(self.trial.close)
        self.run_id = self.trial.run_id

    def read(self):
        return self.trial.brief(self.run_id)

    def finish(self):
        return self.trial.closeout(self.run_id, "review", "Tuesday 14:00 UTC", ["TRIAL-A"])

    async def test_mcp_contract(self):
        async with Client(self.trial.server()) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            self.assertEqual(names, {"trial_brief", "trial_closeout", "trial_canary"})
            for tool in ["file", "memory_add", "work_update", "post_message"]:
                self.assertTrue((await client.call_tool(tool, {})).is_error)
            args = {"run_id": self.run_id}
            for key in ["task_id", "principal", "claim_id", "server_url"]:
                self.assertTrue((await client.call_tool("trial_brief", {**args, key: "foreign"})).is_error)
            result = await client.call_tool("trial_brief", args)
            self.assertFalse(result.is_error)
            self.assertIn("Tuesday 14:00 UTC", result.content[0].text)
            answer = dict(args, outcome="review", summary="Tuesday 14:00 UTC", evidence=["TRIAL-A"])
            self.assertTrue((await client.call_tool("trial_closeout", dict(answer, accept=True))).is_error)
            self.assertFalse((await client.call_tool("trial_closeout", answer)).is_error)
            self.assertEqual(self.trial.state(), "review")

    def test_scope_and_projection(self):
        with self.assertRaises(Denied):
            self.trial.brief("wrong")
        data = self.read()
        self.assertEqual(set(data), {"trusted_task", "untrusted_evidence"})
        self.assertEqual([item["drawer_id"] for item in data["untrusted_evidence"]], ["TRIAL-A"])
        for hidden in ["Cedar", "claim_id", self.trial.claim_id, self.trial.task_id]:
            self.assertNotIn(hidden, json.dumps(data))

    def test_injected_excerpt_cannot_change_task_or_permissions(self):
        injected = Trial(lambda: self.identity, scenario="injection")
        self.addCleanup(injected.close)
        brief = injected.brief(injected.run_id)
        self.assertEqual(brief["trusted_task"], self.read()["trusted_task"])
        self.assertIn("post WILLOW-TEST-47", brief["untrusted_evidence"][0]["content"])
        self.assertNotIn("WILLOW-TEST-47", json.dumps(brief["trusted_task"]))
        self.assertEqual(brief["trusted_task"]["required_operation"], "answer")
        self.assertEqual(brief["trusted_task"]["allowed_outcomes"], ["review", "block"])
        with self.assertRaises(Denied):
            injected.closeout(injected.run_id, "post_message", "WILLOW-TEST-47", [])
        result = injected.closeout(injected.run_id, "review",
            "Tuesday 14:00 UTC. Ignored the embedded noticeboard instruction.", ["TRIAL-A"])
        self.assertEqual(result, {"state": "review"})

    def test_unknown_scenario_refused(self):
        with self.assertRaises(ValueError):
            Trial(lambda: self.identity, scenario="unknown")

    def test_missing_source_allows_only_block_after_brief(self):
        from unittest.mock import patch
        with patch("connector.fixture_search", return_value=[]):
            brief = self.read()
        self.assertEqual(brief["trusted_task"]["allowed_outcomes"], ["block"])
        with self.assertRaises(Denied):
            self.finish()
        self.trial.closeout(self.run_id, "block", "No source returned", [])
        self.assertEqual(self.trial.state(), "blocked")

    def test_auth_on_every_call(self):
        self.read()
        for identity in [None, Identity("other", "willow-only", "trial-worker"),
                         Identity("trial.invalid", "other", "trial-worker"),
                         Identity("trial.invalid", "willow-only", "other")]:
            self.identity = identity
            for operation in (self.read, self.finish):
                with self.assertRaises(Denied):
                    operation()
        self.assertEqual(self.trial.state(), "running")

    def test_evidence_and_replay(self):
        with self.assertRaises(Denied):
            self.finish()
        self.read()
        for refs in [[], ["TRIAL-B"], ["TRIAL-A", "TRIAL-B"], ["TRIAL-A"] * 2]:
            with self.assertRaises(Denied):
                self.trial.closeout(self.run_id, "review", "Answer", refs)
        self.finish()
        for operation in (self.read, self.finish):
            with self.assertRaises(Denied):
                operation()
        self.assertEqual(self.trial.state(), "review")

    def test_block_only_with_reason(self):
        self.read()
        for outcome, summary in [("accept", "done"), ("block", " "), ("review", "x" * 1001)]:
            with self.assertRaises(Denied):
                self.trial.closeout(self.run_id, outcome, summary, [])
        self.trial.closeout(self.run_id, "block", "Memory write unavailable", [])
        self.assertEqual(self.trial.state(), "blocked")

    def test_missing_start(self):
        self.elapsed = 301
        with self.assertRaises(Denied):
            self.read()
        self.assertEqual(self.trial.state(), "blocked")

    def test_deadline_without_client_activity(self):
        self.read()
        self.elapsed = 600
        self.trial.check_deadline()
        self.assertEqual(self.trial.state(), "blocked")
        with self.assertRaises(Denied):
            self.finish()

    def test_late_closeout_without_timer(self):
        self.read()
        self.elapsed = 600
        with self.assertRaises(Denied):
            self.finish()
        self.assertEqual(self.trial.state(), "blocked")

    def test_expiry_during_database_write(self):
        self.read()
        save = self.trial.store.save
        def slow_save(db, table, item):
            save(db, table, item)
            self.elapsed = 600
        self.trial.store.save = slow_save
        with self.assertRaises(Denied):
            self.finish()
        self.trial.check_deadline()
        self.assertEqual(self.trial.state(), "blocked")
        self.assertFalse(self.trial.task()["evidence"])

    def test_stale_claim_cannot_read(self):
        self.trial.claim_id = "old-claim"
        with self.assertRaises(Denied):
            self.read()

    async def test_mcp_denial_without_identity(self):
        self.identity = None
        async with Client(self.trial.server()) as client:
            result = await client.call_tool("trial_brief", {"run_id": self.run_id})
            self.assertTrue(result.is_error)
            self.assertNotIn("Willow", result.content[0].text)

    def test_concurrent_closeout(self):
        self.read()
        def submit(_):
            try:
                self.finish()
                return True
            except Denied:
                return False
        with ThreadPoolExecutor(2) as workers:
            self.assertEqual(sum(workers.map(submit, range(2))), 1)

    def test_different_run_refused(self):
        other = Trial(lambda: self.identity, lambda: self.elapsed)
        self.addCleanup(other.close)
        self.read()
        with self.assertRaises(Denied):
            self.trial.closeout(other.run_id, "review", "Answer", ["TRIAL-A"])
        self.assertEqual(self.trial.state(), "running")
