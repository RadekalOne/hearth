"""Linux anonymous memory files and OpenSSL memory BIOs only."""
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import os
import ssl
import unittest

from cryptography import x509
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from trial_https import HOST, tls_context


class TLS(unittest.TestCase):
    def setUp(self):
        now = datetime.now(timezone.utc)
        key = Ed25519PrivateKey.generate()
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, HOST)])
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                .serial_number(x509.random_serial_number()).public_key(key.public_key())
                .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(minutes=5))
                .add_extension(x509.SubjectAlternativeName([x509.DNSName(HOST)]), False)
                .sign(key, None).public_bytes(ser.Encoding.PEM))
        with ExitStack() as stack:
            def memory_file(data):
                fd = os.memfd_create("fixture")
                stack.callback(os.close, fd)
                os.write(fd, data)
                return f"/proc/self/fd/{fd}"
            self.server = tls_context(memory_file(cert), memory_file(key.private_bytes(
                ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption())))
        self.client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.client.load_verify_locations(cadata=cert.decode())

    def handshake(self, host):
        a, b, c, d = [ssl.MemoryBIO() for _ in range(4)]
        client = self.client.wrap_bio(a, b, server_hostname=host)
        server = self.server.wrap_bio(c, d, server_side=True)
        for _ in range(10):
            for peer, output, target in [(client,b,c),(server,d,a)]:
                try:
                    peer.do_handshake()
                except ssl.SSLWantReadError:
                    pass
                target.write(output.read())
            if client.version() and server.version():
                return client.version()
        self.fail("Handshake incomplete")

    def test_tls(self):
        self.assertIn(self.handshake(HOST), ("TLSv1.2","TLSv1.3"))

    def test_wrong_hostname(self):
        with self.assertRaises(ssl.SSLCertVerificationError):
            self.handshake("other.invalid")
