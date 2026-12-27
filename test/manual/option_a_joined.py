"""Disabled synthetic Option A rehearsal. No live transport or credentials."""
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from option_a_live_sign_in import (CLIENT_ID, IDLE_SECONDS, MAX_POLLS, WINDOW_SECONDS,
                                   SignInReceipt, WorkspaceBinding, private_sign_in_socket)
from option_a_sign_in import USERCODE, POLL, EXCHANGE, SignInRoute
from option_a_setup import (JOINED_LABEL, WATCHDOG_CLEANUP_SECONDS, AccountBinding,
                            DockerEnrollment, SetupRefused, _docker,
                            _registered, account_status, bounded_enrollment, fixture_upstream)
from option_a_sign_in_acceptance import WORKSPACE, _fake_token

EMAIL = 'fixture@example.test'
HERE = Path(__file__).resolve().parent
OPS = HERE.parents[1] / 'ops/hearth2'


def require_fixture(env):
    if (not __debug__ or env.get('HEARTH_JOINED_MOCK') != '1' or os.name != 'posix'
            or os.geteuid() != 0 or os.uname().nodename.split('.')[0] != 'srv2065995'):
        raise SetupRefused('explicit_trial_mock_required')


class FakeProvider:
    """No network client. Accept exactly one ordered sequence from the gate."""
    def __init__(self):
        self.calls = []

    def __call__(self, path, kind, body):
        if self.calls + [path] != [USERCODE, POLL, EXCHANGE][:len(self.calls)+1]:
            raise SetupRefused('unexpected_mock_path')
        self.calls.append(path)
        token = _fake_token()
        result = {
            USERCODE: {'device_auth_id':'fixture-device', 'user_code':'TEST-CODE', 'interval':'1'},
            POLL: {'authorization_code':'fixture-code', 'code_verifier':'fixture-verifier',
                   'code_challenge':'fixture-challenge'},
            EXCHANGE: {'id_token':token, 'access_token':token, 'refresh_token':'fixture-refresh'},
        }
        return 200, json.dumps(result[path]).encode()


def status(port, closed, binding):
    if closed is not True or binding != 'matched':
        raise SetupRefused('sign_in_not_confirmed_closed')
    # All fields here are synthetic. Native status cannot prove the seat tier.
    fixture = AccountBinding(WORKSPACE, EMAIL, 'Business Premium', 'chatgpt', 'openai', port.attempt)
    return account_status(port.read_native_account, 'account/read', {'refreshToken':False},
                          expected=fixture, attested=fixture)


def tls_files(root):
    def openssl(*args):
        subprocess.run(['/usr/bin/openssl', *args], cwd=root, env={'PATH':'/usr/bin:/bin'},
                       check=True, capture_output=True, timeout=10)
    options = ['req','-new','-newkey','rsa:2048','-nodes']
    openssl(*options, '-x509','-days','1','-subj','/CN=Disposable Option A',
            '-keyout','ca.key','-out','ca.pem')
    openssl(*options, '-subj','/CN=auth.openai.com','-keyout','leaf.key','-out','leaf.csr')
    (root / 'extensions').write_text('subjectAltName=DNS:auth.openai.com\nbasicConstraints=CA:FALSE\n')
    openssl('x509','-req','-in','leaf.csr','-CA','ca.pem','-CAkey','ca.key',
            '-set_serial','1','-days','1','-extfile','extensions','-out','leaf.pem')
    (root / 'ca.key').unlink()
    for name in ['ca.pem','leaf.pem','leaf.key']:
        (root / name).chmod(0o444)  # only the mounted inodes, inside root-private staging


class JoinedEnrollment(DockerEnrollment):
    watchdog_seconds = 600
    status_timeout = 50

    def _fixture_args(self):
        require_fixture(os.environ)
        args = ['--add-host=auth.openai.com:127.0.0.1','--env=HEARTH_JOINED_MOCK=1',
                f'--label={JOINED_LABEL}={self.watchdog_seconds}']
        root = self.state_dir
        if not (root / 'sign-in.sock').is_socket():
            raise SetupRefused('sign_in_socket_missing')
        for source, target in [
            (root / 'sign-in.sock','/run/fixture-login.sock'),
            (HERE / 'option_a_joined_client.py','/fixture/client.py'),
            (OPS / 'option_a_sign_in.py','/fixture/option_a_sign_in.py'),
            (OPS / 'option_a_live_sign_in.py','/fixture/option_a_live_sign_in.py'),
            *((root / name,'/fixture/'+name) for name in ['ca.pem','leaf.pem','leaf.key']),
        ]:
            args.extend(['--mount',f'type=bind,src={source},dst={target},readonly'])
        return args

    def _status_entry(self):
        return "import sys;sys.path.insert(0,'/fixture');from client import native;native()"


