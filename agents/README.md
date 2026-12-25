## Intro

This is a Docker Compose setup for the bridge between [Forgejo](https://forgejo.org/) and GitHub: it keeps Forgejo copies of GitHub repos current, and publishes Forgejo pull requests on GitHub once they are approved. Also includes Watchtower. It is one part of a workflow in which Claude Code works on approved Forgejo issues: the design is in [PLAN.md](PLAN.md), the labels in [LABELS.md](LABELS.md), and the workflow in the [forgejo skill](../.claude/skills/forgejo/SKILL.md).

The stack is one `python:3` container running `bridge.py` (standard library plus git). There is no web UI and nothing is published on the host; it only makes outbound HTTPS requests.

## How it works

* There is one Forgejo org per GitHub account. Every repo in the org is matched to the GitHub repo of the same name, so adding a repo to the org is all it takes to start syncing it.
* Every 5 minutes the bridge fast-forwards each repo's default branch from GitHub. It never forces a push: if the two sides have diverged it pushes nothing and sends an alert.
* Adding the label `promote/ready` or `promote/draft` to a Forgejo PR opens a GitHub PR for it on the next pass. It only counts when a user in `PROMOTE_USERS` added it, and not if commits were pushed after it.
* The branch can have any name; `agent/...` is what Claude uses for its own.
* It refuses unless the PR's Forgejo checks are green and GitHub's copy of the branch has nothing it would overwrite. It also refuses if GitHub already has a branch of that name that the bridge didn't create, unless there is an open PR from it. When it refuses, the PR gets `promote/blocked` and a comment with the reason. While checks are still running it waits.
* When the GitHub PR merges, the bridge closes the Forgejo PR and the issues its text says it closes, and deletes the branch on both sides. It keeps a branch that has other commits than the ones that merged, one on GitHub that it didn't create, and one that is protected in Forgejo.
* Forgejo and GitHub number issues separately, so `promote` removes "Closes #12" and similar from the PR text, and refuses commits whose message says it.

## Prereqs

* A Forgejo server (see `../forgejo`), 15 or later
* A fine-grained GitHub token per account, for the repos to sync ("All repositories" if new ones should need no change to the token): **Contents**, **Pull requests** and **Workflows** read/write (GitHub refuses a branch that changes `.github/workflows` without the last one)
* An ntfy server and a token that can write to the topic

## Instructions

### Forgejo

1. On the Forgejo host, create the three bot users. The random passwords are never used:
   ```sh
   for u in bridge claude-bot provisioner; do
     sudo docker compose exec forgejo forgejo admin user create --username $u \
       --email $u@noreply.your.tld --random-password --must-change-password=false >/dev/null
   done
   ```
2. In Forgejo, as an admin, create an access token (Settings > Applications) with the scopes `write:organization`, `write:repository`, `write:issue` and `read:user`. On your workstation, store it with `.claude/lib/hl-secret set forgejo-token` and set `FORGEJO_URL` in `homelab.local.env`. Clear it again after use (`hl-secret clear forgejo-token`): Claude has its own, and shouldn't be able to act as an admin
3. Create the org with its teams and labels: `./setup.py org ORG`
4. Add repos with `fj convert` from the [forgejo skill](../.claude/skills/forgejo/converting.md), run in a checkout of the GitHub repo. It works from any repo and needs no admin

`setup.py` can be run again at any time, for example after editing `labels.json`. It also lets `provisioner` manage repos in the org that someone else created. `./setup.py org ORG --prune` deletes labels that are no longer in the file, which takes them off every issue and PR.

### Bridge

1. Clone the repo
2. Copy .env.example to .env and fill it in. Keep it `root:root` mode `0600`. The Forgejo token belongs to the `bridge` user; create it on the Forgejo host with `forgejo admin user generate-access-token --username bridge --token-name agents-vm --scopes write:repository,write:issue,read:organization --raw`
3. Run `docker compose config -q` to check the file (without `-q` it prints the secrets)
4. Run `docker compose up -d`
5. Run `docker compose exec bridge python /app/bridge.py --test-notify` to send a test notification
6. Check `docker compose logs bridge`: the first sync logs a line for every repo it fills

### Publishing a PR

Add `promote/ready` (or `promote/draft`) to the Forgejo PR, after its last push. The bridge acts within 5 minutes. To publish later commits on the same branch, add the label again.

The same from the command line, for example to see what would be published:

```sh
docker compose exec bridge python /app/bridge.py promote ORG/NAME 12 --dry-run
docker compose exec bridge python /app/bridge.py promote ORG/NAME 12
```

`--draft` opens it as a draft. `--no-checks-ok` goes ahead when no checks ran at all; pending or failed checks always stop it. Running it again after new commits updates the same GitHub PR.

### Workstation

The `forgejo` skill needs tokens of `claude-bot` and `provisioner`, and a link in `~/.claude/skills`: see Setup in [SKILL.md](../.claude/skills/forgejo/SKILL.md).

## Notifications

| When | Priority |
|---|---|
| A sync is refused: the two sides diverged, or the GitHub repo is missing or not visible to the token | high |
| Three syncs in a row fail for another reason (network, server down) | high |
| Syncing works again after either | low |
| A GitHub token expires within 14 days (daily) | high |
| A `promote/*` label was refused | high |
| A GitHub PR was opened, updated, or closed without merging | default |
| A GitHub PR merged | low |

## Notes

* Only the default branch is synced: not tags, other branches or LFS objects.
* When Forgejo is behind Cloudflare, a push over 100 MB fails with HTTP 413. That can only affect the first sync of a large repo; push that one by hand over SSH, as a user the branch protection allows.
* If a sync is refused because GitHub's branch was rewritten, decide which side is right. To accept GitHub's, delete and recreate the Forgejo repo, or lift the branch protection and force-push by hand.
* If the repo is public on GitHub, commits with an author or committer email on Forgejo's own domain are refused. The bot users' Forgejo addresses are on it, so agents commit with another address. In a private repo they are allowed; remember that if you make it public later.
* You can always push to GitHub yourself, the default branch included. The bridge brings that to Forgejo on its next pass.
* The line "written by an AI agent" is added to the GitHub PR when a commit's author is `claude-bot` or a commit has a `Co-Authored-By: Claude` line.
* After a `git pull` that changes `bridge.py`, run `docker compose restart bridge`.
* The `bridge-state` volume holds only clones, which alerts were sent, and which GitHub branches the bridge created. It can be deleted and is rebuilt on the next sync. Only do that while no Forgejo PR is `promote/open`: the bridge would no longer know that their GitHub branches are its own, and leaves those for you to delete. The same goes for updating from a version that didn't keep that record (before 2026-12-25).
