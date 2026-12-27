"""The joined path exists only as a synthetic trial proof."""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / name) for name in ('ops/hearth2', 'test/manual', 'mcp/memory')]
import option_a_joined as joined
from option_a_setup import SetupRefused, DockerEnrollment


class JoinedTests(unittest.TestCase):
    def test_no_default_run(self):
        with self.assertRaises(SetupRefused):
            joined.require_fixture({})

    def test_outside_deadline_covers_login_and_status_only_for_joined(self):
        self.assertEqual(DockerEnrollment.watchdog_seconds, 90)
        self.assertGreaterEqual(joined.JoinedEnrollment.watchdog_seconds, 30 + 480 + 60)
        self.assertLessEqual(joined.JoinedEnrollment.watchdog_seconds, 600)

    def test_both_listeners_must_be_gone_and_binding_must_match(self):
        for closed, binding in [(False, 'matched'), (True, 'mismatch'), (True, 'not_checked')]:
            port = Mock()
            with self.assertRaises(SetupRefused):
                joined.status(port, closed, binding)
            port.read_native_account.assert_not_called()

    def test_only_nonrefreshing_native_status_and_synthetic_identity(self):
        port = Mock(attempt='test')
        port.read_native_account.return_value = {
            'account': {'type':'chatgpt','email':'fixture@example.test','planType':'business'},
            'requiresOpenaiAuth':True}
        result = joined.status(port, True, 'matched')
        port.read_native_account.assert_called_once_with('account/read', {'refreshToken':False})
        self.assertEqual(result['workspace_binding'], 'controller_attested')
        self.assertNotIn('@', str(result))
        port.read_native_account.return_value['account']['email'] = 'other@example.test'
        with self.assertRaises(SetupRefused):
            joined.status(port, True, 'matched')

    def test_fake_provider_has_no_other_destinations_or_fallback(self):
        provider = joined.FakeProvider()
        for path in ['/v1/responses','/backend-api/codex/responses','https://api.openai.com/']:
            with self.assertRaises(SetupRefused):
                provider(path, 'application/json', b'{}')
        self.assertEqual(provider.calls, [])

    def test_signed_in_handshake_has_time_but_the_old_probe_stays_short(self):
        self.assertEqual(DockerEnrollment.status_timeout, 6)
        self.assertEqual(joined.JoinedEnrollment.status_timeout, 50)
        self.assertGreaterEqual(joined.JoinedEnrollment.watchdog_seconds, 30+480+60+30)

    def test_native_refusal_never_promotes_cli_status(self):
        port = Mock(attempt='test')
        port.read_native_account.side_effect = RuntimeError('private diagnostic')
        with self.assertRaisesRegex(SetupRefused, '^account_status_unavailable$'):
            joined.status(port, True, 'matched')

    def test_only_exact_trial_root_and_debug_mode_can_opt_in(self):
        from unittest.mock import patch
        with patch.object(joined.os, 'geteuid', return_value=0), patch.object(joined.os, 'uname') as host:
            host.return_value.nodename = 'other'
            with self.assertRaises(SetupRefused):
                joined.require_fixture({'HEARTH_JOINED_MOCK':'1'})
