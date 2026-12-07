#!/usr/bin/env python3
"""Probe whether a Sign in with ChatGPT token can read Codex subscription meters.

Run this before building a provider around OAuth, because OpenAI documents the
OSS sign-in flow for inference only. It answers one question: does the token
that flow issues authorise `chatgpt.com/backend-api/wham/usage`?

Usage (from the add-on terminal):

    python3 tools/probe_chatgpt_oauth.py start
    # open the printed URL, sign in, then copy the URL your browser lands on
    python3 tools/probe_chatgpt_oauth.py finish '<pasted callback URL>'

The redirect target must be a 127.0.0.1 loopback (OpenAI requires it), so the
browser will fail to load the page after consent — the address bar is the useful
part. Nothing is uploaded anywhere except to OpenAI's own endpoints.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

AUTHORIZE = "https://auth.openai.com/api/accounts/authorize"
TOKEN = "https://auth.openai.com/api/oauth/token"
USAGE = "https://chatgpt.com/backend-api/wham/usage"
REDIRECT = "http://127.0.0.1:1455/auth/callback"
SCOPE = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
RESOURCE = "https://api.openai.com/v1"
STATE_FILE = "/data/chatgpt-oauth-probe.json"


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def start() -> None:
    verifier = b64url(secrets.token_bytes(48))
    challenge = b64url(hashlib.sha256(verifier.encode()).digest())
    state = secrets.token_urlsafe(24)
    params = {
        "client_id": "dynamic_agent_client",
        "agent_name_hint": "LLM Subscription Limits",
        "ext_agent_host_id": str(uuid.uuid4()),
        "response_type": "code",
        "redirect_uri": REDIRECT,
        "scope": SCOPE,
        "resource": RESOURCE,
        "state": state,
        "nonce": secrets.token_urlsafe(16),
        "code_challenge_method": "S256",
        "code_challenge": challenge,
    }
    with open(STATE_FILE, "w", encoding="utf-8") as handle:
        os.chmod(STATE_FILE, 0o600)
        json.dump({"verifier": verifier, "state": state, "host_id": params["ext_agent_host_id"]}, handle)
    print("Open this URL and sign in:\n")
    print(f"{AUTHORIZE}?{urllib.parse.urlencode(params)}")
    print("\nThen run: python3 tools/probe_chatgpt_oauth.py finish '<url from the address bar>'")


def finish(callback: str) -> None:
    with open(STATE_FILE, encoding="utf-8") as handle:
        pending = json.load(handle)
    query = urllib.parse.parse_qs(urllib.parse.urlparse(callback).query)
    if query.get("error"):
        sys.exit(f"Authorization was declined: {query['error']}")
    if query.get("state", [""])[0] != pending["state"]:
        sys.exit("State mismatch — start a new attempt with 'start'.")
    code = query.get("code", [""])[0]
    if not code:
        sys.exit("No code in that URL.")
    client_id = query.get("client_id", ["dynamic_agent_client"])[0] or "dynamic_agent_client"

    form = urllib.parse.urlencode({
        "grant_type": "authorization_code",
        "client_id": client_id,
        "code": code,
        "code_verifier": pending["verifier"],
        "redirect_uri": REDIRECT,
        "resource": RESOURCE,
    }).encode()
    request = urllib.request.Request(TOKEN, data=form, method="POST", headers={
        "Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            tokens = json.load(response)
    except urllib.error.HTTPError as error:
        sys.exit(f"Token exchange failed: HTTP {error.code} {error.read().decode()[:300]}")

    access = tokens.get("access_token", "")
    claims = json.loads(base64.urlsafe_b64decode(access.split(".")[1] + "==")) if access else {}
    print("\nGranted scope:", tokens.get("scope"))
    print("Token audience:", claims.get("aud"))
    print("Issued client_id:", client_id)

    account = (claims.get("https://api.openai.com/auth") or {}).get("chatgpt_account_id") or ""
    headers = {"Authorization": f"Bearer {access}", "Accept": "application/json",
               "originator": "codex_cli_rs", "User-Agent": "llm-subscription-limits-probe/0.1"}
    if account:
        headers["chatgpt-account-id"] = account
    try:
        with urllib.request.urlopen(urllib.request.Request(USAGE, headers=headers), timeout=30) as response:
            body = json.load(response)
        rate = body.get("rate_limit") or {}
        print("\nRESULT: usage endpoint accepted this token.")
        print("plan:", body.get("plan_type"), "| allowed:", rate.get("allowed"),
              "| 5h:", (rate.get("primary_window") or {}).get("used_percent"),
              "| weekly:", (rate.get("secondary_window") or {}).get("used_percent"))
    except urllib.error.HTTPError as error:
        print(f"\nRESULT: usage endpoint rejected this token: HTTP {error.code}")
        print(error.read().decode()[:300])
    finally:
        os.remove(STATE_FILE)


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in {"start", "finish"}:
        sys.exit(__doc__)
    if sys.argv[1] == "start":
        start()
    else:
        if len(sys.argv) < 3:
            sys.exit("Pass the callback URL from the address bar.")
        finish(sys.argv[2])
