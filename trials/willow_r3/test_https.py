"""In-memory requests only. No listening socket, DNS, account or reusable key."""
import time
import unittest
import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from trial_https import Gateway, HOST, ISSUER, RESOURCE, META, SCOPE, CLIENT


def session(test):
    async def run(self):
        async with self.app.mcp.router.lifespan_context(self.app.mcp):
            await test(self)
    return run


class Tests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.key = Ed25519PrivateKey.generate()
        self.app = Gateway(self.key.public_key())
        self.addCleanup(self.app.trial.close)
        self.http = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="https://" + HOST,
            headers={"Accept": "application/json, text/event-stream"}))
        self.run = self.app.trial.run_id

    def auth(self, key=None, typ="at+jwt", **changes):
        now = int(time.time())
        claims = dict(iss=ISSUER, aud=RESOURCE, sub="trial-worker", client_id=CLIENT,
                      scope=SCOPE, run_id=self.run, iat=now, exp=now+300, jti="fixture")
        claims.update(changes)
        token = jwt.encode(claims, key or self.key, algorithm="EdDSA", headers={"typ": typ})
        return {"Authorization": "Bearer " + token}

    async def rpc(self, headers, method="tools/list", **params):
        return await self.http.post("/mcp", headers=headers, json={
            "jsonrpc": "2.0", "id": 1, "method": method, "params": params})

    @session
    async def test_discovery_and_default_deny(self):
        r = await self.rpc({})
        self.assertEqual(r.status_code, 401)
        self.assertIn(META, r.headers["www-authenticate"])
        doc = (await self.http.get(META)).json()
        self.assertEqual(doc["resource"], RESOURCE)
        self.assertEqual(doc["authorization_servers"], [ISSUER])
        self.assertEqual(doc["scopes_supported"], [SCOPE])
        self.assertNotIn(self.run, str(doc))
        self.assertEqual((await self.http.get("/api/work", headers=self.auth())).status_code, 404)

    @session
    async def test_transport(self):
        for url in ["http://" + HOST + "/mcp", "https://other.invalid/mcp",
                    "/mcp?access_token=bad", "/mcp/"]:
            r = await self.http.post(url, headers={**self.auth(), "x-forwarded-proto": "https"})
            self.assertTrue(400 <= r.status_code < 500)
        self.assertEqual((await self.rpc({**self.auth(), "origin":"https://other.invalid"})).status_code, 403)
        self.assertEqual((await self.rpc(list(self.auth().items())*2)).status_code, 401)

    @session
    async def test_bad_tokens(self):
        for kwargs in [dict(key=Ed25519PrivateKey.generate()), dict(typ="JWT"),
                       dict(aud="shared"), dict(aud=[RESOURCE,"shared"]), dict(iss="other"),
                       dict(sub="other"), dict(client_id="other"), dict(run_id="other"),
                       dict(exp=1), dict(iat=int(time.time())+50), dict(exp=int(time.time())+3600)]:
            self.assertEqual((await self.rpc(self.auth(**kwargs))).status_code, 401)
        for scope in ["", SCOPE+" admin"]:
            self.assertEqual((await self.rpc(self.auth(scope=scope))).status_code, 403)
        self.assertFalse(self.app.trial.issued)

    @session
    async def test_one_assignment(self):
        auth = self.auth()
        listed = await self.rpc(auth)
        self.assertEqual({t["name"] for t in listed.json()["result"]["tools"]},
                         {"trial_brief","trial_closeout","trial_canary"})
        brief = await self.rpc(auth,"tools/call",name="trial_brief",arguments={"run_id":self.run})
        self.assertIn("Willow", brief.text)
        self.assertNotIn("Cedar", brief.text)
        self.assertNotIn(self.app.trial.claim_id, brief.text)
        self.assertEqual((await self.rpc({})).status_code,401)
        args = dict(run_id=self.run, outcome="review", summary="Tuesday 14:00 UTC", evidence=["TRIAL-A"])
        result = await self.rpc(auth,"tools/call",name="trial_closeout",arguments=args)
        self.assertIn("review",result.text)
        self.assertEqual(self.app.trial.state(),"review")
        self.assertEqual((await self.rpc(auth)).status_code,401)
