## Intro

This is a Docker Compose setup for the bridge between [Forgejo](https://forgejo.org/) and GitHub: it keeps Forgejo copies of GitHub repos current, and publishes finished agent branches as GitHub pull requests. Also includes Watchtower. It is the first part of a larger agent harness: the design is in [PLAN.md](PLAN.md), the issue labels in [LABELS.md](LABELS.md).

The stack is one `python:3` container running `bridge.py` (standard library plus git). There is no web UI and nothing is published on the host; it only makes outbound HTTPS requests.

## How it works

* There is one Forgejo org per GitHub account. Every repo in the org is matched to the GitHub repo of the same name, so adding a repo to the org is all it takes to start syncing it.
* Every 5 minutes the bridge fast-forwards each repo's default branch from GitHub. It never forces a push: if the two sides have diverged it pushes nothing and sends an alert.
* `promote` opens a GitHub PR for a Forgejo PR. It refuses unless the PR's branch is named `agent/...`, its Forgejo checks are green, and GitHub's copy of the branch has nothing it would overwrite.
* Forgejo and GitHub number issues separately, so `promote` removes "Closes #12" and similar from the PR text, and refuses commits whose message says it.

## Prereqs

* A Forgejo server (see `../forgejo`), 15 or later
* A fine-grained GitHub token per account, limited to the repos to sync: **Contents**, **Pull requests** and **Workflows** read/write (GitHub refuses a branch that changes `.github/workflows` without the last one)
* An ntfy server and a token that can write to the topic

## Instructions

### Forgejo

1. On the Forgejo host, create the two bot users. The random passwords are never used:
   ```sh
   for u in bridge claude-bot; do
     sudo docker compose exec forgejo forgejo admin user create --username $u \
       --email $u@noreply.your.tld --random-password --must-change-password=false >/dev/null
   done
   ```
2. In Forgejo, as an admin, create an access token (Settings > Applications) with the scopes `write:organization`, `write:repository`, `write:issue` and `read:user`. On your workstation, store it with `.claude/lib/hl-secret set forgejo-token` and set `FORGEJO_URL` in `homelab.local.env`
3. Create the org with its teams and labels: `./setup.py org ORG`
4. Create each repo: `./setup.py repo ORG/NAME`. Add `--default-branch master` if that is what GitHub uses, and `--no-actions` until Forgejo has a runner (checks that never run would block `promote`)

Both commands can be run again at any time, for example after editing `labels.json`.

### Bridge

1. Clone the repo
2. Copy .env.example to .env and fill it in. Keep it `root:root` mode `0600`. The Forgejo token belongs to the `bridge` user; create it on the Forgejo host with `forgejo admin user generate-access-token --username bridge --token-name agents-vm --scopes write:repository,write:issue,read:organization --raw`
3. Run `docker compose config -q` to check the file (without `-q` it prints the secrets)
4. Run `docker compose up -d`
5. Run `docker compose exec bridge python /app/bridge.py --test-notify` to send a test notification
6. Check `docker compose logs bridge`: the first sync logs a line for every repo it fills

### Publishing a PR

```sh
docker compose exec bridge python /app/bridge.py promote ORG/NAME 12 --dry-run
docker compose exec bridge python /app/bridge.py promote ORG/NAME 12
```

`--draft` opens it as a draft. `--no-checks-ok` goes ahead when no checks ran at all; pending or failed checks always stop it. Running it again after new commits updates the same GitHub PR.

### Working copies

```sh
git clone https://forgejo.your.tld/ORG/NAME.git && cd NAME
git remote add github https://github.com/OWNER/NAME.git
git remote set-url --push github no_push
```

## Notifications

| When | Priority |
|---|---|
| A sync is refused: the two sides diverged, or the GitHub repo is missing or not visible to the token | high |
| Three syncs in a row fail for another reason (network, server down) | high |
| Syncing works again after either | low |
| A GitHub token expires within 14 days (daily) | high |
| A GitHub PR was opened or updated | default |

## Notes

* Only the default branch is synced: not tags, other branches or LFS objects.
* When Forgejo is behind Cloudflare, a push over 100 MB fails with HTTP 413. That can only affect the first sync of a large repo; push that one by hand over SSH, as a user the branch protection allows.
* If a sync is refused because GitHub's branch was rewritten, decide which side is right. To accept GitHub's, delete and recreate the Forgejo repo, or lift the branch protection and force-push by hand.
* The bridge closes nothing yet: after the GitHub PR merges, close the Forgejo PR and issue yourself.
* After a `git pull` that changes `bridge.py`, run `docker compose restart bridge`.
* The `bridge-state` volume holds only clones and which alerts were sent. It can be deleted and is rebuilt on the next sync.
