#!/usr/bin/env python3
"""Watch the signed-in Rivian account page for a tile and tell ntfy.

The "Your journey" tiles on https://rivian.com/account are rendered on Rivian's
server, so this fetches the page over plain HTTP and reads the headings; no
browser is involved. The session comes from the same GraphQL gateway the Rivian
app signs in through (password plus a locally generated authenticator code),
whose `u-sess` token the website accepts as its session cookie.

Standard library only. Configuration is by environment variable (see
.env.example). Run with no arguments to check on a loop, or with one of:

  --once         one check, then exit (non-zero if the check failed)
  --dry-run      with --once: print notifications instead of sending them
  --test-notify  send a test notification and exit
  --healthy      exit 0 if the loop has completed a check recently
"""
import base64
import hashlib
import hmac
import html
import json
import os
import random
import re
import struct
import sys
import time
import urllib.error
import urllib.request
import uuid

GATEWAY = "https://rivian.com/api/gql/gateway/graphql"
ACCOUNT_URL = "https://rivian.com/account"
SECTION = "Your journey"

STATE_DIR = os.environ.get("STATE_DIR", "/state")
STATE_FILE = os.path.join(STATE_DIR, "state.json")
INTERVAL = float(os.environ.get("CHECK_INTERVAL_HOURS", "3")) * 3600
JITTER = 600  # seconds either side of the interval
PATTERN = os.environ.get("WATCH_PATTERN", "Autonomy Early Access")
FAILURES_BEFORE_ALERT = 3
REMIND_EVERY = 24 * 3600  # while the watched tile stays on the page
MIN_SIGN_IN_GAP = 30 * 60  # never sign in more often than this, even across restarts

APP_HEADERS = {
    "User-Agent": "RivianApp/707 CFNetwork/1237 Darwin/20.4.0",
    "Accept": "application/json",
    "Content-Type": "application/json",
    "Apollographql-Client-Name": "com.rivian.ios.consumer-apollo-ios",
    "dc-cid": f"m-ios-{uuid.uuid4()}",
}
WEB_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0",
    "Accept": "text/html",
    "Accept-Language": "en-US,en;q=0.9",
}


class CheckFailed(Exception):
    """A check could not be completed; the message is safe to log and notify."""


def log(message):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), message, flush=True)


def setting(name):
    value = os.environ.get(name, "")
    if not value:
        raise CheckFailed(f"{name} is not set")
    return value


# --- state -----------------------------------------------------------------

def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {}


def save_state(state):
    temporary = STATE_FILE + ".tmp"
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(state, handle)
    os.replace(temporary, STATE_FILE)


# --- notifications ---------------------------------------------------------

def notify(title, message, priority=3, tags="", dry_run=False):
    """Publish to ntfy. Titles go in a header, so keep them ASCII."""
    if dry_run:
        log(f"[dry run] ntfy priority={priority} title={title!r}: {message}")
        return True
    try:
        url = f"{setting('NTFY_URL').rstrip('/')}/{os.environ.get('NTFY_TOPIC', 'rivian')}"
        headers = {
            "Authorization": f"Bearer {setting('NTFY_TOKEN')}",
            # Cloudflare answers urllib's default User-Agent with 403 (error 1010)
            "User-Agent": "pagewatch/1.0",
            "Title": title,
            "Priority": str(priority),
            "Click": ACCOUNT_URL,
        }
        if tags:
            headers["Tags"] = tags
        request = urllib.request.Request(url, message.encode("utf-8"), headers)
        with urllib.request.urlopen(request, timeout=20):
            return True
    except (CheckFailed, urllib.error.URLError, OSError) as error:
        log(f"ntfy publish failed: {error}")
        return False


# --- Rivian sign-in --------------------------------------------------------

