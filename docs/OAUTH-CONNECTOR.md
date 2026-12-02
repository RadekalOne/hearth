# OAuth connector sign-in for Hearth Memory

Hosted MCP clients, such as a claude.ai custom connector (which is what Claude in Slack
uses), cannot send a fixed bearer token. They sign in with OAuth. This adds that sign-in
next to the existing tokens. Bearer tokens for Claude Code, Codex and scripts are unchanged.

An OAuth sign-in never gets the whole memory. It is bound to a **scope profile**: a list
of wings it may see and add to, and a list of tools it may call. Everything else is
refused by the server.

## Turning it on

OAuth is off until the memory service knows its public address:

```
HEARTH_MEMORY_PUBLIC_URL=https://hearth-memory.example.org
```

It must be an `https` origin with no path. `HEARTH_MEMORY_ADMIN_TOKEN` must also be set.
With the variable unset there are no OAuth routes and `/mcp` answers exactly as before.

`HEARTH_OAUTH_REDIRECT_URIS` is the allowlist of client callback addresses. It defaults to
Claude's (`https://claude.ai/api/mcp/auth_callback` and the `claude.com` equivalent). A
client asking to register any other callback is refused, so a stranger cannot register an
application that sends sign-in codes to their own site.

Each refusal is written to the `audit` table in `oauth.sqlite3` as `registration_refused`,
with the application name and the callbacks it asked for. Use it to tell one of your own
clients with a wrong or missing token (it falls back to OAuth and asks for a `localhost`
callback) from a stranger. A repeat within the hour is not recorded again and the newest
200 are kept.

## Connecting Claude

1. In Claude, add a custom connector with the URL `https://<your host>/mcp`. On a Team or
   Enterprise plan an Owner adds it for the organization first.
2. Click Connect. Claude opens the Hearth Memory consent page.
3. Check the application name and the access listed, sign in with your Matrix username and
   password (or the admin token), and choose Approve.
4. In Slack, message Claude and allow the connector when it asks. A new thread always
   works. An existing thread picked the connector up on the next message when this was
   first set up, so try that first.

Only the admin token or a human listed in `HEARTH_HUMAN_IDS` can approve. An agent token
cannot. Five wrong sign-ins lock that request; ten in fifteen minutes pause approvals.

Only approve a request you started yourself a moment ago. Anyone can open the first step of
a sign-in, so a consent page you did not ask for should be denied.

## What a scoped connection can do

The built-in profile is `climatecentral`:

| | |
|---|---|
| Acts as | `claude`, with writes labelled `surface: claude @ slack` |
| Wings | `climatecentral`, `climate-central`, `climatecentral-it`, `climatecentral-crf`, `onboarding-offboarding`, `hubspot-migration`, `crst-crf-migration`, `information-hygiene` |
| Tools | `memory_bootstrap`, `memory_search`, `memory_get`, `memory_get_many`, `memory_status`, `memory_add` |

The identity stays `claude` because AGENT-SPEC §1 allows one identity per agent brain; the
surface label says where a memory was written from.

Inside those limits:

- Search, including a search for an exact drawer id, only returns drawers in the allowed
  wings. Asking for another wing by name is an error.
- Fetching a drawer outside the wings answers the same as a drawer that does not exist.
- `memory_add` only writes to an allowed wing, and can only supersede a drawer it can see.
- `memory_status` and `memory_bootstrap` count and list the allowed wings only. Bootstrap
  returns no checkpoints, relay inbox or attention requests.
- Diaries, checkpoints, relays, the work board, coordination, journal, glossary, commons
  and retraction are not available. A tool added to Hearth later is refused until a
  profile lists it, and only the six tools above can be listed.
- The REST API (`/api/*`) refuses OAuth tokens. They work on `/mcp` only.

One known edge: `memory_get` on an allowed drawer still shows the ids in its supersession
chain, even if an older version lived in another wing. The ids cannot be read from here.

## Changing the profile

Create `oauth-profiles.json` in the data directory (`/data` in the container):

```json
{
  "default_profile": "climatecentral",
  "profiles": {
    "climatecentral": {
      "label": "Climate Central (Claude in Slack)",
      "principal": "claude",
      "surface": "claude @ slack",
      "wings": ["climatecentral", "climate-central"],
      "tools": ["memory_bootstrap", "memory_search", "memory_get", "memory_get_many", "memory_status", "memory_add"]
    }
  }
}
```

The file is re-read when it changes, with no restart, and applies to sign-ins that already
exist. Remove `memory_add` from `tools` for a read-only connection. `principal` must be an
agent that has a memory token. If the file cannot be parsed, no profile is usable and
scoped connections stop working until it is fixed.

## Seeing and ending connections

```
curl -H "Authorization: Bearer $HEARTH_MEMORY_ADMIN_TOKEN" https://<host>/api/oauth/grants
curl -X DELETE -H "Authorization: Bearer $HEARTH_MEMORY_ADMIN_TOKEN" https://<host>/api/oauth/grants/<grant_id>
```

Revoking a grant ends access at once. Do not rely on removing the connector in Claude to
end access; revoke the grant here as well.

## How it is stored

State lives in `oauth.sqlite3` in the data directory, so it is covered by the existing
backup procedure. Access tokens (one hour), refresh tokens (thirty days, replaced on every
use), sign-in codes and consent requests are stored as SHA-256 hashes. Client secrets
issued at registration are stored as issued; on their own they grant nothing.
