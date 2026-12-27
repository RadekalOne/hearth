"""Offline dispatcher with a required injected transport. No network defaults."""
import json, os, re


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON field")
    return result


SESSION_ID = re.compile(r"session_[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
OPAQUE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
SESSION_BASE = "https://claude.ai/code/"
MISSING = object()


def field_info(value):
    """Only fixed labels and lengths may leave the parser for untrusted fields."""
    if value is MISSING:
        return {"type": "missing", "valid": False}
    if not isinstance(value, str):
        kind = {type(None): "null", bool: "boolean", dict: "object", list: "array"}
        return {"type": kind.get(type(value), "number"), "valid": False}
    if not value:
        shape = "empty"
    elif value.startswith(SESSION_BASE):
        shape = "session_url"
    elif value.startswith("session_"):
        shape = "session_prefix"
    elif re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", value):
        shape = "uuid"
    elif re.fullmatch(r"[A-Za-z0-9_-]+", value):
        shape = "opaque"
    else:
        shape = "other"
    return {"type": "string", "length": len(value), "shape": shape,
            "outer_whitespace": value != value.strip(), "valid": False}


def valid_session(value):
    return (isinstance(value, str) and SESSION_ID.fullmatch(value) is not None
            and "sk-ant-" not in value.lower())


def opaque_candidate(value):
    # Never reinterpret a malformed prefixed ID or credential as an opaque ID.
    return (isinstance(value, str) and not value.startswith("session_")
            and OPAQUE_ID.fullmatch(value) is not None and "sk-ant-" not in value.lower())


def reject_constant(_):
    raise ValueError("non-JSON number")


def session_receipt(response, diagnostics=None):
    """Read only the documented routine fields. Never follow a returned URL."""
    if response.status != 200:
        return None, "unexpected_http_status"
    raw = response.read(16385)
    if len(raw) > 16384:
        return None, "oversize"
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_fields,
                          parse_constant=reject_constant)
    except (ValueError, RecursionError):
        return None, "invalid_json"
    if not isinstance(data, dict) or data.get("type", "routine_fire") != "routine_fire":
        return None, "unexpected_response"

    sid = data.get("claude_code_session_id", MISSING)
    url = data.get("claude_code_session_url", MISSING)
    linked = (url[len(SESSION_BASE):] if isinstance(url, str)
              and url.startswith(SESSION_BASE) else None)
    id_ok, url_ok = valid_session(sid), valid_session(linked)
    exact_match = isinstance(sid, str) and sid == linked
    opaque_match = exact_match and opaque_candidate(sid)
    if diagnostics is not None:
        diagnostics.update(id=dict(field_info(sid), valid=id_ok or opaque_match),
                           url=dict(field_info(url), valid=url_ok or opaque_match),
                           exact_match=exact_match)
        if isinstance(url, str):
            diagnostics["url"].update(has_query="?" in url, has_fragment="#" in url)
        if url_ok and isinstance(sid, str):
            diagnostics["id"]["matches_suffix"] = sid == linked.removeprefix("session_")

    # Compare the complete path segment without decoding, trimming or adding a prefix.
    if opaque_match:
        return sid, "opaque_matched"
    if opaque_candidate(linked):
        return None, "conflicting_ids" if isinstance(sid, str) and sid else "missing_matching_id"
    if url is not MISSING:
        if not url_ok:
            return None, "invalid_url"
        if sid is MISSING:
            return linked, "url_only"
        if exact_match:
            return linked, "matched"
        # A canonical URL must not override a different nonempty ID.
        if isinstance(sid, str) and sid:
            return None, "conflicting_ids"
        return linked, "url_fallback"
    if sid is MISSING:
        return None, "missing_session"
    return (sid, "id_only") if id_ok else (None, "invalid_id")


def fire(run, task, token, directory, *, connect):
    if not (re.fullmatch("[0-9a-f]{32}",run) and re.fullmatch("trig_[a-zA-Z0-9]+",task)
            and task == "trig_test" and re.fullmatch(r"sk-ant-[\w.-]{20,500}",token)):
        raise ValueError
    marker = directory/"dispatch-attempt.json"
    receipt = directory/"dispatch-receipt.json"
    if receipt.exists():
        raise FileExistsError("Prior dispatch receipt")
    with marker.open("x") as f:
        json.dump(dict(run=run,task=task),f)
        f.flush()
        os.fsync(f.fileno())
    # The exclusive attempt stays in place even if the response or receipt is lost.
    conn = None
    status = sid = None
    reason = "transport_error"
    diagnostics = {}
    try:
        conn = connect("dispatch.invalid",timeout=20)
        conn.request("POST",f"/v1/claude_code/routines/{task}/fire",json.dumps({"text":run}),
            {"Content-Type":"application/json","Authorization":"Bearer "+token,
             "anthropic-beta":"experimental-cc-routine-2026-04-01","anthropic-version":"2023-06-01"})
        r = conn.getresponse()
        status = r.status
        sid, reason = session_receipt(r, diagnostics)
        print("HTTP", status, reason, flush=True)
        return sid is not None
    finally:
        if conn is not None:
            conn.close()
        with receipt.open("x") as f:
            json.dump(dict(run=run, task=task, http_status=status,
                           session_id=sid, reason=reason, diagnostics=diagnostics), f)
            f.flush()
            os.fsync(f.fileno())
