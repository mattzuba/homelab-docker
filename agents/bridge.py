#!/usr/bin/env python3
"""Keep Forgejo copies of GitHub repos current, and publish Forgejo PRs as GitHub PRs.

Forgejo's default branch is only ever fast-forwarded from GitHub, and never pushed to it. Other
branches go to GitHub when their PR is promoted. No push is ever forced. Once the GitHub PR has
merged, its branch is deleted on both sides: on GitHub only if the bridge created it there, in
Forgejo unless it is protected. This is the only part of the workflow that holds GitHub tokens.

Each pass also handles the promote/* labels: promote/ready and promote/draft publish a Forgejo PR
when a user in PROMOTE_USERS added them, and promote/open is closed out when its GitHub PR ends.

Standard library plus git. Configuration is by environment variable (see .env.example). Run
with no arguments to sync on a loop, or with one of:

  --once                    one pass over every repo, then exit (non-zero if one failed)
  --healthy                 exit 0 if the loop has finished a sync recently
  --test-notify             send a test notification and exit
  promote ORG/REPO NUMBER   open a GitHub PR for that Forgejo PR (--draft, --dry-run,
                            --no-checks-ok; see promote --help)
"""
import argparse
import base64
import datetime
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

STATE_DIR = os.environ.get("STATE_DIR", "/state")
STATE_FILE = os.path.join(STATE_DIR, "state.json")
HEARTBEAT_FILE = os.path.join(STATE_DIR, "last-sync")
INTERVAL = float(os.environ.get("SYNC_INTERVAL_MINUTES") or "5") * 60
GITHUB_API = os.environ.get("GITHUB_API_URL") or "https://api.github.com"
GITHUB_URL = os.environ.get("GITHUB_URL") or "https://github.com"
USER_AGENT = "homelab-agents-bridge"  # Cloudflare refuses urllib's default
FAILURES_BEFORE_ALERT = 3  # for errors that may pass on their own
TOKEN_WARNING_DAYS = 14
GIT_TIMEOUT = 1800
AGENT = "claude-bot"
FOOTER = "This change was written by an AI agent and reviewed by a person before it was opened."
PROMOTE_USERS = {name.lower() for name in re.split(r"[\s,]+", os.environ.get("PROMOTE_USERS", ""))
                 if name}

# GitHub closes issues for these words in a PR body or a commit message. The numbers here are
# Forgejo's, so on GitHub they would close unrelated issues.
CLOSING = r"(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)"
ISSUE_REF = r"(?:[\w.-]+/[\w.-]+#\d+|#\d+|GH-\d+|https?://\S+/issues/\d+)"
CLOSING_REF = re.compile(rf"\b{CLOSING}\b:?\s+{ISSUE_REF}", re.I)


class BridgeError(Exception):
    """Something failed that may work next time. The message is safe to log and notify."""


class Refused(BridgeError):
    """Something a person has to look at; waiting will not fix it."""


class Waiting(BridgeError):
    """Nothing is wrong, but it cannot happen yet."""


def log(message):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), message, flush=True)


def setting(name):
    value = os.environ.get(name, "")
    if not value:
        raise Refused(f"{name} is not set")
    return value


# --- HTTP ------------------------------------------------------------------

def request_json(url, token, method="GET", body=None, scheme="token", missing_ok=False):
    """Return (parsed JSON or None, response headers)."""
    request = urllib.request.Request(
        url, method=method, data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"{scheme} {token}", "User-Agent": USER_AGENT,
                 "Accept": "application/json", "Content-Type": "application/json"})
    where = f"{method} {urllib.parse.urlsplit(url).netloc}{urllib.parse.urlsplit(url).path}"
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = response.read()
            return (json.loads(data) if data else None), response.headers
    except urllib.error.HTTPError as error:
        if error.code == 404 and missing_ok:
            return None, error.headers
        try:
            detail = json.loads(error.read())
            detail = f"{detail.get('message', '')} {detail.get('errors') or ''}".strip()
        except (ValueError, AttributeError):
            detail = ""
        raise BridgeError(f"{where}: HTTP {error.code} {detail}".strip()) from None
    except (OSError, ValueError) as error:
        raise BridgeError(f"{where}: {error}") from None


