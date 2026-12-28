"""Offline only. Every send uses an injected fake connection and a temporary directory."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase
from unittest.mock import Mock
import io
import json

from dispatch_once import fire


SID = "session_SyntheticFixtureOnly0001"
URL = "https://claude.ai/code/" + SID
OPAQUE = "test_" + "A1b-" * 5 + "XYZ"  # Synthetic 28-character ID
OPAQUE_URL = "https://claude.ai/code/" + OPAQUE
ID_KEY = "claude_code_session_id"
URL_KEY = "claude_code_session_url"
TOKEN = "sk-ant-" + "x" * 24


class DispatchTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.connect = Mock()
        self.conn = self.connect.return_value
        self.reply({"type": "routine_fire", ID_KEY: SID, URL_KEY: URL})

    def reply(self, body, status=200):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.conn.getresponse.return_value = Mock(status=status, read=io.BytesIO(raw).read)

    def send(self, directory=None):
        return fire("a"*32, "trig_test", TOKEN, directory or self.root, connect=self.connect)

    def receipt(self, directory):
        data = (directory/"dispatch-receipt.json").read_text()
        self.assertNotIn(TOKEN, data)
        return json.loads(data)

    def blocked(self, directory):
        before = self.connect.call_count
        with self.assertRaises(FileExistsError):
            self.send(directory)
        self.assertEqual(self.connect.call_count, before)

    def test_documented_response_and_restart(self):
        self.assertTrue(self.send())
        self.assertEqual(self.receipt(self.root)["session_id"], SID)
        self.blocked(self.root)
        self.conn.request.assert_called_once()

    def test_canonical_url_recovers_unusable_id_once(self):
        for i, (value, kind) in enumerate([
            (None, "null"), (123, "number"), (False, "boolean"),
            ({"value": TOKEN}, "object"), ([TOKEN], "array"),
            ("", "string"),
        ]):
            with self.subTest(kind=kind, i=i):
                folder = self.root/str(i)
                folder.mkdir()
                self.reply({ID_KEY: value, URL_KEY: URL, "extra": TOKEN})
                self.assertTrue(self.send(folder))
                row = self.receipt(folder)
                self.assertEqual((row["session_id"], row["reason"]), (SID, "url_fallback"))
                self.assertEqual(row["diagnostics"]["id"]["type"], kind)
                self.assertFalse(row["diagnostics"]["id"]["valid"])
                self.assertTrue(row["diagnostics"]["url"]["valid"])
                self.blocked(folder)
        self.assertEqual(self.conn.request.call_count, 6)

    def test_bad_id_without_url_has_safe_shape(self):
        value = "private-prefix/" + TOKEN
        self.reply({ID_KEY: value})
        self.assertFalse(self.send())
        row = self.receipt(self.root)
        self.assertEqual(row["reason"], "invalid_id")
        diag = row["diagnostics"]
        self.assertEqual(diag["id"]["length"], len(value))
        self.assertEqual(diag["id"]["shape"], "other")
        self.assertEqual(diag["url"]["type"], "missing")
        self.assertNotIn("private-prefix", json.dumps(row))

    def test_distinguishes_opaque_id_and_url_parameters_without_storing_them(self):
        value = "private_012345"
        self.reply({ID_KEY: value, URL_KEY: URL+"?key="+TOKEN+"#private"})
        self.assertFalse(self.send())
        row = self.receipt(self.root)
        self.assertEqual(row["reason"], "invalid_url")
        self.assertNotIn(value, json.dumps(row))
        diag = row["diagnostics"]
        self.assertEqual(diag["id"]["shape"], "opaque")
        self.assertEqual(diag["url"]["shape"], "session_url")
        self.assertTrue(diag["url"]["has_query"])
        self.assertTrue(diag["url"]["has_fragment"])
        self.assertFalse(diag["url"]["valid"])
        self.blocked(self.root)

    def test_matching_opaque_pair_and_restart(self):
        self.reply({"type": "routine_fire", ID_KEY: OPAQUE, URL_KEY: OPAQUE_URL})
        self.assertTrue(self.send())
        row = self.receipt(self.root)
        self.assertEqual(row["session_id"], OPAQUE)
        self.assertEqual(row["reason"], "opaque_matched")
        self.assertTrue(row["diagnostics"]["exact_match"])
        self.assertNotIn(OPAQUE_URL, json.dumps(row))
        self.blocked(self.root)
        self.conn.request.assert_called_once()

    def test_opaque_requires_both_fields_and_exact_safe_match(self):
        cases = [
            {ID_KEY: OPAQUE}, {URL_KEY: OPAQUE_URL},
            {ID_KEY: None, URL_KEY: OPAQUE_URL},
            {ID_KEY: OPAQUE.swapcase(), URL_KEY: OPAQUE_URL},
            {ID_KEY: OPAQUE, URL_KEY: URL}, {ID_KEY: SID, URL_KEY: OPAQUE_URL},
            {ID_KEY: SID.removeprefix("session_"), URL_KEY: URL},
            {ID_KEY: OPAQUE, URL_KEY: OPAQUE_URL+"?query"},
            {ID_KEY: OPAQUE, URL_KEY: OPAQUE_URL.replace("claude.ai", "claude.ai.example")},
        ]
        for bad in [TOKEN, "session_", "abc/123", "abc%20", " abc", "a"*129, "Ã¼123", "a#b"]:
            cases.append({ID_KEY: bad, URL_KEY: "https://claude.ai/code/"+bad})
        for i, body in enumerate(cases):
            with self.subTest(i=i):
                folder = self.root/str(i)
                folder.mkdir()
                self.reply(body)
                self.assertFalse(self.send(folder))
                row = self.receipt(folder)
                self.assertIsNone(row["session_id"])
                self.assertNotIn(OPAQUE, json.dumps(row))
                self.blocked(folder)
        self.assertEqual(self.conn.request.call_count, len(cases))

    def test_reject_untrusted_urls_and_ambiguous_ids(self):
        for i, (value, link) in enumerate([
            (None, URL.replace("https:", "http:")),
            (None, URL.replace("claude.ai", "claude.ai@evil.example")),
            (TOKEN, URL+"?token="+TOKEN), (SID, URL+"#fragment"),
            (None, URL+"/other"), (None, URL.replace("session_", "%73ession_")),
            (None, {"url": URL}), ("session_other", URL),
            (" session_other ", URL), ("session_"+TOKEN, None),
            (None, "https://claude.ai/code/session_"+TOKEN),
        ]):
            with self.subTest(i=i):
                folder = self.root/str(i)
                folder.mkdir()
                body = {ID_KEY: value}
                if link is not None:
                    body[URL_KEY] = link
                self.reply(body)
                output = io.StringIO()
                with redirect_stdout(output):
                    accepted = self.send(folder)
                self.assertFalse(accepted)
                self.assertNotIn(TOKEN, output.getvalue())
                row = self.receipt(folder)
                self.assertIsNone(row["session_id"])
                if isinstance(link, str):
                    self.assertNotIn(link, json.dumps(row))
                self.blocked(folder)

    def test_response_variants(self):
        for i, (body, expected) in enumerate([
            ({URL_KEY: URL}, SID),
            ({ID_KEY: SID}, SID),
            ({ID_KEY: "session_ab-12_34"}, "session_ab-12_34"),
            ({ID_KEY: SID, URL_KEY: URL+"2"}, None),
            ({URL_KEY: URL.replace("claude.ai", "claude.ai.example")}, None),
            ({ID_KEY: SID, "type": "error"}, None),
            ({ID_KEY: 1}, None), ({ID_KEY: "session_/bad"}, None),
            ({"unexpected": TOKEN}, None), ([], None), (b"{", None),
            ({ID_KEY: float("nan"), URL_KEY: URL}, None),
            (b'{"claude_code_session_id":"session_a","claude_code_session_id":"session_b"}', None),
            (json.dumps({ID_KEY: SID}).encode().ljust(16385), None),
        ]):
            with self.subTest(i=i):
                folder = self.root/str(i)
                folder.mkdir()
                self.reply(body)
                self.assertIs(self.send(folder), expected is not None)
                row = self.receipt(folder)
                self.assertEqual(row["session_id"], expected)
                if not expected:
                    self.assertTrue(row["reason"])
                self.blocked(folder)

    def test_http_error(self):
        self.reply({ID_KEY: SID}, 500)
        self.assertFalse(self.send())
        self.blocked(self.root)
        self.conn.request.assert_called_once()

    def test_timeout_after_send(self):
        self.conn.getresponse.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            self.send()
        self.assertEqual(self.receipt(self.root)["reason"], "transport_error")
        self.blocked(self.root)
        self.conn.request.assert_called_once()

    def test_incomplete_prior_marker(self):
        (self.root/"dispatch-attempt.json").touch()
        self.blocked(self.root)
        self.connect.assert_not_called()

    def test_receipt_alone_blocks_restart_before_connect(self):
        (self.root/"dispatch-receipt.json").write_text("{}")
        self.blocked(self.root)
        self.connect.assert_not_called()

    def test_receipt_write_failure_preserves_attempt(self):
        def respond():
            (self.root/"dispatch-receipt.json").touch()
            return self.conn.getresponse.return_value
        self.conn.getresponse.side_effect = respond
        with self.assertRaises(FileExistsError):
            self.send()
        self.assertTrue((self.root/"dispatch-attempt.json").exists())
        self.blocked(self.root)
        self.conn.request.assert_called_once()

    def test_concurrent_submit(self):
        self.reply({ID_KEY: OPAQUE, URL_KEY: OPAQUE_URL})
        start = Barrier(2)
        def submit():
            start.wait(timeout=5)
            try:
                return self.send()
            except FileExistsError:
                return False
        with ThreadPoolExecutor(2) as pool:
            attempts = [pool.submit(submit) for _ in range(2)]
            self.assertCountEqual([a.result() for a in attempts], [True, False])
        self.conn.request.assert_called_once()
