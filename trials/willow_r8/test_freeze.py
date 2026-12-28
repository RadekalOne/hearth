import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from connector import START_LIMIT, DEADLINE
from freeze import pack, snapshot, verify


class Freeze(unittest.TestCase):
    def test_reproducible_and_detects_changes(self):
        src = snapshot(Path(__file__).parent)
        with TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "a.zip", Path(tmp) / "b.zip"
            pin = pack(a, src)
            self.assertEqual(pin, pack(b, src))
            from zipfile import ZipFile
            with ZipFile(a) as archive:
                self.assertTrue(all(i.create_system == 3 for i in archive.infolist()))
            self.assertEqual(set(verify(a, pin)), set(src))
            with self.assertRaises(FileExistsError):
                pack(a, src)
            for name in src:
                changed = Path(tmp) / (name + ".zip")
                pack(changed, {**src, name: src[name] + b" "})
                with self.assertRaises(ValueError):
                    verify(changed, pin)

    def test_profile(self):
        profile = json.loads(Path(__file__).with_name("trial-profile.json").read_bytes())
        self.assertEqual(profile["assignment"]["first_brief_seconds"], START_LIMIT)
        self.assertEqual(profile["assignment"]["deadline_seconds"], DEADLINE)
        self.assertEqual(profile["live_starts_authorized"], 0)
        self.assertFalse(profile["hosted_target_for_comparison_only"]["enabled"])

        from series import DENIAL_READ_LIMIT, COMPLETION_LIMIT, EXPIRY_RETRY, EXPIRY_LIMIT, CASES, CALL_LIMIT, WATCH_INTERVAL, OBSERVATION_LIMIT
        from connector import TrialServer
        from trial_https import RESOURCE, ISSUER, SCOPE, CLIENT
        from assignment import CALLBACK
        self.assertEqual(profile["assignment"]["watch_interval_seconds"],WATCH_INTERVAL)
        self.assertEqual(profile["assignment"]["observation_limit_seconds"],OBSERVATION_LIMIT)
        self.assertEqual(profile["assignment"]["completion_limit_seconds"],COMPLETION_LIMIT)
        self.assertEqual(profile["assignment"]["denial_read_limit_seconds"],DENIAL_READ_LIMIT)
        self.assertLess(WATCH_INTERVAL,OBSERVATION_LIMIT)
        self.assertEqual(profile["assignment"]["expiry_retry_seconds"],EXPIRY_RETRY)
        self.assertEqual(profile["assignment"]["expiry_recovery_limit_seconds"],EXPIRY_LIMIT)
        self.assertEqual(profile["assignment"]["vendor_callback_wait_seconds"],CALL_LIMIT)
        self.assertEqual(profile["assignment"]["scenarios"], CASES)
        self.assertEqual(profile["assignment"]["delay_release_seconds"], DEADLINE + 5)
        target = profile["hosted_target_for_comparison_only"]
        self.assertEqual(set(target["tools"]), set(TrialServer.fields))
        self.assertIsNone(target["schedule"])
        self.assertEqual(target["individual_paid_limit_usd"], 0)
        self.assertFalse(target["auto_reload"])
        self.assertEqual([profile["edge"][key] for key in
                          ["resource","issuer","scope","client","callback"]],
                         [RESOURCE,ISSUER,SCOPE,CLIENT,CALLBACK])
