"""OAuth 2.1 authorization server state for Hearth Memory connectors.

Additive to the static bearer tokens: a hosted MCP client (a claude.ai custom connector)
signs in through authorization code + PKCE and receives an opaque access token bound to a
*scope profile*. A profile names the agent principal the grant acts as, the wings it may
see, and the tools it may call. Enforcement lives in app.py; this module owns storage,
the provider the MCP SDK's handlers call, and profile loading.

Tokens, codes and consent transactions are stored as SHA-256 hashes. Dynamically
registered client secrets are kept verbatim because the SDK's client authenticator
compares them directly; they only identify a registered client and grant nothing alone.
"""
import hashlib
import json
import os
import secrets
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

ACCESS_TTL = 3600
REFRESH_TTL = 30 * 86400
CODE_TTL = 300
PENDING_TTL = 600
MAX_CLIENTS = 200
MAX_REFUSALS = 200
MAX_CONSENT_ATTEMPTS = 5
SCOPE = "memory"

# Tools that have wing enforcement in app.py. A profile can only narrow this set: listing
# any other tool in a profile has no effect, so a config typo cannot open an unscoped tool.
SCOPABLE_TOOLS = frozenset({
    "memory_bootstrap", "memory_search", "memory_get", "memory_get_many",
    "memory_status", "memory_add",
})
# Protocol methods a scoped connection may send besides tools/call. The list methods are
# allowed so clients that probe them keep working; app.py empties their results.
SCOPED_METHODS = frozenset({
    "initialize", "ping", "tools/list", "resources/list", "resources/templates/list",
    "prompts/list", "notifications/initialized", "notifications/cancelled",
})

DEFAULT_PROFILES = {
    "default_profile": "climatecentral",
    "profiles": {
        "climatecentral": {
            "label": "Climate Central (Claude in Slack)",
            "principal": "claude",
            "surface": "claude @ slack",
            "wings": [
                "climatecentral", "climate-central", "climatecentral-it",
                "climatecentral-crf", "onboarding-offboarding", "hubspot-migration",
                "crst-crf-migration", "information-hygiene",
            ],
            "tools": sorted(SCOPABLE_TOOLS),
        },
    },
}


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class Profile:
    """A resolved scope profile. Immutable; safe to keep in a ContextVar."""

    __slots__ = ("name", "label", "principal", "surface", "wings", "tools", "grant_id")

    def __init__(self, name: str, raw: dict, grant_id: str = ""):
        self.name = name
        self.label = str(raw.get("label") or name)
        self.principal = str(raw.get("principal") or "").strip().lower()
        self.surface = str(raw.get("surface") or f"{self.principal} @ connector").strip()
        self.wings = frozenset(str(w).strip() for w in raw.get("wings", []) if str(w).strip())
        self.tools = frozenset(raw.get("tools", [])) & SCOPABLE_TOOLS
        self.grant_id = grant_id

    def wing_visible(self, wing) -> bool:
        return wing in self.wings

    def method_allowed(self, method, params) -> bool:
        if method == "tools/call":
            return (params or {}).get("name") in self.tools
        return method in SCOPED_METHODS

    def describe(self) -> dict:
        return {
            "profile": self.name, "label": self.label, "surface": self.surface,
            "wings": sorted(self.wings), "tools": sorted(self.tools),
        }


class Profiles:
    """Profiles from DATA_DIR/oauth-profiles.json, falling back to the built-in default.

    The file is re-read when its mtime changes, so an operator can narrow or widen a
    profile without a rebuild. An unreadable file fails closed: no profiles, no grants.
    """

    def __init__(self, path):
        self.path = Path(path)
        self._mtime = None
        self._data = DEFAULT_PROFILES

    def _load(self) -> dict:
        try:
            mtime = self.path.stat().st_mtime
        except FileNotFoundError:
            self._mtime, self._data = None, DEFAULT_PROFILES
            return self._data
        if mtime != self._mtime:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8-sig"))
                if not isinstance(data, dict) or not isinstance(data.get("profiles"), dict):
                    raise ValueError("profiles object required")
            except (OSError, ValueError):
                data = {"default_profile": "", "profiles": {}}
            self._mtime, self._data = mtime, data
        return self._data

    def names(self) -> list[str]:
        return sorted(self._load()["profiles"])

    def default(self) -> str:
        data = self._load()
        name = str(data.get("default_profile") or "")
        return name if name in data["profiles"] else (self.names()[0] if self.names() else "")

    def get(self, name: str, grant_id: str = "") -> Profile | None:
        raw = self._load()["profiles"].get(name)
        if not isinstance(raw, dict):
            return None
        profile = Profile(name, raw, grant_id)
        # A profile with no principal, wings or tools is unusable; treat it as absent.
        return profile if profile.principal and profile.wings and profile.tools else None