def forgejo(path, method="GET", body=None, missing_ok=False):
    url = setting("FORGEJO_URL").rstrip("/") + "/api/v1" + path
    return request_json(url, setting("FORGEJO_TOKEN"), method, body, missing_ok=missing_ok)[0]


def forgejo_pages(path):
    found, page = [], 1
    while True:
        batch = forgejo(f"{path}{'&' if '?' in path else '?'}limit=50&page={page}")
        if not batch:
            return found
        found += batch
        page += 1


# --- accounts: one Forgejo org per GitHub account --------------------------

class Account:
    def __init__(self, prefix):
        self.name = prefix.lower()
        self.org = setting(f"{prefix}_FORGEJO_ORG")
        self.owner = setting(f"{prefix}_GITHUB_OWNER")
        self.token = setting(f"{prefix}_GITHUB_TOKEN")
        self.expires = None

    def github(self, path, method="GET", body=None, missing_ok=False):
        data, headers = request_json(
            GITHUB_API + path, self.token, method, body, "Bearer", missing_ok)
        self.expires = headers.get("github-authentication-token-expiration") or self.expires
        return data


def accounts():
    found = [Account(prefix) for prefix in ("PERSONAL", "COMPANY")
             if os.environ.get(f"{prefix}_GITHUB_TOKEN")]
    if not found:
        raise Refused("no GitHub account is configured")
    if len({account.org.lower() for account in found}) != len(found):
        raise Refused("two GitHub accounts use the same Forgejo org")
    return found


# --- git -------------------------------------------------------------------