def totp(secret, digits=6, step=30):
    """RFC 6238 code; waits for the next window if this one is about to end."""
    if step - (time.time() % step) < 4:
        time.sleep(5)
    cleaned = secret.replace(" ", "").replace("-", "").upper()
    key = base64.b32decode(cleaned + "=" * (-len(cleaned) % 8))
    digest = hmac.new(key, struct.pack(">Q", int(time.time() // step)), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10 ** digits).zfill(digits)


def gateway(operation, query, variables=None, tokens=None):
    headers = dict(APP_HEADERS)
    for header, key in (("Csrf-Token", "csrf"), ("A-Sess", "app"), ("U-Sess", "user")):
        if tokens and tokens.get(key):
            headers[header] = tokens[key]
    body = json.dumps({"operationName": operation, "query": query, "variables": variables}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(GATEWAY, body, headers), timeout=30) as response:
            payload = json.loads(response.read())
    except urllib.error.HTTPError as error:
        try:
            payload = json.loads(error.read() or b"{}")
        except ValueError:
            raise CheckFailed(f"gateway returned HTTP {error.code}") from error
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise CheckFailed(f"gateway unreachable: {error}") from error
    codes = [e.get("extensions", {}).get("code") or e.get("message") for e in payload.get("errors") or []]
    return payload.get("data") or {}, codes


def sign_in(state):
    """One sign-in attempt. Never retried within a check, to avoid a lockout."""
    waited = time.time() - state.get("last_sign_in_attempt", 0)
    if waited < MIN_SIGN_IN_GAP:
        raise CheckFailed(f"last sign-in attempt was {int(waited / 60)} min ago; waiting before another")
    email, password, secret = setting("RIVIAN_EMAIL"), setting("RIVIAN_PASSWORD"), setting("RIVIAN_TOTP_SECRET")
    state["last_sign_in_attempt"] = time.time()
    state.pop("tokens", None)
    save_state(state)

    tokens = {}
    data, _ = gateway("CreateCSRFToken", "mutation CreateCSRFToken { createCsrfToken { __typename csrfToken appSessionToken } }")
    created = data.get("createCsrfToken") or {}
    tokens["csrf"], tokens["app"] = created.get("csrfToken", ""), created.get("appSessionToken", "")

    data, codes = gateway(
        "Login",
        "mutation Login($email: String!, $password: String!) { login(email: $email, password: $password) { __typename "
        "... on MobileLoginResponse { userSessionToken } "
        "... on MobileMFALoginResponse { otpToken } } }",
        {"email": email, "password": password}, tokens)
    login = data.get("login") or {}
    if not login:
        raise CheckFailed(f"sign-in refused at the password step: {codes}")

    session = login.get("userSessionToken")
    if not session:
        variables = {"email": email, "otpCode": totp(secret), "otpToken": login.get("otpToken", "")}
        for field in ("loginWithOTP", "loginWithOTPV2"):
            data, codes = gateway(
                "LoginWithOTP",
                "mutation LoginWithOTP($email: String!, $otpCode: String!, $otpToken: String!) { "
                f"{field}(email: $email, otpCode: $otpCode, otpToken: $otpToken) {{ __typename "
                "... on MobileLoginResponse { userSessionToken } } }",
                variables, tokens)
            if codes and all(code == "GRAPHQL_VALIDATION_FAILED" for code in codes):
                continue  # the server rejected the query itself, so the code was not used up
            break
        session = (data.get(field) or {}).get("userSessionToken")
        if not session:
            raise CheckFailed(f"sign-in refused at the authenticator-code step: {codes}")

    tokens["user"] = session
    state["tokens"] = tokens
    save_state(state)
    log("signed in to Rivian")


# --- the page --------------------------------------------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch_account(tokens):
    cookie = "; ".join(f"{name}={tokens[key]}" for name, key in (("u-sess", "user"), ("a-sess", "app")) if tokens.get(key))
    request = urllib.request.Request(ACCOUNT_URL, headers={**WEB_HEADERS, "Cookie": cookie})
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=60) as response:
            return response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        if error.code in (301, 302, 303, 307, 308, 401, 403):
            return ""  # treated as signed out
        raise CheckFailed(f"account page returned HTTP {error.code}") from error
    except (urllib.error.URLError, OSError) as error:
        raise CheckFailed(f"account page unreachable: {error}") from error


def _text(fragment):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def parse(page):
    """Return (tiles under "Your journey", all visible text), or None if signed out.

    Scripts are dropped first: the page ships every translation string to every
    visitor inside them, including the text of tiles that are not shown.
    """
    body = re.sub(r"<(script|style)\b.*?</\1>", " ", page, flags=re.S | re.I)
    tiles, in_section, seen_section = [], False, False
    for match in re.finditer(r"<(h[1-6])\b[^>]*>(.*?)</\1>", body, flags=re.S | re.I):
        level, text = match.group(1).lower(), _text(match.group(2))
        if level == "h2":
            in_section = text == SECTION
            seen_section = seen_section or in_section
        elif in_section and level == "h3" and text:
            tiles.append(text)
    if not seen_section:
        return None
    return tiles, _text(body)


# --- one check -------------------------------------------------------------

def check(state, dry_run=False):
    if not state.get("tokens", {}).get("user"):
        sign_in(state)
    parsed = parse(fetch_account(state["tokens"]))
    if parsed is None:
        log("session not accepted; signing in again")
        sign_in(state)
        parsed = parse(fetch_account(state["tokens"]))
        if parsed is None:
            raise CheckFailed(f'signed in, but the page has no "{SECTION}" section (layout change?)')
    tiles, text = parsed
    if not tiles:
        raise CheckFailed(f'"{SECTION}" has no tiles (layout change?)')

    now = time.time()
    found = re.search(re.escape(PATTERN), text, flags=re.I) is not None
    matching = [t for t in tiles if PATTERN.lower() in t.lower()]
    previous = state.get("tiles")
    log(f"ok: {len(tiles)} tiles, pattern {'FOUND' if found else 'not present'}")

    if found and (not state.get("found") or now - state.get("last_found_alert", 0) >= REMIND_EVERY):
        reminder = "Still there. " if state.get("found") else ""
        where = f'Tile: "{matching[0]}".' if matching else "It is on the page, outside the tile headings."
        if notify("Rivian: Autonomy Early Access is live", f"{reminder}{where} Open rivian.com/account to sign up.",
                  priority=5, tags="rotating_light", dry_run=dry_run):
            state["last_found_alert"] = now
    elif state.get("found") and not found:
        notify("Rivian: watched tile is gone", f'"{PATTERN}" is no longer on the account page.', dry_run=dry_run)
    state["found"] = found

    if previous is None:
        notify("pagewatch: watching your Rivian account",
               f'Checking every {INTERVAL / 3600:g} h for "{PATTERN}". Tiles now: ' + ", ".join(tiles) + ".",
               priority=2, tags="eyes", dry_run=dry_run)
    elif set(previous) != set(tiles):
        # the watched tile has its own, louder notification above
        added = sorted(t for t in set(tiles) - set(previous) if t not in matching)
        removed = sorted(t for t in set(previous) - set(tiles) if PATTERN.lower() not in t.lower())
        changes = [f"Added: {', '.join(added)}."] if added else []
        changes += [f"Removed: {', '.join(removed)}."] if removed else []
        if changes:
            notify("Rivian: account tiles changed", " ".join(changes), tags="card_index_dividers", dry_run=dry_run)
    state["tiles"] = tiles

    if not found and previous is not None:
        # a quiet heartbeat, so silence means the watcher has stopped rather than "nothing yet"
        notify("pagewatch: not there yet",
               f'"{PATTERN}" is not on the account page. Tiles: ' + ", ".join(tiles)
               + f". Next check in about {INTERVAL / 3600:g} h.",
               priority=2, tags="hourglass_flowing_sand", dry_run=dry_run)


def run_check(state, dry_run=False):
    """One check with failure accounting. Returns True when the check worked."""
    try:
        check(state, dry_run)
    except CheckFailed as error:
        state["failures"] = state.get("failures", 0) + 1
        log(f"check failed ({state['failures']} in a row): {error}")
        if state["failures"] == FAILURES_BEFORE_ALERT:
            notify("pagewatch: checks are failing",
                   f"{state['failures']} checks in a row have failed. Latest: {error}", priority=4, tags="warning", dry_run=dry_run)
        ok = False
    else:
        if state.get("failures", 0) >= FAILURES_BEFORE_ALERT:
            notify("pagewatch: checks recovered", "The account page is being read again.", priority=2,
                   tags="white_check_mark", dry_run=dry_run)
        state["failures"] = 0
        ok = True
    state["last_run"] = time.time()
    save_state(state)
    return ok


def main(arguments):
    if "--healthy" in arguments:
        return 0 if time.time() - load_state().get("last_run", 0) < INTERVAL + JITTER + 900 else 1
    if "--test-notify" in arguments:
        sent = notify("pagewatch: test notification", "If you can read this, pagewatch can reach ntfy.", tags="test_tube")
        return 0 if sent else 1
    state = load_state()
    if "--once" in arguments:
        return 0 if run_check(state, dry_run="--dry-run" in arguments) else 1
    log(f'watching {ACCOUNT_URL} for "{PATTERN}" every {INTERVAL / 3600:g} h')
    while True:
        try:
            run_check(state)
        except Exception as error:  # keep the loop alive; never restart into another sign-in
            log(f"unexpected error: {type(error).__name__}: {error}")
        time.sleep(max(60, INTERVAL + random.uniform(-JITTER, JITTER)))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