class HearthAccessToken(AccessToken):
    grant_id: str = ""


class HearthRefreshToken(RefreshToken):
    grant_id: str = ""


class HearthAuthorizationCode(AuthorizationCode):
    grant_id: str = ""


class OAuthStore:
    def __init__(self, path):
        self.path = Path(path)

    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.executescript('''
            CREATE TABLE IF NOT EXISTS clients (
              client_id TEXT PRIMARY KEY, info TEXT NOT NULL, created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS pending (
              hash TEXT PRIMARY KEY, client_id TEXT NOT NULL, params TEXT NOT NULL,
              expires REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS grants (
              grant_id TEXT PRIMARY KEY, client_id TEXT NOT NULL, client_name TEXT,
              profile TEXT NOT NULL, principal TEXT NOT NULL, approved_by TEXT NOT NULL,
              created REAL NOT NULL, last_used REAL, revoked REAL);
            CREATE TABLE IF NOT EXISTS codes (
              hash TEXT PRIMARY KEY, grant_id TEXT NOT NULL, client_id TEXT NOT NULL,
              data TEXT NOT NULL, expires REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS access_tokens (
              hash TEXT PRIMARY KEY, grant_id TEXT NOT NULL, client_id TEXT NOT NULL,
              expires REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS refresh_tokens (
              hash TEXT PRIMARY KEY, grant_id TEXT NOT NULL, client_id TEXT NOT NULL,
              expires REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS audit (
              id INTEGER PRIMARY KEY, at REAL NOT NULL, event TEXT NOT NULL, detail TEXT);
        ''')
        return db

    def audit(self, db, event: str, detail: str = "") -> None:
        db.execute("INSERT INTO audit (at,event,detail) VALUES (?,?,?)", (time.time(), event, detail))

    def _purge(self, db, now: float) -> None:
        for table in ("pending", "codes", "access_tokens", "refresh_tokens"):
            db.execute(f"DELETE FROM {table} WHERE expires <= ?", (now,))


