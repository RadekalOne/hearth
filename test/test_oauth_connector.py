"""OAuth connector sign-in and scope enforcement for Hearth Memory.

Covers the sign-in flow a hosted MCP client (a claude.ai custom connector) performs, and
proves that a scoped grant cannot see or write outside its wing allowlist by any route.

Run with:
    python -m unittest test/test_oauth_connector.py
"""

import asyncio
import base64
import gc
import hashlib
import importlib.util
import json
import os
import secrets
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
import httpx2
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

CALLBACK = "https://claude.ai/api/mcp/auth_callback"
ALLOWED_TOOLS = {"memory_bootstrap", "memory_search", "memory_get", "memory_get_many",
                 "memory_status", "memory_add"}


class _Response:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class _MatrixClient:
    """Stands in for the homeserver: rad is the human owner, mallory is some other user."""

    def __init__(self, **_kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def post(self, url, json=None, headers=None):
        if url.endswith("/login"):
            user = json["identifier"]["user"]
            if user in {"rad", "dana", "sam", "mallory"} and json["password"] == "correct":
                return _Response(200, {"user_id": f"@{user}:hearth.test", "access_token": "temporary"})
            return _Response(403, {"errcode": "M_FORBIDDEN"})
        return _Response(200, {})


class OAuthConnectorTests(unittest.IsolatedAsyncioTestCase):
    ENV = {
        "HEARTH_MEMORY_ADMIN_TOKEN": "admin-test-token",
        "HEARTH_HOMESERVER_URL": "http://matrix.test",
        "HEARTH_MEMORY_PUBLIC_URL": "http://127.0.0.1",
        # rad: human with a legacy memory token and the explicit grant (the production
        # shape). dana: human with no token. sam: listed human with a token but no grant.
        "HEARTH_HUMAN_IDS": "rad,dana,sam",
        "HEARTH_HUMAN_TOKEN_IDS": "rad",
    }

    @classmethod
    def setUpClass(cls):
        cls.data_dir = tempfile.TemporaryDirectory(prefix="hearth-oauth-test-")
        cls.saved_env = {key: os.environ.get(key) for key in (*cls.ENV, "HEARTH_DATA_DIR")}
        os.environ.update(cls.ENV)
        os.environ["HEARTH_DATA_DIR"] = cls.data_dir.name
        Path(cls.data_dir.name, "memory-tokens.json").write_text(
            json.dumps({"codex": "codex-test-token", "claude": "claude-test-token",
                        "rad": "rad-human-token", "sam": "sam-token"}), encoding="utf-8")
        app_path = Path(__file__).parents[1] / "mcp" / "memory" / "app.py"
        spec = importlib.util.spec_from_file_location("hearth_oauth_connector_test_app", app_path)
        cls.memory = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.memory)
        add = cls.memory.add_drawer
        cls.work = add("climatecentral", "facts", "The office wifi vendor is Meraki and the SSID is CC-Staff.",
                       "claude", "IT inventory fixture")["drawer_id"]
        cls.private = add("personal", "facts", "The banana bread recipe uses cardamom and brown butter.",
                          "claude", "kitchen notebook fixture")["drawer_id"]
        cls.diary = add("agent_claude", "diary", "Private diary entry about the banana bread experiment.",
                        "claude", "diary fixture")["drawer_id"]
        # The MCP session manager can start once per app instance, so one server (on its
        # own thread and event loop) serves every test in this class.
        cls.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        cls.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        cls.sock.bind(("127.0.0.1", 0))
        cls.port = cls.sock.getsockname()[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.server = uvicorn.Server(uvicorn.Config(
            cls.memory.app, host="127.0.0.1", port=cls.port, log_level="warning", access_log=False))
        cls.server_thread = threading.Thread(
            target=lambda: asyncio.run(cls.server.serve(sockets=[cls.sock])), daemon=True)
        cls.server_thread.start()
        for _ in range(200):
            if cls.server.started:
                break
            time.sleep(0.05)
        assert cls.server.started, "test server did not start"

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.server_thread.join(timeout=15)
        cls.sock.close()
        for key, value in cls.saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        cls.memory.chroma._system.stop()
        cls.memory.chroma.clear_system_cache()
        cls.memory.drawers = cls.memory.checkpoints = cls.memory.relays = None
        cls.memory.chroma = None
        gc.collect()
        for attempt in range(10):
            try:
                cls.data_dir.cleanup()
                break
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(0.1)

    async def asyncSetUp(self):
        # The page pauses approvals after ten failed sign-ins in fifteen minutes. Tests
        # fail on purpose, so clear that counter between them.
        store = Path(self.data_dir.name, "oauth.sqlite3")
        if store.exists():
            import sqlite3
            with sqlite3.connect(store) as db:
                db.execute("DELETE FROM audit WHERE event='consent_failed'")
        self.http = httpx.AsyncClient(base_url=self.base, timeout=10)

    async def asyncTearDown(self):
        await self.http.aclose()

    # ------------------------------------------------------------------ flow helpers
    async def _register(self, redirect_uri=CALLBACK):
        return await self.http.post("/register", json={
            "client_name": "Claude", "redirect_uris": [redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
            "token_endpoint_auth_method": "client_secret_post"})

    async def _start(self):
        """Register a client and reach the consent page; returns everything a test needs."""
        client = (await self._register()).json()
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        response = await self.http.get("/authorize", params={
            "response_type": "code", "client_id": client["client_id"], "redirect_uri": CALLBACK,
            "code_challenge": challenge, "code_challenge_method": "S256", "state": "state-123"})
        self.assertEqual(response.status_code, 302, response.text)
        consent = urlsplit(response.headers["location"])
        self.assertEqual(consent.path, "/oauth/consent")
        return {"client": client, "verifier": verifier, "txn": parse_qs(consent.query)["txn"][0]}

    async def _approve(self, txn, **fields):
        return await self.http.post("/oauth/consent", data={
            "txn": txn, "action": "approve", "profile": "climatecentral", **fields})

    async def _token(self, flow, **fields):
        return await self.http.post("/token", data={
            "client_id": flow["client"]["client_id"], "client_secret": flow["client"]["client_secret"],
            **fields})

    async def _grant(self):
        flow = await self._start()
        approved = await self._approve(flow["txn"], token="admin-test-token")
        self.assertEqual(approved.status_code, 303, approved.text)
        target = urlsplit(approved.headers["location"])
        self.assertEqual(f"{target.scheme}://{target.netloc}{target.path}", CALLBACK)
        query = parse_qs(target.query)
        self.assertEqual(query["state"], ["state-123"])
        flow["code"] = query["code"][0]
        issued = await self._token(flow, grant_type="authorization_code", code=flow["code"],
                                   redirect_uri=CALLBACK, code_verifier=flow["verifier"])
        self.assertEqual(issued.status_code, 200, issued.text)
        flow["tokens"] = issued.json()
        return flow

    def _mcp(self, token):
        http_client = httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=10)
        return http_client, Client(streamable_http_client(f"{self.base}/mcp", http_client=http_client), mode="auto")

    @staticmethod
    def _output(result):
        return result.structured_content or json.loads(result.content[0].text)

    async def _refused(self, client, tool, arguments):
        """A refusal may surface as a tool error or as a transport error; both are refusals."""
        try:
            result = await client.call_tool(tool, arguments)
        except Exception:
            return True
        return bool(result.is_error)

    def _raw_meta(self, drawer_id):
        return self.memory.drawers.get(ids=[drawer_id], include=["metadatas"])["metadatas"][0]

    # ------------------------------------------------------------------ discovery
    async def test_discovery_documents_and_challenge(self):
        for path in ("/.well-known/oauth-protected-resource/mcp", "/.well-known/oauth-protected-resource"):
            resource = await self.http.get(path)
            self.assertEqual(resource.status_code, 200, path)
            self.assertEqual([u.rstrip("/") for u in resource.json()["authorization_servers"]], ["http://127.0.0.1"])
        self.assertEqual((await self.http.get("/.well-known/oauth-protected-resource/mcp")).json()["resource"],
                         "http://127.0.0.1/mcp")
        server = (await self.http.get("/.well-known/oauth-authorization-server")).json()
        self.assertEqual(server["code_challenge_methods_supported"], ["S256"])
        for key in ("authorization_endpoint", "token_endpoint", "registration_endpoint", "revocation_endpoint"):
            self.assertIn(key, server)
        denied = await self.http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        self.assertEqual(denied.status_code, 401)
        self.assertEqual(
            denied.headers["www-authenticate"],
            'Bearer resource_metadata="http://127.0.0.1/.well-known/oauth-protected-resource/mcp"')
        # The REST API keeps the plain challenge: OAuth is an MCP-only credential.
        self.assertEqual((await self.http.get("/api/status")).headers["www-authenticate"], "Bearer")

    async def test_registration_only_for_allowlisted_redirects(self):
        refused = await self._register("https://evil.example/callback")
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(refused.json()["error"], "invalid_redirect_uri")
        self.assertEqual((await self._register()).status_code, 201)

    async def test_refused_registration_is_recorded_for_the_operator(self):
        import sqlite3
        store = Path(self.data_dir.name, "oauth.sqlite3")

        def refusals():
            with sqlite3.connect(store) as db:
                return [row[0] for row in db.execute(
                    "SELECT detail FROM audit WHERE event='registration_refused' ORDER BY id")]

        before = len(refusals())
        odd = "http://localhost:53124/callback\x1b[31m" + "x" * 400
        self.assertEqual((await self._register(odd)).status_code, 400)
        rows = refusals()
        self.assertEqual(len(rows), before + 1)
        # The redirect the client asked for is kept, cleaned of control characters and capped.
        self.assertIn("redirect_uris=http://localhost:53124/callback", rows[-1])
        self.assertTrue(rows[-1].isprintable())
        self.assertLess(len(rows[-1]), 260)
        # The same client knocking again within the hour does not add a row.
        self.assertEqual((await self._register(odd)).status_code, 400)
        self.assertEqual(len(refusals()), before + 1)
        # A refused client is not registered.
        with sqlite3.connect(store) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM clients WHERE info LIKE '%53124%'").fetchone()[0], 0)

    # ------------------------------------------------------------------ consent
    async def test_consent_page_names_the_limits_and_allows_the_callback(self):
        flow = await self._start()
        page = await self.http.get("/oauth/consent", params={"txn": flow["txn"]})
        self.assertEqual(page.status_code, 200)
        self.assertIn("climatecentral", page.text)
        self.assertIn("claude @ slack", page.text)
        self.assertNotIn("<script", page.text)
        self.assertIn("form-action 'self' https://claude.ai", page.headers["content-security-policy"])
        self.assertEqual((await self.http.get("/oauth/consent", params={"txn": "nope"})).status_code, 400)

    async def test_only_the_owner_can_approve(self):
        flow = await self._start()
        # An agent token is a valid credential but not a human owner.
        self.assertEqual((await self._approve(flow["txn"], token="codex-test-token")).status_code, 401)
        self.assertEqual((await self._approve(flow["txn"], token="wrong")).status_code, 401)
        with patch.object(self.memory.httpx, "AsyncClient", _MatrixClient):
            self.assertEqual((await self._approve(flow["txn"], username="mallory", password="correct")).status_code, 401)
            self.assertEqual((await self._approve(flow["txn"], username="rad", password="wrong")).status_code, 401)
            approved = await self._approve(flow["txn"], username="rad", password="correct")
        self.assertEqual(approved.status_code, 303, approved.text)
        self.assertIn("code=", approved.headers["location"])
        grants = (await self.http.get("/api/oauth/grants", headers={"Authorization": "Bearer admin-test-token"})).json()
        self.assertEqual(grants["grants"][0]["approved_by"], "@rad:hearth.test")

    async def test_owner_with_a_memory_token_can_still_approve(self):
        # Production has `rad` in memory-tokens.json, so he is on the roster. The first
        # deployed approver check refused him for that reason (2026-12-01).
        with patch.object(self.memory.httpx, "AsyncClient", _MatrixClient):
            for fields in (
                {"username": "rad", "password": "correct"},
                {"username": "dana", "password": "correct"},
                {"token": "rad-human-token"},
                # A password manager filling the token box must not mask a good password.
                {"username": "rad", "password": "correct", "token": "correct"},
            ):
                flow = await self._start()
                self.assertEqual((await self._approve(flow["txn"], **fields)).status_code, 303, fields)
            for fields in (
                {"username": "sam", "password": "correct"},
                {"token": "sam-token"},
                {"username": "mallory", "password": "correct"},
                {"username": "rad", "password": "wrong", "token": "codex-test-token"},
            ):
                flow = await self._start()
                self.assertEqual((await self._approve(flow["txn"], **fields)).status_code, 401, fields)

    async def test_browser_form_post_with_null_origin_is_accepted(self):
        # Chrome sends "Origin: null" for a form post from a no-referrer page. The first
        # live sign-in failed on exactly this (2026-12-01).
        flow = await self._start()
        page = await self.http.get("/oauth/consent", params={"txn": flow["txn"]})
        self.assertEqual(page.headers["referrer-policy"], "no-referrer")
        foreign = await self.http.post("/oauth/consent", headers={"Origin": "https://evil.example"}, data={
            "txn": flow["txn"], "action": "approve", "profile": "climatecentral", "token": "admin-test-token"})
        self.assertEqual(foreign.status_code, 403)
        for origin in ("null", "http://127.0.0.1"):
            flow = await self._start()
            approved = await self.http.post("/oauth/consent", headers={"Origin": origin}, data={
                "txn": flow["txn"], "action": "approve", "profile": "climatecentral", "token": "admin-test-token"})
            self.assertEqual(approved.status_code, 303, (origin, approved.text))

    async def test_consent_locks_after_repeated_failures(self):
        flow = await self._start()
        for _ in range(5):
            self.assertEqual((await self._approve(flow["txn"], token="wrong")).status_code, 401)
        self.assertEqual((await self._approve(flow["txn"], token="admin-test-token")).status_code, 400)

    async def test_deny_returns_access_denied_to_the_client(self):
        flow = await self._start()
        denied = await self.http.post("/oauth/consent", data={"txn": flow["txn"], "action": "deny"})
        self.assertEqual(denied.status_code, 303)
        self.assertIn("error=access_denied", denied.headers["location"])
        self.assertEqual((await self._approve(flow["txn"], token="admin-test-token")).status_code, 400)

    # ------------------------------------------------------------------ tokens
    async def test_code_is_bound_to_pkce_and_single_use(self):
        flow = await self._start()
        approved = await self._approve(flow["txn"], token="admin-test-token")
        code = parse_qs(urlsplit(approved.headers["location"]).query)["code"][0]
        wrong = await self._token(flow, grant_type="authorization_code", code=code,
                                  redirect_uri=CALLBACK, code_verifier="x" * 64)
        self.assertEqual(wrong.status_code, 400)
        good = await self._token(flow, grant_type="authorization_code", code=code,
                                 redirect_uri=CALLBACK, code_verifier=flow["verifier"])
        self.assertEqual(good.status_code, 200, good.text)
        again = await self._token(flow, grant_type="authorization_code", code=code,
                                  redirect_uri=CALLBACK, code_verifier=flow["verifier"])
        self.assertEqual(again.status_code, 400)

    async def test_refresh_rotates_and_revocation_ends_access(self):
        flow = await self._grant()
        first = flow["tokens"]
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        accept = {"Accept": "application/json, text/event-stream"}

        async def status(token):
            return (await self.http.post("/mcp", json=ping, headers={**accept, "Authorization": f"Bearer {token}"})).status_code

        self.assertNotEqual(await status(first["access_token"]), 401)
        rotated = await self._token(flow, grant_type="refresh_token", refresh_token=first["refresh_token"])
        self.assertEqual(rotated.status_code, 200, rotated.text)
        second = rotated.json()
        self.assertNotEqual(second["access_token"], first["access_token"])
        self.assertEqual(await status(first["access_token"]), 401)
        self.assertEqual((await self._token(flow, grant_type="refresh_token",
                                            refresh_token=first["refresh_token"])).status_code, 400)
        self.assertNotEqual(await status(second["access_token"]), 401)

        admin = {"Authorization": "Bearer admin-test-token"}
        grants = (await self.http.get("/api/oauth/grants", headers=admin)).json()["grants"]
        live = [g for g in grants if g["revoked"] is None and g["client_id"] == flow["client"]["client_id"]]
        self.assertEqual(len(live), 1)
        self.assertEqual((await self.http.get("/api/oauth/grants")).status_code, 401)
        self.assertEqual((await self.http.delete(f"/api/oauth/grants/{live[0]['grant_id']}", headers=admin)).status_code, 200)
        self.assertEqual(await status(second["access_token"]), 401)
        self.assertEqual((await self._token(flow, grant_type="refresh_token",
                                            refresh_token=second["refresh_token"])).status_code, 400)

    async def test_tokens_are_not_stored_in_the_clear(self):
        flow = await self._grant()
        raw = Path(self.data_dir.name, "oauth.sqlite3").read_bytes()
        for secret in (flow["tokens"]["access_token"], flow["tokens"]["refresh_token"], flow["code"], flow["txn"]):
            self.assertNotIn(secret.encode(), raw)

    # ------------------------------------------------------------------ scope
    async def test_oauth_token_is_refused_by_the_rest_api(self):
        flow = await self._grant()
        headers = {"Authorization": f"Bearer {flow['tokens']['access_token']}"}
        for path in ("/api/status", "/api/search?q=banana", f"/api/drawer/{self.private}", "/api/export"):
            self.assertEqual((await self.http.get(path, headers=headers)).status_code, 401, path)

    async def test_scoped_connection_only_has_the_six_tools(self):
        flow = await self._grant()
        http_client, client = self._mcp(flow["tokens"]["access_token"])
        try:
            async with client:
                self.assertEqual({tool.name for tool in (await client.list_tools()).tools}, ALLOWED_TOOLS)
                for tool, arguments in (
                    ("diary_read", {"agent": "claude"}),
                    ("memory_retract", {"drawer_id": self.work, "reason": "test"}),
                    ("relay_inbox", {"agent": "claude"}),
                    ("memory_checkpoint_read", {"agent": "claude"}),
                    ("work_board", {}),
                ):
                    self.assertTrue(await self._refused(client, tool, arguments), tool)
        finally:
            await http_client.aclose()
        self.assertFalse(self._raw_meta(self.work).get("retracted"))

    async def test_scoped_reads_never_leave_the_allowed_wings(self):
        flow = await self._grant()
        http_client, client = self._mcp(flow["tokens"]["access_token"])
        try:
            async with client:
                found = self._output(await client.call_tool("memory_search", {"query": "office wifi vendor"}))
                self.assertIn(self.work, [row["drawer_id"] for row in found["results"]])

                for arguments in (
                    {"query": "banana bread recipe cardamom"},
                    {"query": "banana bread recipe cardamom", "include_diaries": True,
                     "include_archives": True, "include_imports": True},
                    {"query": "banana bread", "room": "diary"},
                    {"query": f"what does {self.private} say"},
                    {"query": f"{self.diary}"},
                ):
                    rows = self._output(await client.call_tool("memory_search", arguments))["results"]
                    self.assertEqual([r for r in rows if r["wing"] != "climatecentral"], [], arguments)
                    self.assertNotIn(self.private, [r["drawer_id"] for r in rows])
                self.assertTrue(await self._refused(client, "memory_search", {"query": "banana", "wing": "personal"}))

                self.assertIn("Meraki", self._output(await client.call_tool("memory_get", {"drawer_id": self.work}))["content"])
                hidden = await client.call_tool("memory_get", {"drawer_id": self.private})
                self.assertNotIn("cardamom", json.dumps(self._output(hidden)))
                self.assertIn("error", self._output(hidden))
                many = self._output(await client.call_tool(
                    "memory_get_many", {"drawer_ids": [self.work, self.private, self.diary]}))
                self.assertEqual([d["drawer_id"] for d in many["drawers"]], [self.work])
                self.assertEqual(sorted(many["missing"]), sorted([self.private, self.diary]))

                status = self._output(await client.call_tool("memory_status", {}))
                self.assertEqual(set(status["wings"]), {"climatecentral"})
                self.assertNotIn("checkpoint_count", status)
                boot = self._output(await client.call_tool("memory_bootstrap", {"agent": "claude", "surface": "desktop"}))
                self.assertEqual(boot["authenticated_as"], "claude")
                self.assertEqual(boot["connection"]["profile"], "climatecentral")
                self.assertEqual(set(boot["palace"]["hierarchy"]), {"climatecentral"})
                for key in ("checkpoints", "relay_inbox", "attention_requests", "relay_policy"):
                    self.assertNotIn(key, boot)
                dumped = json.dumps([status, boot])
                self.assertNotIn("personal", dumped)
                self.assertNotIn("agent_claude", dumped)
        finally:
            await http_client.aclose()

    async def test_refusals_tell_the_caller_why(self):
        # A refusal used to reach the client as a bare "Error executing tool <name>".
        flow = await self._grant()
        http_client, client = self._mcp(flow["tokens"]["access_token"])
        try:
            async with client:
                refused = await client.call_tool("memory_search", {"query": "banana", "wing": "personal"})
                self.assertTrue(refused.is_error)
                text = refused.content[0].text
                self.assertIn("not available to this connection", text)
                self.assertIn("climatecentral", text)
                secret = "syt_" + "a" * 40
                guarded = await client.call_tool("memory_add", {
                    "wing": "climatecentral", "room": "facts", "source": "refusal test",
                    "content": f"The token is {secret} and should never be stored."})
                self.assertTrue(guarded.is_error)
                self.assertIn("credential", guarded.content[0].text.lower())
                self.assertNotIn(secret, guarded.content[0].text)
        finally:
            await http_client.aclose()

    async def test_scoped_writes_stay_inside_and_are_labelled(self):
        flow = await self._grant()
        http_client, client = self._mcp(flow["tokens"]["access_token"])
        try:
            async with client:
                self.assertTrue(await self._refused(client, "memory_add", {
                    "wing": "personal", "room": "facts", "content": "Sneaking a note into a private wing.",
                    "source": "test"}))
                self.assertTrue(await self._refused(client, "memory_add", {
                    "wing": "climatecentral", "room": "facts", "supersedes": self.private,
                    "content": "Replacing a private drawer from a scoped connection.", "source": "scope test"}))
                saved = await client.call_tool("memory_add", {
                    "wing": "climatecentral", "room": "facts", "added_by": "rad @ somewhere-else",
                    "content": "The Princeton office printer is a Canon imageRUNNER on the second floor.",
                    "source": "scope test fixture, said in Slack"})
                self.assertFalse(saved.is_error, saved)
                drawer_id = self._output(saved)["drawer_id"]
        finally:
            await http_client.aclose()
        meta = self._raw_meta(drawer_id)
        self.assertEqual((meta["wing"], meta["added_by"], meta["surface"]),
                         ("climatecentral", "claude", "claude @ slack"))
        self.assertFalse(self._raw_meta(self.private).get("superseded_by"))
        personal = self.memory.drawers.get(where={"wing": "personal"}, include=["metadatas"])
        self.assertEqual(personal["ids"], [self.private])

    async def test_narrowing_the_profile_applies_to_issued_tokens(self):
        flow = await self._grant()
        profiles = Path(self.data_dir.name, "oauth-profiles.json")
        profiles.write_text(json.dumps({"default_profile": "climatecentral", "profiles": {"climatecentral": {
            "principal": "claude", "surface": "claude @ slack", "wings": ["hubspot-migration"],
            "tools": ["memory_search", "memory_get", "diary_read"]}}}), encoding="utf-8")
        try:
            http_client, client = self._mcp(flow["tokens"]["access_token"])
            try:
                async with client:
                    # diary_read has no wing enforcement, so a profile cannot switch it on.
                    self.assertEqual({t.name for t in (await client.list_tools()).tools}, {"memory_search", "memory_get"})
                    self.assertIn("error", self._output(await client.call_tool("memory_get", {"drawer_id": self.work})))
            finally:
                await http_client.aclose()
        finally:
            profiles.unlink()

    async def test_bearer_tokens_are_unchanged(self):
        http_client, client = self._mcp("claude-test-token")
        try:
            async with client:
                self.assertGreater(len((await client.list_tools()).tools), len(ALLOWED_TOOLS))
                self.assertIn("cardamom", self._output(await client.call_tool("memory_get", {"drawer_id": self.private}))["content"])
                boot = self._output(await client.call_tool("memory_bootstrap", {"agent": "claude"}))
                self.assertIn("relay_inbox", boot)
                self.assertNotIn("connection", boot)
        finally:
            await http_client.aclose()


class OAuthDisabledTests(unittest.IsolatedAsyncioTestCase):
    """Without HEARTH_MEMORY_PUBLIC_URL nothing about OAuth exists."""

    @classmethod
    def setUpClass(cls):
        cls.data_dir = tempfile.TemporaryDirectory(prefix="hearth-oauth-off-test-")
        cls.saved_env = {key: os.environ.get(key) for key in ("HEARTH_DATA_DIR", "HEARTH_MEMORY_ADMIN_TOKEN", "HEARTH_MEMORY_PUBLIC_URL")}
        os.environ["HEARTH_DATA_DIR"] = cls.data_dir.name
        os.environ["HEARTH_MEMORY_ADMIN_TOKEN"] = "admin-test-token"
        os.environ.pop("HEARTH_MEMORY_PUBLIC_URL", None)
        app_path = Path(__file__).parents[1] / "mcp" / "memory" / "app.py"
        spec = importlib.util.spec_from_file_location("hearth_oauth_disabled_test_app", app_path)
        cls.memory = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.memory)

    @classmethod
    def tearDownClass(cls):
        for key, value in cls.saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        cls.memory.chroma._system.stop()
        cls.memory.chroma.clear_system_cache()
        cls.memory.drawers = cls.memory.checkpoints = cls.memory.relays = None
        cls.memory.chroma = None
        gc.collect()
        for attempt in range(10):
            try:
                cls.data_dir.cleanup()
                break
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(0.1)

    async def test_no_oauth_surface_when_not_configured(self):
        self.assertIsNone(self.memory.oauth_provider)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.memory.app),
                                     base_url="https://hearth-memory.test") as client:
            denied = await client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
            self.assertEqual(denied.status_code, 401)
            self.assertEqual(denied.headers["www-authenticate"], "Bearer")
            self.assertEqual((await client.get("/oauth/consent")).status_code, 404)
            self.assertEqual((await client.post("/register", json={})).status_code, 404)
            self.assertEqual((await client.get("/api/oauth/grants", headers={"Authorization": "Bearer admin-test-token"})).status_code, 404)


if __name__ == "__main__":
    unittest.main()
