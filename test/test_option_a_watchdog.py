"""Local staging stand-ins only. Never invoke Docker or a native client."""
import json
from pathlib import Path
import signal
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
        self.now = 0
        clock = self.enterContext(patch.object(setup, 'time'))
        clock.monotonic.side_effect = lambda: self.now
        clock.sleep.side_effect = self.advance
        self.enterContext(patch.object(setup, '_docker', side_effect=self.docker))
        self.marker = ''
        self.owner = CID
        self.present = True
        self.removals = 0
        self.timeouts = 0
        self.proof_unavailable = False
        self.after_timeout = lambda: None

    def advance(self, seconds):
        self.now += seconds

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
            self.advance(kwargs['timeout'])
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
        self.timeouts = 100
        self.assertFalse(self.cutoff())
        self.assertGreater(self.removals, 1)
        self.assertEqual(self.now, 90 + 60)

    def test_slow_lookup_uses_remaining_budget_and_never_removes_after_expiry(self):
        waits = []

        def stalled(*args, timeout, **kwargs):
            self.assertEqual(args[0], 'ps')
            waits.append(timeout)
            self.advance(timeout)
            raise subprocess.TimeoutExpired('ps', timeout)

        with patch.object(setup, '_docker', side_effect=stalled):
            self.assertFalse(setup._remove_owned(CID, ATTEMPT, watchdog=True))
        self.assertEqual(waits[0], 8)
        self.assertLess(waits[-1], 8)
        self.assertEqual(self.now, 60)

    def test_lookup_returning_at_budget_boundary_cannot_trigger_removal(self):
        def late_lookup(*args, timeout, **kwargs):
            self.assertEqual(args[0], 'ps')
            self.advance(timeout)
            if self.now < 60:
                raise subprocess.TimeoutExpired('ps', timeout)
            return Mock(stdout=CID)

        with patch.object(setup, '_docker', side_effect=late_lookup):
            self.assertFalse(setup._remove_owned(CID, ATTEMPT, watchdog=True))
        self.assertEqual(self.now, 60)

    def test_instant_errors_are_paced_until_budget_expires(self):
        with patch.object(setup, '_docker', side_effect=OSError) as docker:
            self.assertFalse(setup._remove_owned(CID, ATTEMPT, watchdog=True))
        self.assertEqual(self.now, 60)
        self.assertLessEqual(docker.call_count, 60)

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
        for confirmed, resistant in [(False, True), (True, False), (True, True)]:
            with self.subTest(confirmed=confirmed, resistant=resistant):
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
                program = ('import time, signal; '
                           + ('signal.signal(signal.SIGTERM, signal.SIG_IGN); ' if resistant else '')
                           + 'print("ready", flush=True); time.sleep(30)')
                with subprocess.Popen([sys.executable, '-I', '-c', program],
                                      stdout=subprocess.PIPE) as child:
                    try:
                        self.assertEqual(child.stdout.readline(), b'ready\n')
                        with patch.object(subprocess, 'Popen', return_value=child), \
                                patch.object(setup, 'time') as clock:
                            clock.monotonic.side_effect = [0, 4]
                            reason = 'watchdog_not_armed' if confirmed else 'cleanup_unconfirmed'
                            with self.assertRaisesRegex(setup.SetupRefused, reason):
                                with setup.bounded_enrollment(port, channel):
                                    self.fail('unarmed')
                        port.start.assert_not_called()
                        self.assertEqual(child.returncode is not None, confirmed)
                        if confirmed and resistant:
                            self.assertEqual(child.returncode, -signal.SIGKILL)
                    finally:
                        if child.poll() is None:
                            child.kill()


class SlowDaemonTests(unittest.TestCase):
    """Real process delays and CLI timeouts, with only a temporary Python script."""
    def check_recovery(self, scenario):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        script = root / 'standin.py'
        script.write_text("""
from pathlib import Path
import sys
import time

root = Path(__file__).parent
scenario, cid, command, *args = sys.argv[1:]
started = root / 'started'
removed = root / 'removed'
if not started.exists():
    started.write_text(str(time.monotonic()))
if scenario == 'startup':
    time.sleep(max(0, 4 - (time.monotonic() - float(started.read_text()))))
if scenario == 'restart' and time.monotonic() - float(started.read_text()) < 1:
    sys.exit(1)
if command == 'ps':
    if scenario == 'slow':
        time.sleep(1.5)
    if not removed.exists():
        print(cid)
elif command == 'rm' and args == ['-f', cid]:
    removed.touch(exist_ok=False)
else:
    sys.exit(2)
""", encoding='utf-8')
        with patch.object(setup, 'DOCKER', (sys.executable, '-I', str(script), scenario, CID)):
            self.assertTrue(setup._remove_owned(CID, ATTEMPT, watchdog=True))
        self.assertTrue((root / 'removed').exists())

    def test_lookups_take_one_and_a_half_seconds(self):
        self.check_recovery('slow')

    def test_daemon_needs_four_seconds_to_answer(self):
        self.check_recovery('startup')

    def test_daemon_errors_immediately_for_one_second(self):
        self.check_recovery('restart')
