"""Local staging stand-ins only. Never invoke Docker or a native client."""
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / name) for name in ('ops/hearth2', 'test/manual', 'mcp/memory')]
import option_a_setup as setup
import option_a_joined as joined

CID = 'a' * 64
ATTEMPT = 'hearth.entitlement.proof=option-a-' + 'b' * 32


class WatchdogTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / 'memory.sock'
        self.enterContext(socket.socket(socket.AF_UNIX)).bind(str(self.path))
        self.enterContext(patch.object(setup.os, 'geteuid', return_value=0))
        self.enterContext(patch.object(setup.os, 'uname', return_value=Mock(nodename='srv2065995')))
        self.enterContext(patch.object(setup.time, 'sleep'))
        self.enterContext(patch.object(setup, '_docker', side_effect=self.docker))
        self.marker = ''
        self.owner = CID
        self.present = True
        self.removals = 0
        self.timeouts = 0
        self.proof_unavailable = False
        self.after_timeout = lambda: None

    def docker(self, *args, **kwargs):
        if args[0] == 'inspect':
            self.assertEqual(args[-1], CID)
            self.assertIn('HEARTH_JOINED_MOCK=1', args[2])
            self.assertIn('hearth.option-a.joined-seconds', args[2])
            return Mock(stdout=self.marker + '\n')
        if args[0] == 'ps':
            if args[-1] == 'label=' + ATTEMPT:
                return Mock(stdout=self.owner if self.present else '')
            self.assertEqual(args[-1], 'id=' + CID)
            if self.proof_unavailable:
                raise subprocess.TimeoutExpired('ps', 1)
            return Mock(stdout=CID if self.present else '')
        self.assertEqual(args, ('rm', '-f', CID))
        self.removals += 1
        if self.removals <= self.timeouts:
            self.after_timeout()
            raise subprocess.TimeoutExpired('rm', 5)
        self.present = False

    def cutoff(self, seconds='90'):
        info = self.path.lstat()
        outcome = self.root / 'outcome'
        setup._watchdog(CID, ATTEMPT, self.path, info.st_dev, info.st_ino,
                        self.root / 'ready', outcome, seconds)
        receipt = json.loads(outcome.read_text())
        self.assertEqual(receipt['cid'], CID)
        self.assertEqual(self.path.exists(), not receipt['removed'])
        return receipt['removed']

    def test_alternate_deadlines_need_both_markers_and_exact_seconds(self):
        for seconds, other in [('6', '600'), ('600', '6')]:
            for marker in ['', seconds, 'joined:', 'joined:' + other]:
                with patch.object(setup, '_remove_owned', return_value=False) as remove:
                    self.marker = marker
                    with self.assertRaises(setup.SetupRefused):
                        self.cutoff(seconds)
                    self.assertFalse((self.root / 'ready').exists())
                    remove.assert_not_called()

    def test_joined_create_marks_each_deadline(self):
        self.enterContext(patch.dict('os.environ', HEARTH_JOINED_MOCK='1'))
        self.enterContext(socket.socket(socket.AF_UNIX)).bind(str(self.root / 'sign-in.sock'))
        port = object.__new__(joined.JoinedEnrollment)
        port.state_dir = self.root
        for seconds in (6, 600):
            port.watchdog_seconds = seconds
            args = port._fixture_args()
            self.assertIn('--env=HEARTH_JOINED_MOCK=1', args)
            self.assertIn('--label=hearth.option-a.joined-seconds=' + str(seconds), args)

    def test_short_joined(self):
        self.marker = 'joined:6'
        self.assertTrue(self.cutoff('6'))

    def test_long_joined(self):
        self.marker = 'joined:600'
        self.assertTrue(self.cutoff('600'))

    def test_ordinary_deadline_recovers_transient_timeout(self):
        self.timeouts = 1
        self.assertTrue(self.cutoff())
        self.assertEqual(self.removals, 2)

    def test_persistent_timeout_preserves_socket(self):
        self.timeouts = 10
        self.assertFalse(self.cutoff())
        self.assertEqual(self.removals, 3)

    def test_lost_reply_confirmed_absent(self):
        self.timeouts = 1
        self.after_timeout = lambda: setattr(self, 'present', False)
        self.assertTrue(self.cutoff())
        self.assertEqual(self.removals, 1)

    def test_failed_absence_checks_never_claim_cleanup(self):
        self.proof_unavailable = True
        self.assertFalse(self.cutoff())
        self.assertEqual(self.removals, 1)

    def test_changed_owner_stops_retries(self):
        self.timeouts = 1
        self.after_timeout = lambda: setattr(self, 'owner', 'c' * 64)
        self.assertFalse(self.cutoff())
        self.assertEqual(self.removals, 1)

    def test_failed_arm_reaps_child_only_after_confirmed_absence(self):
        for confirmed in (False, True):
            with self.subTest(confirmed=confirmed):
                channel = Mock(socket_path=self.path)
                port = object.__new__(setup.DockerEnrollment)
                port.socket, port.cid, port.attempt = self.path, CID, ATTEMPT
                port.watchdog = None
                port.receipt = self.root / 'proof.json'
                port.create = Mock(return_value=CID)
                port.start = Mock()

                def remove(cid):
                    channel.close.assert_called_once()
                    self.assertIsNone(child.poll())
                    return confirmed

                port.remove = remove
                with subprocess.Popen([sys.executable, '-I', '-c', 'import time; time.sleep(30)']) as child:
                    try:
                        with patch.object(subprocess, 'Popen', return_value=child), \
                                patch.object(setup, 'time') as clock:
                            clock.monotonic.side_effect = [0, 4]
                            reason = 'watchdog_not_armed' if confirmed else 'cleanup_unconfirmed'
                            with self.assertRaisesRegex(setup.SetupRefused, reason):
                                with setup.bounded_enrollment(port, channel):
                                    self.fail('unarmed')
                        port.start.assert_not_called()
                        self.assertEqual(child.returncode is not None, confirmed)
                    finally:
                        if child.poll() is None:
                            child.kill()
