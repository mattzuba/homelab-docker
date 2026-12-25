#!/usr/bin/env python3
"""Set up Forgejo for the agent workflow. Safe to run again: it only adds or corrects.

Run it from a workstation as a Forgejo site admin or org owner, not on the agents VM:

  setup.py org ORG   create the org, its bot teams and the labels
      --prune        delete org labels that are not in labels.json

Repos are added with `fj convert` from the forgejo skill, which needs no admin.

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
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
BRIDGE = "bridge"
AGENT = "claude-bot"
PROVISIONER = "provisioner"
UNITS = {
    "repo.code": "write",
    "repo.issues": "write",
    "repo.pulls": "write",
    "repo.actions": "read",
}
# Neither of these teams administers anything. Only branch protection separates them.
WORKERS = {"permission": "write", "includes_all_repositories": True,
           "can_create_org_repo": False, "units_map": UNITS}
# Whoever creates a repo becomes its admin, so this one gets nothing else from its team.
CREATORS = {"permission": "read", "includes_all_repositories": False,
            "can_create_org_repo": True, "units_map": {"repo.code": "read"}}
TEAMS = {
    "bridge": (BRIDGE, WORKERS),
    "agents": (AGENT, WORKERS),
    "provisioners": (PROVISIONER, CREATORS),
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
    for user, _ in TEAMS.values():
        if api.call("GET", f"/users/{user}", missing_ok=True) is None:
            sys.exit(f"User {user} does not exist yet; create the bot users first (see README)")

    if api.call("GET", f"/orgs/{org}", missing_ok=True) is None:
        api.call("POST", "/orgs", {"username": org, "visibility": "private"})
        print(f"created org {org}")

    teams = {team["name"]: team for team in api.pages(f"/orgs/{org}/teams")}
    for name, (user, rights) in TEAMS.items():
        wanted = {"name": name, **rights}
        if name in teams:
            team = api.call("PATCH", f"/teams/{teams[name]['id']}", wanted)
        else:
            team = api.call("POST", f"/orgs/{org}/teams", wanted)
            print(f"created team {org}/{name}")
        api.call("PUT", f"/teams/{team['id']}/members/{user}")
    # Repos that someone else created; its own it manages already.
    for repo in api.pages(f"/orgs/{org}/repos"):
        api.call("PUT", f"/repos/{repo['full_name']}/collaborators/{PROVISIONER}",
                 {"permission": "admin"})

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


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    org = commands.add_parser("org")
    org.add_argument("org")
    org.add_argument("--prune", action="store_true")
    args = parser.parse_args()
    api = Forgejo()
    setup_org(api, args.org, args.prune)


if __name__ == "__main__":
    main()