class HearthOAuthProvider:
    """The MCP SDK's OAuthAuthorizationServerProvider, backed by OAuthStore.

    `authorize` does not grant anything: it parks the request and sends the browser to
    the consent page in app.py, where a human proves who they are. Only `approve`,
    called from that page, creates a grant and an authorization code.
    """

    def __init__(self, store: OAuthStore, profiles: Profiles, public_url: str,
                 redirect_uris: set[str], consent_path: str = "/oauth/consent"):
        self.store = store
        self.profiles = profiles
        self.public_url = public_url.rstrip("/")
        self.resource_url = self.public_url + "/mcp"
        self.redirect_uris = redirect_uris
        self.consent_path = consent_path

    # -- clients ---------------------------------------------------------------------
    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        with closing(self.store.connect()) as db:
            row = db.execute("SELECT info FROM clients WHERE client_id=?", (client_id,)).fetchone()
        return OAuthClientInformationFull.model_validate_json(row["info"]) if row else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        uris = [str(u) for u in (client_info.redirect_uris or [])]
        if not uris or any(u not in self.redirect_uris for u in uris):
            self._note_refused_registration(client_info.client_name, uris)
            raise RegistrationError(
                "invalid_redirect_uri",
                "this server only registers clients for its allowlisted redirect URIs")
        now = time.time()
        with closing(self.store.connect()) as db, db:
            # Registration is open to the internet. Drop day-old clients that never
            # completed a grant, then refuse rather than grow without bound.
            db.execute(
                "DELETE FROM clients WHERE created < ? AND client_id NOT IN "
                "(SELECT client_id FROM grants)", (now - 86400,))
            if db.execute("SELECT COUNT(*) FROM clients").fetchone()[0] >= MAX_CLIENTS:
                raise RegistrationError("invalid_client_metadata", "client registration is full; try later")
            db.execute("INSERT INTO clients (client_id,info,created) VALUES (?,?,?)",
                       (client_info.client_id, client_info.model_dump_json(), now))
            self.store.audit(db, "client_registered", client_info.client_id)

    def _note_refused_registration(self, name: str | None, uris: list[str]) -> None:
        """Record who was refused, so an operator can tell a misconfigured client of
        their own from a stranger. The caller is unauthenticated: the text is cleaned
        and capped, a repeat within the hour is not recorded again, and only the
        newest MAX_REFUSALS rows are kept."""
        def clean(text: str, limit: int) -> str:
            return "".join(c if c.isascii() and c.isprintable() else "?" for c in text)[:limit]
        shown = " ".join(clean(u, 120) for u in uris[:3]) or "(none)"
        if len(uris) > 3:
            shown += f" (+{len(uris) - 3} more)"
        detail = f"name={clean(name or '', 60) or '(none)'} redirect_uris={shown}"
        now = time.time()
        with closing(self.store.connect()) as db, db:
            if db.execute(
                    "SELECT 1 FROM audit WHERE event='registration_refused' AND detail=? AND at>?",
                    (detail, now - 3600)).fetchone():
                return
            self.store.audit(db, "registration_refused", detail)
            db.execute(
                "DELETE FROM audit WHERE event='registration_refused' AND id NOT IN "
                "(SELECT id FROM audit WHERE event='registration_refused' "
                "ORDER BY id DESC LIMIT ?)", (MAX_REFUSALS,))

    # -- authorize -> consent --------------------------------------------------------
    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        if params.resource and params.resource.rstrip("/") != self.resource_url:
            raise AuthorizeError("invalid_target", "unknown resource")
        txn = secrets.token_urlsafe(32)
        now = time.time()
        with closing(self.store.connect()) as db, db:
            self.store._purge(db, now)
            db.execute("INSERT INTO pending (hash,client_id,params,expires) VALUES (?,?,?,?)",
                       (digest(txn), client.client_id, params.model_dump_json(), now + PENDING_TTL))
        return f"{self.public_url}{self.consent_path}?txn={txn}"

    def pending(self, txn: str) -> dict | None:
        """The parked authorization request for a consent transaction, if still valid."""
        if not txn:
            return None
        with closing(self.store.connect()) as db:
            row = db.execute(
                "SELECT p.client_id,p.params,p.attempts,c.info FROM pending p "
                "JOIN clients c ON c.client_id=p.client_id WHERE p.hash=? AND p.expires>?",
                (digest(txn), time.time())).fetchone()
        if not row or row["attempts"] >= MAX_CONSENT_ATTEMPTS:
            return None
        client = OAuthClientInformationFull.model_validate_json(row["info"])
        params = AuthorizationParams.model_validate_json(row["params"])
        return {"client": client, "params": params, "attempts": row["attempts"]}

    def failed_attempt(self, txn: str) -> None:
        with closing(self.store.connect()) as db, db:
            db.execute("UPDATE pending SET attempts=attempts+1 WHERE hash=?", (digest(txn),))
            self.store.audit(db, "consent_failed")

    def recent_failures(self, window: float = 900) -> int:
        with closing(self.store.connect()) as db:
            return db.execute("SELECT COUNT(*) FROM audit WHERE event='consent_failed' AND at>?",
                              (time.time() - window,)).fetchone()[0]

    def deny(self, txn: str) -> str | None:
        """Cancel a consent transaction; returns the client redirect carrying the error."""
        request = self.pending(txn)
        with closing(self.store.connect()) as db, db:
            db.execute("DELETE FROM pending WHERE hash=?", (digest(txn),))
        if not request:
            return None
        params = request["params"]
        return construct_redirect_uri(str(params.redirect_uri), error="access_denied", state=params.state)

    def approve(self, txn: str, profile_name: str, approved_by: str) -> str | None:
        """Create the grant and a one-time code; returns the client redirect URL."""
        request = self.pending(txn)
        profile = self.profiles.get(profile_name)
        if not request or not profile:
            return None
        client, params = request["client"], request["params"]
        code = secrets.token_urlsafe(32)
        grant_id = "grant_" + uuid.uuid4().hex[:16]
        now = time.time()
        data = HearthAuthorizationCode(
            code="", scopes=params.scopes or [SCOPE], expires_at=now + CODE_TTL,
            client_id=client.client_id, code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            resource=self.resource_url, subject=profile.principal, grant_id=grant_id)
        with closing(self.store.connect()) as db, db:
            if db.execute("DELETE FROM pending WHERE hash=?", (digest(txn),)).rowcount != 1:
                return None
            db.execute(
                "INSERT INTO grants (grant_id,client_id,client_name,profile,principal,approved_by,created) "
                "VALUES (?,?,?,?,?,?,?)",
                (grant_id, client.client_id, client.client_name or "", profile.name,
                 profile.principal, approved_by, now))
            db.execute("INSERT INTO codes (hash,grant_id,client_id,data,expires) VALUES (?,?,?,?,?)",
                       (digest(code), grant_id, client.client_id, data.model_dump_json(), now + CODE_TTL))
            self.store.audit(db, "grant_approved", f"{grant_id} {profile.name} by {approved_by}")
        return construct_redirect_uri(str(params.redirect_uri), code=code, state=params.state)

    # -- token endpoint --------------------------------------------------------------
    async def load_authorization_code(self, client, authorization_code: str):
        with closing(self.store.connect()) as db:
            row = db.execute("SELECT data FROM codes WHERE hash=? AND client_id=? AND expires>?",
                             (digest(authorization_code), client.client_id, time.time())).fetchone()
        if not row:
            return None
        return HearthAuthorizationCode.model_validate(
            {**json.loads(row["data"]), "code": authorization_code})

    def _issue(self, db, grant_id: str, client_id: str, scopes: list[str]) -> OAuthToken:
        access, refresh = "hmo_" + secrets.token_urlsafe(32), "hmr_" + secrets.token_urlsafe(32)
        now = time.time()
        db.execute("INSERT INTO access_tokens (hash,grant_id,client_id,expires) VALUES (?,?,?,?)",
                   (digest(access), grant_id, client_id, now + ACCESS_TTL))
        db.execute("INSERT INTO refresh_tokens (hash,grant_id,client_id,expires) VALUES (?,?,?,?)",
                   (digest(refresh), grant_id, client_id, now + REFRESH_TTL))
        return OAuthToken(access_token=access, expires_in=ACCESS_TTL,
                          scope=" ".join(scopes), refresh_token=refresh)

    async def exchange_authorization_code(self, client, authorization_code) -> OAuthToken:
        with closing(self.store.connect()) as db, db:
            # Single use: whoever deletes the row gets the tokens.
            if db.execute("DELETE FROM codes WHERE hash=?", (digest(authorization_code.code),)).rowcount != 1:
                raise TokenError("invalid_grant", "authorization code already used")
            if not self._grant_live(db, authorization_code.grant_id):
                raise TokenError("invalid_grant", "grant revoked")
            return self._issue(db, authorization_code.grant_id, client.client_id, authorization_code.scopes)

    async def load_refresh_token(self, client, refresh_token: str):
        with closing(self.store.connect()) as db:
            row = db.execute(
                "SELECT grant_id,expires FROM refresh_tokens WHERE hash=? AND client_id=? AND expires>?",
                (digest(refresh_token), client.client_id, time.time())).fetchone()
            if not row or not self._grant_live(db, row["grant_id"]):
                return None
        return HearthRefreshToken(token=refresh_token, client_id=client.client_id, scopes=[SCOPE],
                                  expires_at=int(row["expires"]), resource=self.resource_url,
                                  grant_id=row["grant_id"])

    async def exchange_refresh_token(self, client, refresh_token, scopes: list[str]) -> OAuthToken:
        with closing(self.store.connect()) as db, db:
            if db.execute("DELETE FROM refresh_tokens WHERE hash=?", (digest(refresh_token.token),)).rowcount != 1:
                raise TokenError("invalid_grant", "refresh token already used")
            if not self._grant_live(db, refresh_token.grant_id):
                raise TokenError("invalid_grant", "grant revoked")
            # Rotation: one live access/refresh pair per grant.
            db.execute("DELETE FROM access_tokens WHERE grant_id=?", (refresh_token.grant_id,))
            db.execute("DELETE FROM refresh_tokens WHERE grant_id=?", (refresh_token.grant_id,))
            return self._issue(db, refresh_token.grant_id, client.client_id, scopes or refresh_token.scopes)

    async def load_access_token(self, token: str):
        found = self.verify(token)
        if not found:
            return None
        return HearthAccessToken(token=token, client_id=found["client_id"], scopes=[SCOPE],
                                 expires_at=int(found["expires"]), resource=self.resource_url,
                                 subject=found["profile"].principal, grant_id=found["profile"].grant_id)

    async def revoke_token(self, token) -> None:
        self.revoke_grant(getattr(token, "grant_id", ""))

    async def exchange_identity_assertion(self, client, params) -> OAuthToken:
        raise TokenError("unsupported_grant_type", "the JWT bearer grant is not supported")

    # -- resource-server side --------------------------------------------------------
    @staticmethod
    def _grant_live(db, grant_id: str) -> bool:
        row = db.execute("SELECT revoked FROM grants WHERE grant_id=?", (grant_id,)).fetchone()
        return bool(row) and row["revoked"] is None

    def verify(self, token: str) -> dict | None:
        """Resolve an access token to its live grant and current profile, or None.

        The profile is re-read on every request, so narrowing oauth-profiles.json or
        removing a profile takes effect on tokens that were already issued.
        """
        if not token or not token.startswith("hmo_"):
            return None
        now = time.time()
        with closing(self.store.connect()) as db:
            row = db.execute(
                "SELECT t.grant_id,t.client_id,t.expires,g.profile,g.principal,g.revoked,g.last_used "
                "FROM access_tokens t JOIN grants g ON g.grant_id=t.grant_id "
                "WHERE t.hash=? AND t.expires>?", (digest(token), now)).fetchone()
            if not row or row["revoked"] is not None:
                return None
            profile = self.profiles.get(row["profile"], row["grant_id"])
            if not profile or profile.principal != row["principal"]:
                return None
            if (row["last_used"] or 0) < now - 60:
                with db:
                    db.execute("UPDATE grants SET last_used=? WHERE grant_id=?", (now, row["grant_id"]))
        return {"profile": profile, "client_id": row["client_id"], "expires": row["expires"]}

    def list_grants(self) -> list[dict]:
        with closing(self.store.connect()) as db:
            rows = db.execute(
                "SELECT grant_id,client_id,client_name,profile,principal,approved_by,created,"
                "last_used,revoked FROM grants ORDER BY created DESC").fetchall()
        return [dict(row) for row in rows]

    def revoke_grant(self, grant_id: str) -> bool:
        if not grant_id:
            return False
        with closing(self.store.connect()) as db, db:
            changed = db.execute("UPDATE grants SET revoked=? WHERE grant_id=? AND revoked IS NULL",
                                 (time.time(), grant_id)).rowcount == 1
            for table in ("codes", "access_tokens", "refresh_tokens"):
                db.execute(f"DELETE FROM {table} WHERE grant_id=?", (grant_id,))
            if changed:
                self.store.audit(db, "grant_revoked", grant_id)
        return changed


def public_url_from_env() -> str:
    """HEARTH_MEMORY_PUBLIC_URL enables OAuth; it must be an https origin with no path."""
    url = os.environ.get("HEARTH_MEMORY_PUBLIC_URL", "").strip().rstrip("/")
    if not url:
        return ""
    local = url.startswith(("http://localhost", "http://127.0.0.1"))
    if not (url.startswith("https://") or local) or "/" in url.split("://", 1)[1]:
        raise ValueError("HEARTH_MEMORY_PUBLIC_URL must be an https origin such as https://memory.example.org")
    return url


def redirect_uris_from_env() -> set[str]:
    raw = os.environ.get(
        "HEARTH_OAUTH_REDIRECT_URIS",
        "https://claude.ai/api/mcp/auth_callback,https://claude.com/api/mcp/auth_callback")
    return {u.strip() for u in raw.split(",") if u.strip()}
