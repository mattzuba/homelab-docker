#!/usr/bin/env python3
"""Set up Forgejo for the agent workflow. Safe to run again: it only adds or corrects.

Run it from a workstation as a Forgejo site admin or org owner, not on the agents VM:

  setup.py org ORG              create the org, its bot teams and the labels
      --prune                   delete org labels that are not in labels.json
  setup.py repo ORG/NAME [...]  create the repo and protect its default branch
      --default-branch BRANCH   the GitHub repo's default branch (default: main)
      --no-actions              leave Forgejo Actions off (until there is a runner)

The bot users must exist first (see README). Settings come from the environment, else from
homelab.local.env (FORGEJO_URL) and the desktop keyring (key forgejo-token):

  FORGEJO_URL    e.g. https://forgejo.example.com
  FORGEJO_TOKEN  scopes write:organization, write:repository, write:issue, read:user
"""
import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
BRIDGE = "bridge"
AGENT = "claude-bot"
# Neither team administers anything. Only branch protection separates them.
TEAMS = {"bridge": BRIDGE, "agents": AGENT}
UNITS = {
    "repo.code": "write",
    "repo.issues": "write",
    "repo.pulls": "write",
    "repo.actions": "read",
}


def setting(name):
    if os.environ.get(name):
        return os.environ[name]
    try:
        with open(os.path.join(HERE, "..", "homelab.local.env"), encoding="utf-8") as handle:
            match = re.search(rf"^{name}=(.+)$", handle.read(), re.M)
            if match:
                return match.group(1).strip().strip("\"'")
    except FileNotFoundError:
        pass
    sys.exit(f"{name} is not set (environment or homelab.local.env)")


def token():
    if os.environ.get("FORGEJO_TOKEN"):
        return os.environ["FORGEJO_TOKEN"]
    try:
        found = subprocess.run(
            ["secret-tool", "lookup", "service", "homelab", "key", "forgejo-token"],
            capture_output=True, text=True, check=False)
    except FileNotFoundError:
        found = None
    if found and found.stdout.strip():
        return found.stdout.strip()
    sys.exit("No Forgejo token. Store one with: .claude/lib/hl-secret set forgejo-token")


class Forgejo:
    def __init__(self):
        self.base = setting("FORGEJO_URL").rstrip("/") + "/api/v1"
        self.token = token()

    def call(self, method, path, body=None, missing_ok=False):
        request = urllib.request.Request(
            self.base + path, method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": f"token {self.token}", "Content-Type": "application/json",
                     "User-Agent": "homelab-agents-setup"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                data = response.read()
                return json.loads(data) if data else {}
        except urllib.error.HTTPError as error:
            if error.code == 404 and missing_ok:
                return None
            detail = error.read().decode(errors="replace")[:300]
            sys.exit(f"{method} {path}: HTTP {error.code} {detail}")

    def pages(self, path):
        page, found = 1, []
        while True:
            batch = self.call("GET", f"{path}?limit=50&page={page}")
            if not batch:
                return found
            found += batch
            page += 1


def setup_org(api, org, prune=False):
    for user in TEAMS.values():
        if api.call("GET", f"/users/{user}", missing_ok=True) is None:
            sys.exit(f"User {user} does not exist yet; create the bot users first (see README)")

    if api.call("GET", f"/orgs/{org}", missing_ok=True) is None:
        api.call("POST", "/orgs", {"username": org, "visibility": "private"})
        print(f"created org {org}")

    teams = {team["name"]: team for team in api.pages(f"/orgs/{org}/teams")}
    for name, user in TEAMS.items():
        wanted = {"name": name, "permission": "write", "includes_all_repositories": True,
                  "can_create_org_repo": False, "units_map": UNITS}
        if name in teams:
            team = api.call("PATCH", f"/teams/{teams[name]['id']}", wanted)
        else:
            team = api.call("POST", f"/orgs/{org}/teams", wanted)
            print(f"created team {org}/{name}")
        api.call("PUT", f"/teams/{team['id']}/members/{user}")

    with open(os.path.join(HERE, "labels.json"), encoding="utf-8") as handle:
        wanted_labels = json.load(handle)
    existing = {label["name"]: label for label in api.pages(f"/orgs/{org}/labels")}
    created = updated = 0
    for label in wanted_labels:
        body = {**label, "color": "#" + label["color"], "exclusive": True}
        current = existing.get(label["name"])
        if current is None:
            api.call("POST", f"/orgs/{org}/labels", body)
            created += 1
        elif (current["color"].lstrip("#"), current["description"], current["exclusive"]) != (
                label["color"], label["description"], True):
            api.call("PATCH", f"/orgs/{org}/labels/{current['id']}", body)
            updated += 1
    print(f"{org}: {len(wanted_labels)} labels ({created} created, {updated} updated)")
    extra = sorted(set(existing) - {label["name"] for label in wanted_labels})
    if extra and prune:
        for name in extra:
            api.call("DELETE", f"/orgs/{org}/labels/{existing[name]['id']}")
        print(f"{org}: deleted labels not in labels.json: {', '.join(extra)}")
    elif extra:
        print(f"{org}: labels not in labels.json, left alone (--prune deletes them): "
              f"{', '.join(extra)}")


def setup_repo(api, full_name, branch, actions):
    org, _, name = full_name.partition("/")
    if not name or "/" in name:
        sys.exit(f"{full_name}: expected ORG/NAME")
    if api.call("GET", f"/repos/{full_name}", missing_ok=True) is None:
        # Empty on purpose: the bridge's first sync fills it from GitHub.
        api.call("POST", f"/orgs/{org}/repos",
                 {"name": name, "private": True, "auto_init": False, "default_branch": branch})
        print(f"created {full_name}")
    api.call("PATCH", f"/repos/{full_name}", {"has_actions": actions})

    rule = {
        "enable_push": True,
        "enable_push_whitelist": True,
        "push_whitelist_usernames": [BRIDGE],
        # An empty list means nobody merges in Forgejo; merges happen on GitHub.
        "enable_merge_whitelist": True,
        "merge_whitelist_usernames": [],
        "apply_to_admins": True,
    }
    path = f"/repos/{full_name}/branch_protections"
    quoted = urllib.parse.quote(branch, safe="")
    if api.call("GET", f"{path}/{quoted}", missing_ok=True) is None:
        api.call("POST", path, {"rule_name": branch, **rule})
    else:
        api.call("PATCH", f"{path}/{quoted}", rule)
    print(f"{full_name}: {branch} is protected, Actions {'on' if actions else 'off'}")


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    org = commands.add_parser("org")
    org.add_argument("org")
    org.add_argument("--prune", action="store_true")
    repo = commands.add_parser("repo")
    repo.add_argument("repos", nargs="+", metavar="ORG/NAME")
    repo.add_argument("--default-branch", default="main")
    repo.add_argument("--no-actions", action="store_true")
    args = parser.parse_args()
    api = Forgejo()
    if args.command == "org":
        setup_org(api, args.org, args.prune)
    else:
        for full_name in args.repos:
            setup_repo(api, full_name, args.default_branch, not args.no_actions)


if __name__ == "__main__":
    main()
