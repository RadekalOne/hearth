"""Offline, single-assignment OAuth rehearsal. No public listener or real account."""
import re
import secrets
from time import time, monotonic
from urllib.parse import parse_qs

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from mcp.server.auth.provider import (AuthorizationCode, OAuthClientInformationFull,
    OAuthToken, TokenError, AuthorizeError, construct_redirect_uri)
from mcp.server.auth.routes import create_auth_routes
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, HTMLResponse

from connector import EXPECTED, DEADLINE, START_LIMIT
from trial_https import Gateway, RESOURCE, ISSUER, CLIENT, SCOPE

CALLBACK = "https://claude.ai/api/mcp/auth_callback"
HEADERS = {"Cache-Control":"no-store", "Referrer-Policy":"same-origin",
           "Content-Security-Policy":"default-src 'none'; frame-ancestors 'none'; form-action 'self' "+CALLBACK}


class AssignmentGateway(Gateway):
    """An issuer signature alone is insufficient once the operator closes access."""
    def __init__(self, key, *, scenario="answer", defer=False, store_path=None):
        super().__init__(key, scenario=scenario, defer=defer, store_path=store_path)
        self.active = None
        self.revoked = False
        identity = self.trial.identity
        self.trial.identity = lambda: identity() if self.active and not self.revoked else None

    def verify(self, headers):
        claims = super().verify(headers)
        if claims and not self.revoked and self.active and claims["jti"] == self.active:
            return claims
        return None


