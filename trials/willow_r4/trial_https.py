"""Offline OAuth resource server prototype. No listener, issuer or production configuration."""
from contextvars import ContextVar
import ssl
from time import time

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from connector import Trial, EXPECTED, DEADLINE, START_LIMIT

HOST = "willow.invalid"
RESOURCE = "https://" + HOST + "/mcp"
ISSUER = "https://issuer.invalid"
META_PATH = "/.well-known/oauth-protected-resource/mcp"
META = "https://" + HOST + META_PATH
CLIENT = "offline-claude"
SCOPE = "willow.assignment"


def tls_context(chain, key):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.set_alpn_protocols(["http/1.1"])
    context.load_cert_chain(chain, key)
    return context


def bearer_token(headers):
    values = headers.getlist("authorization")
    if len(values) != 1 or len(values[0]) > 4096:
        return None
    scheme, _, token = values[0].partition(" ")
    if scheme.lower() != "bearer" or not token or not token.isascii() or " " in token:
        return None
    return token


class Gateway:
    def __init__(self, public_key, *, scenario="answer", defer=False, store_path=None):
        if not isinstance(public_key, Ed25519PublicKey):
            raise TypeError("Expected a pinned trial public key")
        self.key = public_key
        self.expiry = ContextVar("trial_expiry", default=0)
        self.trial = Trial(lambda: EXPECTED if time() < self.expiry.get() else None,
                           scenario=scenario, defer=defer, store_path=store_path)
        self.mcp = self.trial.server().streamable_http_app(
            stateless_http=True, json_response=True, host=HOST, max_request_body_size=16384)

    def verify(self, headers):
        token = bearer_token(headers)
        if token is None:
            return None
        try:
            decoded = jwt.decode_complete(token, self.key, algorithms=["EdDSA"],
                audience=RESOURCE, issuer=ISSUER, subject=EXPECTED.principal,
                options={"require":["exp","iat","iss","aud","sub","jti","client_id","run_id"],
                         "strict_aud":True})
        except (jwt.InvalidTokenError, ValueError, TypeError, OverflowError):
            return None
        claims = decoded["payload"]
        elapsed = self.trial.clock() - self.trial.start
        if (decoded["header"].get("typ") != "at+jwt"
                or claims["client_id"] != CLIENT or claims["run_id"] != self.trial.run_id
                or type(claims["iat"]) is not int or type(claims["exp"]) is not int
                or not 0 < claims["exp"] - claims["iat"] <= DEADLINE
                or self.trial.finished or not 0 <= elapsed < DEADLINE
                or (not self.trial.brief_delivered and elapsed > START_LIMIT)):
            return None
        return claims

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.mcp(scope, receive, send)
        if scope["type"] != "http":
            return await send({"type":"websocket.close","code":1008})
        headers = Headers(scope=scope)
        path = scope["path"]

        async def respond(status, data=None, challenge=None):
            extra = {"Cache-Control":"no-store"}
            if challenge:
                extra["WWW-Authenticate"] = challenge
            return await JSONResponse(data or {"error":"refused"}, status_code=status,
                                      headers=extra)(scope, receive, send)

        if (scope["scheme"] != "https" or headers.getlist("host") != [HOST]
                or scope["query_string"] or scope.get("raw_path") != path.encode()):
            return await respond(400)
        if "origin" in headers:
            return await respond(403)
        if path == META_PATH and scope["method"] == "GET":
            return await respond(200, {"resource":RESOURCE, "authorization_servers":[ISSUER],
                "scopes_supported":[SCOPE], "bearer_methods_supported":["header"]})
        if path != "/mcp":
            return await respond(404)
        if scope["method"] != "POST":
            return await respond(405)
        claims = self.verify(headers)
        challenge = f'Bearer resource_metadata="{META}", scope="{SCOPE}"'
        if claims is None:
            return await respond(401, challenge=challenge)
        if claims.get("scope") != SCOPE:
            return await respond(403, challenge=challenge + ', error="insufficient_scope"')
        # Remove credentials before passing the request to the tools.
        clean = [(k,v) for k,v in scope["headers"] if k.lower() in
                 (b"host", b"accept", b"content-type", b"content-length", b"mcp-protocol-version",
                  b"mcp-method", b"mcp-name")]
        reset = self.expiry.set(claims["exp"])
        try:
            await self.mcp(dict(scope, headers=clean), receive, send)
        finally:
            self.expiry.reset(reset)