class Repo:
    """A bare clone that both sides are fetched into."""

    def __init__(self, account, name):
        self.account = account
        self.name = name
        self.full_name = f"{account.org}/{name}"
        self.github_name = f"{account.owner}/{name}"
        self.private = False  # on GitHub; default_branch() finds out
        self.path = os.path.join(STATE_DIR, "repos", account.org, f"{name}.git")
        self.urls = {
            "forgejo": f"{setting('FORGEJO_URL').rstrip('/')}/{self.full_name}.git",
            "github": f"{GITHUB_URL}/{self.github_name}.git",
        }

    def git(self, *args, ok=(0,)):
        """Run git with the tokens in its environment, so they are never in argv or on disk."""
        basic = base64.b64encode(f"x-access-token:{self.account.token}".encode()).decode()
        config = {
            f"http.{setting('FORGEJO_URL').rstrip('/')}/.extraHeader":
                f"Authorization: token {setting('FORGEJO_TOKEN')}",
            f"http.{GITHUB_URL}/.extraHeader": f"Authorization: Basic {basic}",
            "http.followRedirects": "false",
            "core.hooksPath": "/dev/null",
            "gc.auto": "0",
        }
        env = {"PATH": os.environ.get("PATH", ""), "HOME": "/nonexistent", "LC_ALL": "C",
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
               "GIT_CONFIG_COUNT": str(len(config))}
        for index, (key, value) in enumerate(config.items()):
            env[f"GIT_CONFIG_KEY_{index}"] = key
            env[f"GIT_CONFIG_VALUE_{index}"] = value
        try:
            done = subprocess.run(["git", "-C", self.path, *args], env=env, text=True,
                                  errors="replace", capture_output=True, timeout=GIT_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise BridgeError(f"git {args[0]} timed out") from None
        if done.returncode not in ok:
            lines = [line for line in done.stderr.splitlines() if line.strip()]
            raise BridgeError(f"git {args[0]}: {' / '.join(lines[-3:]) or done.returncode}")
        return done

    def ensure_clone(self):
        if not os.path.exists(os.path.join(self.path, "HEAD")):
            os.makedirs(self.path, exist_ok=True)
            self.git("init", "--quiet", "--bare")

    def remote_head(self, side, branch):
        """The commit a branch is at on one side, or None if it does not exist there."""
        out = self.git("ls-remote", self.urls[side], f"refs/heads/{branch}").stdout.split()
        return out[0] if out else None

    @staticmethod
    def ref(kind, branch):
        # Without slashes, or a leftover "fix" would be in the way of a later "fix/typo".
        return f"refs/{kind}/{urllib.parse.quote(branch, safe='')}"

    def fetch(self, side, branch):
        ref = self.ref(side, branch)
        self.git("fetch", "--quiet", "--no-tags", self.urls[side], f"+refs/heads/{branch}:{ref}")
        return self.git("rev-parse", ref).stdout.strip()

    def is_ancestor(self, older, newer):
        return self.git("merge-base", "--is-ancestor", older, newer, ok=(0, 1)).returncode == 0

    def push(self, side, commit, branch):
        # No "+" and no --force: anything but a fast-forward is refused by the other end.
        self.git("push", "--quiet", self.urls[side], f"{commit}:refs/heads/{branch}")

    def publish(self, commit, branch):
        """Push a branch that is new on GitHub, or the bridge's own, and record that it is."""
        # Before and after, so it's known whose branch it is even if this stops halfway.
        self.git("update-ref", self.ref("publishing", branch), commit)
        self.push("github", commit, branch)
        self.git("update-ref", self.ref("published", branch), commit)

    def is_own(self, branch, commit):
        """Whether the bridge put this commit on this GitHub branch. Someone else may have deleted
        the branch since and made their own by that name, so the name alone doesn't say it."""
        return commit in self.git("for-each-ref", "--format=%(objectname)",
                                  self.ref("publishing", branch),
                                  self.ref("published", branch)).stdout.split()

    def forget(self, branch):
        for kind in ("publishing", "published"):
            self.git("update-ref", "-d", self.ref(kind, branch))

    def delete_branch(self, side, branch, commit):
        """Delete a branch, but only if it is still at this commit."""
        if self.remote_head(side, branch) == commit:
            self.git("push", "--quiet", f"--force-with-lease=refs/heads/{branch}:{commit}",
                     self.urls[side], f":refs/heads/{branch}")


def default_branch(repo):
    found = repo.account.github(f"/repos/{repo.github_name}", missing_ok=True)
    if found is None:
        raise Refused(f"{repo.github_name} is not on GitHub, or the {repo.account.name} token "
                      "cannot see it")
    repo.private = found["private"]
    return found["default_branch"]


def sync(repo, branch=None):
    """Fast-forward Forgejo's default branch from GitHub. Returns the branch and what changed."""
    branch = branch or default_branch(repo)
    repo.ensure_clone()
    source = repo.remote_head("github", branch)
    target = repo.remote_head("forgejo", branch)
    if source is None:
        raise Refused(f"GitHub has no {branch} branch (empty repo?)")
    if source == target:
        return branch, None
    source = repo.fetch("github", branch)
    if target is not None:
        target = repo.fetch("forgejo", branch)
        if not repo.is_ancestor(target, source):
            raise Refused(f"{branch} is not a fast-forward: Forgejo is at {target[:10]}, GitHub "
                          f"at {source[:10]}. Nothing was pushed.")
    repo.push("forgejo", source, branch)
    return branch, f"{branch} {target[:10] if target else '(new)'} -> {source[:10]}"


# --- notifications and state -----------------------------------------------

def notify(title, message, priority=3, tags=(), click=None):
    body = {"topic": os.environ.get("NTFY_TOPIC") or "git", "title": title, "message": message,
            "priority": priority, "tags": list(tags)}
    if click:
        body["click"] = click
    try:
        request_json(setting("NTFY_URL"), setting("NTFY_TOKEN"), "POST", body, "Bearer")
        return True
    except BridgeError as error:
        log(f"notification not sent: {error}")
        return False


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as handle:
            return json.load(handle)
    except (FileNotFoundError, ValueError):
        return {}


def save_state(state):
    with open(STATE_FILE + ".new", "w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=1)
    os.replace(STATE_FILE + ".new", STATE_FILE)


def record(state, key, error, what="sync"):
    """Alert once when something breaks and once when it works again."""
    problems = state.setdefault("problems", {})
    problem = problems.get(key)
    if error is None:
        if problem and problem["alerted"]:
            if not notify(f"{key}: working again", f"The last {what} succeeded.", 2,
                          ["white_check_mark"]):
                return  # say so next time
        problems.pop(key, None)
        return
    problem = problems.setdefault(key, {"count": 0, "alerted": ""})
    problem["count"] += 1
    refused = isinstance(error, Refused)
    kind = str(error) if refused else "failing"
    if problem["alerted"] != kind and (refused or problem["count"] >= FAILURES_BEFORE_ALERT):
        if notify(f"{key}: {what} {'refused' if refused else 'failing'}", str(error), 4,
                  ["warning"]):
            problem["alerted"] = kind


def check_expiry(state, account):
    if not account.expires:
        return
    day = re.match(r"\d{4}-\d\d-\d\d", account.expires)
    if not day:
        return
    today = datetime.datetime.now(datetime.timezone.utc).date()
    left = (datetime.date.fromisoformat(day.group()) - today).days
    warned = state.setdefault("expiry_warned", {})
    if left <= TOKEN_WARNING_DAYS and warned.get(account.name) != str(today):
        if notify(f"GitHub token ({account.name}) expires in {left} days",
                  f"It expires on {day.group()}. Replace it in agents/.env.", 4, ["key"]):
            warned[account.name] = str(today)


def sync_all():
    """Sync every repo in every configured org. Returns the number that failed."""
    state = load_state()
    failed = 0
    for account in accounts():
        try:
            found = [repo for repo in forgejo_pages(f"/orgs/{account.org}/repos")
                     if not repo["archived"]]
            record(state, account.org, None)
        except BridgeError as error:
            log(f"{account.org}: {error}")
            record(state, account.org, error)
            failed += 1
            continue
        for info in found:
            repo = Repo(account, info["name"])
            try:
                base, change = sync(repo)
                if change:
                    log(f"{repo.full_name}: {change}")
                record(state, repo.full_name, None)
            except BridgeError as error:
                log(f"{repo.full_name}: {error}")
                record(state, repo.full_name, error)
                failed += 1
                continue
            failed += handle_labels(state, repo, base, info["has_actions"])
        check_expiry(state, account)
    save_state(state)
    with open(HEARTBEAT_FILE, "w", encoding="utf-8") as handle:
        handle.write(str(time.time()))
    return failed


def healthy():
    try:
        with open(HEARTBEAT_FILE, encoding="utf-8") as handle:
            return time.time() - float(handle.read()) < 3 * INTERVAL + GIT_TIMEOUT
    except (FileNotFoundError, ValueError):
        return False


# --- promote ---------------------------------------------------------------

def github_body(text, by_agent):
    """A Forgejo PR body made safe for GitHub: no Forgejo issue numbers and no mentions."""
    lines = []
    for line in (text or "").splitlines():
        bare = CLOSING_REF.sub("", line)
        if bare != line and not re.search(r"\w", bare):
            continue  # the line only closed an issue
        line = re.sub(r"(?<![\w/&])#(\d+)\b", r"Forgejo issue \1", line)
        lines.append(re.sub(r"(?<![\w.`/])@(?=[A-Za-z0-9])", "@\u200b", line))
    footer = f"\n\n---\n{FOOTER}" if by_agent else ""
    return ("\n".join(lines).strip() + footer).strip()


def comment(repo, number, text):
    forgejo(f"/repos/{repo.full_name}/issues/{number}/comments", "POST", {"body": text})


def set_label(repo, number, name):
    """Add an org label by name. Its scope is exclusive, so it replaces promote/ready etc."""
    ids = [label["id"] for label in forgejo_pages(f"/orgs/{repo.account.org}/labels")
           if label["name"] == name]
    if not ids:
        raise BridgeError(f"label {name} does not exist in {repo.account.org}")
    forgejo(f"/repos/{repo.full_name}/issues/{number}/labels", "POST", {"labels": ids})


def private_domain():
    """The domain Forgejo lives on. Its bot users have addresses there; GitHub must not get them."""
    host = urllib.parse.urlsplit(setting("FORGEJO_URL")).hostname or ""
    return host.split(".", 1)[1] if host.count(".") > 1 else host


def check_commits(repo, commits):
    """Refuse commits that must not go to GitHub. Returns whether an agent wrote any of them."""
    domain, by_agent = private_domain(), False
    for sha in commits:
        author, *emails, message = repo.git(
            "log", "-1", "--format=%an%x00%ae%x00%ce%x00%B", sha).stdout.split("\0", 3)
        found = CLOSING_REF.search(message)
        if found:
            raise Refused(f"commit {sha[:10]} says \"{found.group()}\", which could close an "
                          "unrelated GitHub issue; reword it")
        for email in [] if repo.private else emails:
            if f".{email.rpartition('@')[2].lower()}".endswith(f".{domain}"):
                raise Refused(f"the author or committer email of commit {sha[:10]} is on this "
                              "server's own domain, which would become public; change it")
        if author == AGENT or re.search(r"^co-authored-by:\s*claude\b", message, re.I | re.M):
            by_agent = True
    return by_agent


def check_promotable(repo, pull, base, no_checks_ok):
    """Refuse unless this PR may go to GitHub. Returns the branch, the exact commit, whether an
    agent wrote it, and whether any checks ran."""
    branch, commit = pull["head"]["ref"], pull["head"]["sha"]
    if pull["state"] != "open":
        raise Refused("the Forgejo PR is not open")
    if (pull["head"].get("repo") or {}).get("full_name", "").lower() != repo.full_name.lower():
        raise Refused("the Forgejo PR comes from another repo")
    if branch.startswith("refs/"):
        raise Refused("the Forgejo PR has no branch (it was made by pushing to refs/for/); push one "
                      "and open a PR from it")
    if branch == base:
        raise Refused(f"{branch} is the default branch; it is only synced from GitHub")
    if pull["base"]["ref"] != base:
        raise Refused(f"the Forgejo PR targets {pull['base']['ref']}, not {base}")

    status = forgejo(f"/repos/{repo.full_name}/commits/{commit}/status")
    checked = bool(status["total_count"])
    if not checked:
        if not no_checks_ok:
            raise Refused("no Forgejo checks ran on this commit. If this repo has none, turn "
                          "Actions off for it, or run promote with --no-checks-ok")
        log(f"{repo.full_name}#{pull['number']}: no Forgejo checks ran on this commit")
    elif status["state"] == "pending":
        raise Waiting("Forgejo checks are not green: pending")
    elif status["state"] != "success":
        raise Refused(f"Forgejo checks are not green: {status['state']}")

    if repo.fetch("forgejo", branch) != commit:
        raise Waiting(f"{branch} moved while it was being checked; try again")
    main = repo.fetch("github", base)
    commits = repo.git("log", "--format=%H", f"{main}..{commit}").stdout.split()
    if not commits:
        raise Refused(f"{branch} has nothing that GitHub's {base} does not")
    return branch, commit, check_commits(repo, commits), checked


def check_label(repo, pull, label):
    """Refuse unless a user in PROMOTE_USERS added this label, after the PR's last push."""
    events = forgejo_pages(f"/repos/{repo.full_name}/issues/{pull['number']}/timeline")
    added = pushed = None
    for index, event in enumerate(events):
        if event["type"] == "label" and (event["label"] or {}).get("name") == label:
            added = (index, event["user"]["login"]) if event["body"] == "1" else None
        elif event["type"] == "pull_push":
            pushed = (index, event["body"])
    if added is None:
        raise Waiting(f"{label} was removed again")
    if added[1].lower() not in PROMOTE_USERS:
        raise Refused(f"{label} was added by {added[1]}, who may not promote")
    if pushed and (pushed[0] > added[0] or pull["head"]["sha"] not in pushed[1]):
        raise Refused(f"new commits were pushed after {label} was added; review them first")


def promote(repo, base, number, draft=False, dry_run=False, no_checks_ok=False, label=None):
    pull = forgejo(f"/repos/{repo.full_name}/pulls/{number}")
    if label:
        check_label(repo, pull, label)
    branch, commit, by_agent, checked = check_promotable(repo, pull, base, no_checks_ok)

    published = repo.remote_head("github", branch)
    existing = github_pull(repo, branch, base, "open")
    own = not published or repo.is_own(branch, published)
    if not own and not existing:
        raise Refused(f"GitHub already has a branch called {branch}, with no open PR into {base}. "
                      "Use another name, or open the PR on GitHub")
    if published and published != commit:
        if not repo.is_ancestor(repo.fetch("github", branch), commit):
            raise Refused(f"GitHub's {branch} has commits this branch does not; not overwriting it")

    title, body = pull["title"], github_body(pull["body"], by_agent)
    if dry_run:
        print(f"Would push {commit[:10]} to {repo.github_name} {branch} and open a "
              f"{'draft ' if draft else ''}PR into {base}:\n\n{title}\n\n{body}")
        return
    if label:
        check_label(repo, pull, label)  # the checks above take a while; it may have been removed
    if own:
        repo.publish(commit, branch)
    elif published != commit:
        repo.push("github", commit, branch)

    opened = existing or repo.account.github(
        f"/repos/{repo.github_name}/pulls", "POST",
        {"title": title, "body": body, "head": branch, "base": base, "draft": draft})
    url = opened["html_url"]
    log(f"{repo.full_name}#{number}: {'updated' if existing else 'opened'} {url}")

    # The GitHub PR exists now, so trouble from here on must not look like a failed promote.
    try:
        set_label(repo, number, "promote/open")
        comment(repo, number, f"{'Updated' if existing else 'Opened'} on GitHub: {url}"
                f"{'' if checked else ' (no Forgejo checks ran)'}")
    except BridgeError as error:
        log(f"warning: the GitHub PR is open, but Forgejo was not updated: {error}")
    notify(f"{repo.full_name}: GitHub PR {'updated' if existing else 'opened'}", title,
           tags=["rocket"], click=url)


# --- promote/* labels ------------------------------------------------------

def github_pull(repo, branch, base, state):
    """The newest GitHub PR for this branch, or None."""
    head = urllib.parse.quote(f"{repo.account.owner}:{branch}")
    found = repo.account.github(
        f"/repos/{repo.github_name}/pulls?state={state}&head={head}"
        f"&base={urllib.parse.quote(base)}&sort=created&direction=desc")
    return found[0] if found else None


def close_issues(repo, pull):
    """Close the issues the PR body says it closes. Forgejo only does that when it merges."""
    for text in CLOSING_REF.findall(pull["body"] or ""):
        found = re.search(r"\s#(\d+)$", text)
        issue = found and forgejo(f"/repos/{repo.full_name}/issues/{found.group(1)}",
                                  missing_ok=True)
        if not issue or issue.get("pull_request") or issue["state"] != "open":
            continue
        try:
            forgejo(f"/repos/{repo.full_name}/issues/{issue['number']}", "PATCH",
                    {"state": "closed"})
        except BridgeError as error:  # it still depends on open issues, for one
            comment(repo, pull["number"], f"Could not close #{issue['number']}: {error}")


def finish(repo, base, number):
    """Bring a promoted Forgejo PR in line with its GitHub PR, once that is closed or merged."""
    pull = forgejo(f"/repos/{repo.full_name}/pulls/{number}")
    # Not head.ref: that stops being the branch name once the branch is deleted.
    branch, commit = pull["head"]["label"], pull["head"]["sha"]
    theirs = github_pull(repo, branch, base, "all")
    if theirs is None or theirs["state"] == "open":
        return
    url, merged = theirs["html_url"], bool(theirs["merged_at"])
    outcome = "merged" if merged else "closed"
    if not merged:
        text = f"Closed on GitHub without merging: {url}"
    elif theirs["head"]["sha"] != commit:
        text = (f"Merged on GitHub, but not with the same commits as here, so this stays open: {url}")
    else:
        text = f"Merged on GitHub: {url}"
        if repo.is_own(branch, commit):
            repo.delete_branch("github", branch, commit)
        if pull["state"] == "open":
            forgejo(f"/repos/{repo.full_name}/pulls/{number}", "PATCH", {"state": "closed"})
        close_issues(repo, pull)
        kept = forgejo(f"/repos/{repo.full_name}/branches/{urllib.parse.quote(branch, safe='')}",
                       missing_ok=True)
        if kept and not kept["protected"]:
            repo.delete_branch("forgejo", branch, commit)
        repo.forget(branch)
    comment(repo, number, text)
    # Last, because it is what stops the next pass from doing this again.
    set_label(repo, number, f"promote/{outcome}")
    log(f"{repo.full_name}#{number}: {outcome} on GitHub {url}")
    notify(f"{repo.full_name}: GitHub PR {outcome}", pull["title"], 2 if merged else 3,
           ["tada" if merged else "no_entry_sign"], url)


def handle_labels(state, repo, base, has_actions):
    """Act on the repo's promote/* labels. Returns the number of PRs that failed."""
    if not PROMOTE_USERS:
        return 0
    failed = 0

    def attempt(number, action, *args, **options):
        nonlocal failed
        key = f"{repo.full_name}#{number}"
        try:
            action(repo, base, number, *args, **options)
        except Waiting as reason:
            log(f"{key}: waiting: {reason}")
            return
        except Refused as reason:
            # The label and the comment say it; alerting again on every pass would not help.
            log(f"{key}: not promoted: {reason}")
            set_label(repo, number, "promote/blocked")
            comment(repo, number, f"Not promoted: {reason}. "
                    "Add `promote/ready` or `promote/draft` again to retry.")
            notify(f"{key}: not promoted", str(reason), 4, ["warning"],
                   f"{setting('FORGEJO_URL').rstrip('/')}/{repo.full_name}/pulls/{number}")
            state.get("problems", {}).pop(key, None)
            return
        except BridgeError as error:
            log(f"{key}: {error}")
            record(state, key, error, "promote")
            failed += 1
            return
        record(state, key, None, "promote")

    try:
        for label in ("promote/ready", "promote/draft"):
            for number in labelled(repo, label, "open"):
                # With Actions off no checks can run; only a repo admin can turn them off.
                attempt(number, promote, draft=label == "promote/draft",
                        no_checks_ok=not has_actions, label=label)
        # Closed ones too: someone may close a PR by hand before the bridge gets to it.
        for number in labelled(repo, "promote/open", "all"):
            attempt(number, finish)
        record(state, f"{repo.full_name} labels", None, "check")
    except BridgeError as error:
        log(f"{repo.full_name}: {error}")
        record(state, f"{repo.full_name} labels", error, "check")
        failed += 1
    return failed


def labelled(repo, label, state):
    query = urllib.parse.urlencode({"type": "pulls", "state": state, "labels": label})
    return [issue["number"] for issue in forgejo_pages(f"/repos/{repo.full_name}/issues?{query}")
            if label in [each["name"] for each in issue["labels"]]]


def promote_command(full_name, number, **options):
    org, _, name = full_name.partition("/")
    account = next((a for a in accounts() if a.org.lower() == org.lower()), None)
    if not account or not re.fullmatch(r"[\w.-]+", name):
        raise Refused(f"{full_name} is not in a configured Forgejo org")
    repo = Repo(account, name)
    base, _ = sync(repo)
    promote(repo, base, number, **options)


# --- command line ----------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--once", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--healthy", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--test-notify", action="store_true", help=argparse.SUPPRESS)
    commands = parser.add_subparsers(dest="command")
    command = commands.add_parser("promote", help="open a GitHub PR for a Forgejo PR")
    command.add_argument("repo", metavar="ORG/REPO")
    command.add_argument("number", type=int)
    command.add_argument("--draft", action="store_true", help="open it as a draft")
    command.add_argument("--dry-run", action="store_true",
                         help="check everything and print the PR, but publish nothing")
    command.add_argument("--no-checks-ok", action="store_true",
                         help="go ahead when no checks ran (never when they failed)")
    args = parser.parse_args()

    if args.healthy:
        return 0 if healthy() else 1
    if args.test_notify:
        return 0 if notify("Agent bridge", "Test notification.", 2) else 1
    try:
        if args.command == "promote":
            promote_command(args.repo, args.number, draft=args.draft, dry_run=args.dry_run,
                            no_checks_ok=args.no_checks_ok)
            return 0
        accounts()  # fail at once on missing settings
        if args.once:
            return 1 if sync_all() else 0
    except BridgeError as error:
        log(f"error: {error}")
        return 1

    log(f"syncing every {INTERVAL / 60:g} minutes; promote labels "
        f"{'accepted from ' + ', '.join(sorted(PROMOTE_USERS)) if PROMOTE_USERS else 'are off'}")
    while True:
        try:
            sync_all()
        except Exception as error:  # keep the loop alive; the healthcheck notices if it persists
            log(f"sync failed: {type(error).__name__}: {error}")
        time.sleep(INTERVAL)


if __name__ == "__main__":
    sys.exit(main())