class Assignment:
    """Trusted harness creates one synthetic assignment and approves one pairing."""
    def __init__(self, *, scenario="answer", defer=False, key=None, store_path=None):
        self.key = key or Ed25519PrivateKey.generate()
        self.gateway = AssignmentGateway(self.key.public_key(), scenario=scenario, defer=defer, store_path=store_path)
        self.client = OAuthClientInformationFull(client_id=CLIENT, redirect_uris=[CALLBACK],
            token_endpoint_auth_method="none", grant_types=["authorization_code"], scope=SCOPE)
        self.pending = {}
        self.approved = None
        self.codes = {}
        self.routes = Starlette(routes=create_auth_routes(self, AnyHttpUrl(ISSUER)))

    def available(self):
        t = self.gateway.trial
        return (not self.gateway.revoked and not self.gateway.active and not t.finished
                and 0 <= t.clock() - t.start <= START_LIMIT)

    def revoke(self):
        # Publish the irreversible deny flag without waiting for the writer's
        # lock. Its final in-transaction identity check must see revocation.
        self.gateway.revoked = True
        self.gateway.active = None
        self.codes.clear()
        self.pending.clear()
        self.approved = None

    def approve(self, ref):
        # Private harness operation. Never exposed as an HTTP route or an MCP tool.
        if not self.available() or ref not in self.pending or self.codes or self.approved:
            raise PermissionError
        self.approved = ref

    async def get_client(self, client_id):
        return self.client if client_id == CLIENT else None

    async def authorize(self, client, params):
        if not self.available() or len(self.pending) >= 16 or self.codes:
            raise AuthorizeError("access_denied")
        ref = secrets.token_hex(16)
        self.pending[ref] = params
        return ISSUER+"/confirm?ref="+ref

    def confirm(self, request):
        ref = request.query_params.get("ref")
        if not self.available() or ref not in self.pending:
            return JSONResponse({},403,headers=HEADERS)
        if request.method == "GET":
            return HTMLResponse(f"""<h1>Willow synthetic assignment</h1>
            Read the assigned brief and submit one review or block. No task acceptance.
            <p>{ref}</p><form method="post"><button>Confirm assignment</button></form>""",headers=HEADERS)
        if request.headers.getlist("origin") != [ISSUER] or self.approved != ref:
            return JSONResponse({},403,headers=HEADERS)
        params = self.pending[ref]
        self.pending.clear()
        self.approved = None
        code = secrets.token_urlsafe(32)
        self.codes[code] = (monotonic()+60, AuthorizationCode(code=code, scopes=[SCOPE],
            client_id=CLIENT, code_challenge=params.code_challenge, expires_at=time()+60,
            redirect_uri=params.redirect_uri, redirect_uri_provided_explicitly=True,
            resource=RESOURCE, subject=EXPECTED.principal))
        return RedirectResponse(construct_redirect_uri(CALLBACK, code=code, state=params.state),
                                status_code=303,headers=HEADERS)

    async def load_authorization_code(self, client, authorization_code):
        deadline, code = self.codes.pop(authorization_code,(0,None))
        if self.available() and monotonic() < deadline:
            return code

    async def exchange_authorization_code(self, client, authorization_code):
        # Called by the SDK after verification of the single-use code and S256 proof.
        return self.issue()

    def issue(self):
        """Internal only. No alternate HTTP route for grant issuance."""
        if not self.available():
            raise TokenError("invalid_grant")
        trial = self.gateway.trial
        if not trial.claim_id or trial.state() != "running":
            raise TokenError("invalid_grant")
        # Round the absolute deadline once, downward. Never advertise a TTL
        # longer than the signed lifetime left at the wall-clock sample.
        wall = time()
        elapsed = trial.clock() - trial.start
        if not 0 <= elapsed <= START_LIMIT:
            raise TokenError("invalid_grant")
        expires = int(wall + (DEADLINE - elapsed))
        ttl = int(expires - wall)
        grant = secrets.token_hex(16)
        token = jwt.encode(dict(iss=ISSUER,aud=RESOURCE,client_id=CLIENT,sub=EXPECTED.principal,
            run_id=trial.run_id,scope=SCOPE,iat=int(wall),exp=expires,jti=grant), self.key,
            algorithm="EdDSA",headers={"typ":"at+jwt"})
        self.gateway.active = grant
        self.pending.clear()
        return OAuthToken(access_token=token, expires_in=ttl, scope=SCOPE)

    async def issuer(self, scope, receive, send):
        req = Request(scope,receive)
        path = req.url.path
        response = JSONResponse({"error":"invalid_request"},400,headers=HEADERS)
        if (req.url.scheme != "https" or req.headers.getlist("host") != [ISSUER.split("//")[1]]
                or scope["raw_path"] != path.encode()):
            return await response(scope,receive,send)
        if path == "/.well-known/oauth-authorization-server" and req.method == "GET":
            response = JSONResponse(dict(issuer=ISSUER,authorization_endpoint=ISSUER+"/authorize",
                token_endpoint=ISSUER+"/token",scopes_supported=[SCOPE],response_types_supported=["code"],
                grant_types_supported=["authorization_code"],token_endpoint_auth_methods_supported=["none"],
                code_challenge_methods_supported=["S256"]),headers=HEADERS)
        elif path == "/authorize" and req.method == "GET" and self.available():
            fixed = dict(client_id=CLIENT,scope=SCOPE,redirect_uri=CALLBACK,resource=RESOURCE,
                         response_type="code",code_challenge_method="S256")
            q = req.query_params
            if (len(q.multi_items()) == len(fixed)+2 and all(q.get(k)==v for k,v in fixed.items())
                    and q.get("state") and re.fullmatch(r"[a-zA-Z0-9_-]{43}",q.get("code_challenge",""))):
                return await self.routes(scope,receive,send)
        elif path == "/confirm" and req.method in ("GET","POST"):
            response = self.confirm(req)
        elif (path == "/token" and req.method == "POST" and not req.url.query
              and req.headers.get("content-type","").split(";")[0]=="application/x-www-form-urlencoded"):
            body = await req.body()
            form = parse_qs(body.decode("ascii","replace"),keep_blank_values=True)
            fixed = dict(client_id=CLIENT,resource=RESOURCE,redirect_uri=CALLBACK,grant_type="authorization_code")
            if (set(form)==set(fixed)|{"code","code_verifier"} and all(len(v)==1 for v in form.values())
                    and all(form[k]==[v] for k,v in fixed.items())
                    and re.fullmatch(r"[A-Za-z0-9._~-]{43,128}",form["code_verifier"][0])):
                async def replay():
                    return {"type":"http.request","body":body,"more_body":False}
                return await self.routes(scope,replay,send)
        await response(scope,receive,send)