@contextmanager
def memory():
    from hearth2.broker import Broker
    from hearth2.private_broker import PrivateBrokerChannel
    from option_a_setup_acceptance import STAGED, PrivateBrokerTests
    fixture = PrivateBrokerTests()
    try:
        fixture.setUp()
        broker = Broker(fixture.store, fixture.controller, fixture_upstream(STAGED / 'synthetic-memory.json'))
        with ExitStack() as stack:
            channel = PrivateBrokerChannel(broker, fixture.controller, fixture.claim,
                                           directory=Path(fixture.tmp.name),
                                           wing='entitlement-fixture', room='synthetic')
            stack.callback(channel.close)
            yield channel
    finally:
        fixture.doCleanups()
        fixture.tmp.cleanup()


def probe_memory(cid):
    from option_a_setup_acceptance import WORKER
    for _ in range(15):
        result = _docker('exec',cid,'python','-B','-c',WORKER,'read',check=False)
        if result.returncode == 0:
            return
        if 'Connection refused' not in result.stderr:
            break
        time.sleep(.1)
    raise SetupRefused('memory_probe_failed')


def proof(root, case):
    from option_a_setup_acceptance import BINARY, STAGED
    tls_files(root)
    receipt = SignInReceipt()
    binding = WorkspaceBinding(WORKSPACE, EMAIL, receipt)
    mock = FakeProvider()
    route = SignInRoute(CLIENT_ID, mock, window_seconds=WINDOW_SECONDS, max_polls=MAX_POLLS,
                        idle_seconds=IDLE_SECONDS, accept_tokens=binding.check)
    port = JoinedEnrollment(binary=BINARY, config=STAGED / 'config.toml', state_dir=root,
                            bridge=HERE.parents[1] / 'mcp/memory/hearth2/private_broker_bridge.py')
    if case == 'cutoff':
        port.watchdog_seconds = 6
    with memory() as channel, ExitStack() as stack:
        stack.callback(check_cleanup, port, channel, root)
        with ExitStack() as login:
            exercise(root, case, receipt, mock, route, port, channel, login)


def check_cleanup(port, channel, root):
    if port.cid is None:
        return
    assert not (root / 'sign-in.sock').exists()
    assert not channel.socket_path.exists() and channel.metadata()['closed']
    assert not _registered(port.attempt)
    assert not _docker('ps','-aq','--no-trunc','--filter','id='+port.cid).stdout.strip()
    assert port.watchdog is None or port.watchdog.poll() is not None
    print('cleanup verified: fixture absent, sockets closed, grant revoked', flush=True)


def exercise(root, case, receipt, mock, route, port, channel, auth):
    from option_a_setup_acceptance import WORKER
    path = auth.enter_context(private_sign_in_socket(route, root))
    with bounded_enrollment(port, channel) as cid:
        probe_memory(cid)
        if case == 'cutoff':
            # Remain idle until the independent process removes the live fixture.
            port.watchdog.wait(timeout=port.watchdog_seconds + WATCHDOG_CLEANUP_SECONDS + 5)
            outcome = json.loads(port.receipt.with_suffix('.outcome').read_text())
            assert outcome == {'cid':cid, 'removed':True} and not mock.calls
            assert not _registered(port.attempt)
        else:
            result = _docker('exec',cid,'python','-B','/fixture/client.py',check=False,timeout=32)
            auth.close()
            if result.returncode or mock.calls != [USERCODE, POLL, EXCHANGE]:
                raise SetupRefused('mock_login_failed')
            assert not path.exists()
            print('Synthetic memory and denials passed. Only three fake auth requests.', flush=True)
            if case == 'failure':
                raise SetupRefused('injected_after_login')
            _docker('exec',cid,'python','-B','-c',
                    "import sys;sys.path.insert(0,'/fixture');from client import cli_status;cli_status()")
            print('Both gates closed. Same synthetic home and CLI login status verified.', flush=True)
            channel.close()
            _docker('exec',cid,'python','-B','-c',WORKER,'revoked')
            if case == 'cli-only':
                return
            print('Revoked memory denied. Checking non-refreshing native status.', flush=True)
            verdict = status(port, not path.exists(), receipt.snapshot()['workspace_binding'])
            assert verdict['email_matched'] and verdict['plan'] == 'business'


def check_original():
    from option_a_setup_acceptance import original_status
    assert original_status() == 'created none'
    print('Original enrollment still created and offline.', flush=True)


def main():
    require_fixture(os.environ)
    from option_a_setup_acceptance import TRIAL, original_status
    assert original_status() == 'created none'
    with tempfile.TemporaryDirectory(prefix='join-', dir=TRIAL) as parent, ExitStack() as restore:
        restore.callback(setattr, tempfile, 'tempdir', tempfile.tempdir)
        restore.callback(check_original)
        tempfile.tempdir = parent
        for case in ('cutoff','failure','cli-only','native'):
            with tempfile.TemporaryDirectory(dir=parent) as directory:
                root = Path(directory)
                try:
                    proof(root, case)
                except SetupRefused as exc:
                    if case != 'failure' or str(exc) != 'injected_after_login':
                        raise
                    intent, = root.glob('option-a-*.json')
                    assert not _registered(json.loads(intent.read_text())['staging_label'])
                    assert not (root / 'sign-in.sock').exists()
                else:
                    assert case != 'failure'
                assert original_status() == 'created none'
            print('joined mock:',case,'passed; original stopped',flush=True)


if __name__ == '__main__':
    main()
