"""Runs only inside the network-none synthetic container."""
import http.client
import os
from pathlib import Path
import socket
import ssl
import subprocess
import threading

from option_a_live_sign_in import UnixSignInPort, login_command, login_status_command
from option_a_sign_in import AUTH_HOST, USERCODE, EXCHANGE

HOME = Path('/tmp/joined')
AUTH = HOME / 'auth.json'
SOCKET = '/run/fixture-login.sock'
WORKSPACE = '00000000-0000-4000-8000-000000000001'
ENV = {'PATH':'/usr/bin:/bin', 'HOME':str(HOME), 'CODEX_HOME':str(HOME), 'TMPDIR':str(HOME)}


def isolated():
    if (not __debug__ or os.getuid() != 1000 or os.getenv('HEARTH_JOINED_MOCK') != '1'
            or [name for _, name in socket.if_nameindex()] != ['lo']
            or socket.gethostbyname(AUTH_HOST) != '127.0.0.1'):
        raise SystemExit('isolated fixture required')


def fingerprint():
    info = AUTH.lstat()
    assert AUTH.is_file() and not AUTH.is_symlink()
    return str((info.st_dev, info.st_ino, HOME.stat().st_ino))


def login():
    from option_a_sign_in import loopback_tls_server
    isolated()
    HOME.mkdir(mode=0o700)
    port = UnixSignInPort(SOCKET)
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain('/fixture/leaf.pem', '/fixture/leaf.key')
    ca = '/fixture/ca.pem'
    client = ssl.create_default_context(cafile=ca)
    with loopback_tls_server(port, server) as listener:
        thread = threading.Thread(target=listener.serve_forever, daemon=True)
        thread.start()
        try:
            for host, path, body, kind in [
                (AUTH_HOST, '/backend-api/codex/responses', b'{}', 'application/json'),
                ('api.openai.com', USERCODE, b'{}', 'application/json'),
                (AUTH_HOST, EXCHANGE, b'grant_type=refresh_token', 'application/x-www-form-urlencoded'),
                (AUTH_HOST, EXCHANGE, b'grant_type=urn:ietf:params:oauth:grant-type:token-exchange&requested_token=openai-api-key',
                 'application/x-www-form-urlencoded'),
            ]:
                assert port.request('POST', host, path, kind, body)[0] == 403
                conn = http.client.HTTPSConnection(AUTH_HOST, context=client, timeout=3)
                try:
                    conn.request('POST', path, body, {'Host':host, 'Content-Type':kind})
                    assert conn.getresponse().status == 403
                finally:
                    conn.close()
            result = subprocess.run(login_command(WORKSPACE), capture_output=True, timeout=20,
                                    env={**ENV, 'CODEX_CA_CERTIFICATE':ca, 'SSL_CERT_FILE':ca})
            assert result.returncode == 0
            (HOME / 'identity').write_text(fingerprint())
        finally:
            listener.shutdown()
            thread.join()


def check_closed():
    isolated()
    assert fingerprint() == (HOME / 'identity').read_text()
    for family, address in [(socket.AF_INET, ('127.0.0.1',443)), (socket.AF_UNIX, SOCKET)]:
        with socket.socket(family) as probe:
            probe.settimeout(1)
            assert probe.connect_ex(address) != 0
    return login_status_command(WORKSPACE)


def cli_status():
    command = check_closed()
    status = subprocess.run(command, env=ENV, capture_output=True, timeout=5)
    assert status.returncode == 0 and b'chatgpt' in (status.stdout + status.stderr).lower()
    assert fingerprint() == (HOME / 'identity').read_text()


def native():
    command = check_closed()
    os.execve('/opt/codex', [*command[:-2], '-c', 'model_provider="openai"',
                             'app-server','--listen','stdio://'], ENV)


if __name__ == '__main__':
    login()
