"""Signing in to a service at an address, as the Model Context Protocol asks: OAuth with PKCE.

The service says who signs you in, Jarvis registers itself there, you agree in your own browser, and the answer
comes back to this Mac. Services that will not register a new program take a key instead."""

import base64
import hashlib
import json
import re
import secrets
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

LOCAL = {"127.0.0.1", "localhost"}
LARGEST = 1 << 20
WAIT = 15
HELLO = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "Jarvis", "version": "1"}}}


class SignInError(Exception):
    pass


def safe(url):
    """An address Jarvis will send anything to: encrypted, or on this Mac."""
    parts = urlsplit(str(url))
    if parts.scheme == "https" and parts.hostname:
        return url
    if parts.scheme == "http" and parts.hostname in LOCAL:
        return url
    raise SignInError(f"{url} is not an encrypted address.")


def fetch(url, data=None, headers=None):
    """(status, headers, body) of one request."""
    request = Request(safe(url), data=data, headers={"User-Agent": "Jarvis", **(headers or {})})
    try:
        with urlopen(request, timeout=WAIT) as answer:
            safe(answer.geturl())
            # A server that answers with a stream keeps it open: its headers are all that is needed here.
            body = b"" if "event-stream" in str(answer.headers.get("Content-Type")) else answer.read(LARGEST)
            return answer.status, answer.headers, body
    except HTTPError as error:
        return error.code, error.headers, error.read(LARGEST)
    except (URLError, OSError, ValueError) as error:
        raise SignInError(f"{urlsplit(url).hostname} did not answer: {getattr(error, 'reason', error)}") from error


def document(url):
    try:
        status, _, body = fetch(url, headers={"Accept": "application/json"})
        found = json.loads(body) if status == 200 else None
    except (SignInError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def well_known(address, name):
    """Where RFC 8414 puts a description: before the address's path, and failing that at its root."""
    parts = urlsplit(address)
    root, path = f"{parts.scheme}://{parts.netloc}", parts.path.rstrip("/")
    return [f"{root}/.well-known/{name}{path}", *([f"{root}/.well-known/{name}"] if path else [])]


def discover(url, challenge=""):
    """How to sign in to the server at ``url``, or None when it does not say."""
    named = re.search(r'resource_metadata="([^"]+)"', challenge or "")
    places = [named[1]] if named else []
    resource = next((found for found in map(document, places + well_known(url, "oauth-protected-resource")) if found), {})
    servers = resource.get("authorization_servers")
    issuer = str(servers[0]) if isinstance(servers, list) and servers else url
    for place in (well_known(issuer, "oauth-authorization-server") + well_known(issuer, "openid-configuration")
                  + [issuer.rstrip("/") + "/.well-known/openid-configuration"]):
        found = document(place)
        if found and found.get("authorization_endpoint") and found.get("token_endpoint"):
            scopes = resource.get("scopes_supported")
            return {**found, "resource": resource.get("resource") or url,
                    "scope": " ".join(scopes) if isinstance(scopes, list) else ""}
    return None


def probe(url):
    """What a server wants before it lets anyone in: "open", "signin" or "key"."""
    status, headers, _ = fetch(url, json.dumps(HELLO).encode(),
                               {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
    if 200 <= status < 300:
        return "open"
    found = discover(url, headers.get("WWW-Authenticate") or "")
    return "signin" if found and found.get("registration_endpoint") else "key"


def begin(url, redirect):
    """(the page to sign in on, what is needed to finish)."""
    found = discover(url)
    if not found or not found.get("registration_endpoint"):
        raise SignInError("It does not take a new program signing in. Give it a key instead.")
    status, _, body = fetch(found["registration_endpoint"], json.dumps({
        "client_name": "Jarvis", "redirect_uris": [redirect], "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"], "token_endpoint_auth_method": "none"}).encode(),
        {"Content-Type": "application/json", "Accept": "application/json"})
    try:
        client = json.loads(body)
        identity = client["client_id"]
    except (ValueError, KeyError, TypeError) as error:
        raise SignInError(f"It would not register Jarvis ({status}).") from error
    verifier, state = secrets.token_urlsafe(48), secrets.token_urlsafe(24)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    query = {"response_type": "code", "client_id": identity, "redirect_uri": redirect, "state": state,
             "code_challenge": challenge, "code_challenge_method": "S256", "resource": found["resource"]}
    if found["scope"]:
        query["scope"] = found["scope"]
    address = safe(found["authorization_endpoint"])
    return (f"{address}{'&' if '?' in address else '?'}{urlencode(query)}",
            {"state": state, "verifier": verifier, "redirect": redirect, "url": url, "resource": found["resource"],
             "client_id": identity, "client_secret": client.get("client_secret", ""),
             "token_endpoint": safe(found["token_endpoint"])})


def token(record, grant):
    if record.get("client_secret"):
        grant["client_secret"] = record["client_secret"]
    status, _, body = fetch(record["token_endpoint"], urlencode(
        {**grant, "client_id": record["client_id"], "resource": record["resource"]}).encode(),
        {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    try:
        found = json.loads(body)
        access = found["access_token"]
    except (ValueError, KeyError, TypeError) as error:
        raise SignInError(f"Signing in did not go through ({status}).") from error
    kept = {name: record.get(name, "") for name in ("url", "resource", "client_id", "client_secret", "token_endpoint")}
    lasts = found.get("expires_in")
    return {**kept, "access_token": access,
            "refresh_token": found.get("refresh_token") or record.get("refresh_token", ""),
            "expires_at": time.time() + float(lasts) if isinstance(lasts, (int, float)) else 1e12}


def finish(pending, code):
    """What is kept for the server, traded for the code the sign-in page sent back."""
    return token(pending, {"grant_type": "authorization_code", "code": code, "redirect_uri": pending["redirect"],
                           "code_verifier": pending["verifier"]})


def refresh(record):
    return token(record, {"grant_type": "refresh_token", "refresh_token": record["refresh_token"]})
