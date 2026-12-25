# Agent workflow: plan

Status: **the bridge is running** with one pilot repo, and the `forgejo` skill is written. Next is
the CI runner. How to run the bridge is in [README.md](README.md), labels are documented in
[LABELS.md](LABELS.md), and the workflow itself, as Claude follows it, is in the
[forgejo skill](../.claude/skills/forgejo/SKILL.md).

## Goal

Use Forgejo as the workspace in front of GitHub repos, for nearly every repo I work on. Planning and
work happen in Claude Code sessions (the desktop app or the CLI) with me present. Forgejo holds the
issues I approve and the PRs I review, Forgejo Actions run each repo's own checks locally, and
finished work goes to GitHub as an ordinary pull request.

Principles:

- **GitHub stays the source of truth.** Forgejo's default branch is always a copy of GitHub's.
- **Claude works on nothing without `agent/ready`, and none of it reaches GitHub without `promote/*`.**
  Both are mine to add. Neither starts anything unattended except the bridge's publishing.
- **Claude only talks to Forgejo**, as its own user. The bridge holds the GitHub tokens.
- **Nothing connects in** to the agents VM or the runner; both only poll.

## Components

| Piece | Where | Holds | Does |
|---|---|---|---|
| Forgejo | `forgejo/` VM | code, issues, PRs, Actions | the workspace and CI front end |
| Bridge | `agents` VM (this directory) | GitHub tokens, ntfy token | syncs default branches from GitHub, publishes PRs, closes things out when they merge |
| `forgejo` skill | this repo, linked into `~/.claude/skills` | nothing | issues, approval check, PRs, checks and logs from any repo; how to run issues; converting a repo (`fj convert`) |
| Claude Code | workstation | `claude-bot` and `provisioner` tokens (keyring) | plans, and runs issues in subagents |
| Runner | a machine that runs KVM natively | runner registration | one throwaway KVM VM per CI job, from GitHub's runner images |

## The work loop

1. We plan in a session. Claude writes the result as issues (`agent/proposed`), with settings labels
   and **Depends on** links.
2. I read them in Forgejo, adjust, and add `agent/ready`.
3. I tell a session to run them. The skill checks that I added the label, that the issue
   wasn't changed since, and that everything it depends on is closed.
4. Each issue runs in a subagent with the model and effort from its labels, in its own git worktree,
   on `agent/<issue>-<slug>`. Small ones without those labels are done in the session itself. At
   most three run at once.
5. The session reviews the diff, pushes, opens the Forgejo PR and waits for its checks. Failures go
   back to the same subagent, which still has its context; after two failed attempts it asks me.
6. I review in Forgejo and add `promote/ready` (or `promote/draft`). The bridge opens the GitHub PR.
7. I merge on GitHub. The bridge syncs the default branch back, closes the Forgejo PR and issue, and
   deletes the branches.

**My own work** can skip any of this: I push straight to GitHub, or push a branch of any name to
Forgejo and open a PR there for its checks. For a review of that PR I request `claude-bot` as a reviewer
and tell a session "review my PRs". A fresh subagent reads it, the session checks the findings, and they
are posted as comments on the lines. It's advice, and never approves or blocks anything.

**What enforces this.** The bridge enforces the `promote/*` rule from its own machine. The
`agent/ready` rule is checked by the skill's script in the session, so it's a working agreement that
fits sessions I'm present in, not a sandbox. Unattended agents would need separate machines.

## Repos and sync

- One Forgejo org per GitHub account. The org decides which GitHub token the bridge uses, so no
  mapping file is needed and private repo names stay out of this repo.
- Forgejo repos are **normal repos, not mirrors**. Pull mirrors are read-only, and push mirrors copy
  every ref and can overwrite branches other people own on GitHub.
- The bridge fast-forwards each default branch every 5 minutes. Branch protection lets only the
  bridge push it. A fast-forward failure is an alert, never a force push.
- Only the default branch is synced: no tags, other branches, LFS objects or issues.
- Converting a repo takes one command, `fj convert`, in any checkout, and my OK. See the skill's
  [converting.md](../.claude/skills/forgejo/converting.md).

## Forgejo Actions (local CI)

- Repos start with Actions off. One that should have checks gets a `.forgejo/workflows` folder with
  only those, and then `fj actions on`. Without that folder Forgejo runs all of `.github/workflows`.
- `FORGEJO__actions__DEFAULT_ACTIONS_URL=https://github.com`, so `uses: actions/checkout@v4` and
  friends come from GitHub. (Forgejo's default is `data.forgejo.org`.)
- The runner registers with the labels workflows use (`ubuntu-latest`, `ubuntu-24.04`, ...).
- **The bridge's sync is a push**, so `on: push` workflows for the default branch (deploys, releases)
  fire too, unless `.forgejo/workflows` leaves them out. Forgejo has no API to turn one off.
- **Never copy GitHub secrets into Forgejo.**
- Build and test should match GitHub. Steps that call the GitHub API reach Forgejo's partly
  compatible one, or fail.
- Forgejo has no API for job logs. The skill reads them from the server over SSH.

### Runner

A separate project (`runner-images-qemu`): versioned qcow2 images from GitHub's
unmodified templates, and a throwaway overlay for each job. It only runs CI, so there's one profile
and no agent label, Claude layer or filtering proxy.

- It can't be a VM on XCP-ng, whose documentation calls nested virtualization unsupported and
  insecure.
- About 16 GB of RAM per job slot; start with one slot.
- **Job VMs must not reach the LAN**: they run whatever a repo's dependencies contain. They use QEMU
  user networking, so their traffic leaves as the QEMU process of the runner's systemd unit. Filter
  it there: `IPAddressDeny=` the private ranges, `IPAddressAllow=` the DNS server the host forwards
  to. Jobs reach Forgejo by its public name.

## Promotion to GitHub

- Claude's work always goes through a GitHub PR. Nothing is merged in Forgejo.
- The bridge publishes only when an account in `PROMOTE_USERS` added the label after the last push and
  the checks on that commit are green. The branch can have any name, but the bridge doesn't touch a
  GitHub branch that it didn't create and that has no open PR.
- PRs are opened with fine-grained tokens, so they show as me. A line in the PR says an agent wrote
  the change.

## Credentials

Nothing secret goes in git.

| Secret | Created by | Stored in | Used by |
|---|---|---|---|
| GitHub fine-grained token, one per account | Me, in GitHub settings | `agents/.env`; a copy in Vaultwarden | bridge, which alerts 14 days before it expires |
| Forgejo token, `bridge` user | admin CLI on the Forgejo VM | `agents/.env` | bridge |
| Forgejo token, `claude-bot` user | admin CLI on the Forgejo VM | workstation keyring (`forgejo-agent-token`) | `forgejo` skill |
| Forgejo token, `provisioner` user | admin CLI on the Forgejo VM | workstation keyring (`forgejo-provisioner-token`) | `fj convert`, `unconvert`, `actions` |
| Forgejo admin token | Me, in Forgejo | workstation keyring (`forgejo-token`), only while running `setup.py` | `setup.py` |
| ntfy token, write-only to one topic | ntfy CLI | `agents/.env` | bridge |
| Runner registration | Me | runner host | forgejo-runner |
| Registry tokens, only if a repo's checks need private packages | Me | Forgejo Actions secrets | CI jobs. Read-only tokens only |

**Three Forgejo bot users.** Only `bridge` may push to default branches. `claude-bot` can push other
branches, open PRs and comment. `provisioner` can create repos and is admin of those, so that
`claude-bot` doesn't have to be. None is a site admin or org owner, and the skill's script refuses to write with a
token of an admin or of an approver, so my labels stay mine.

## Phases

1. **Repos and sync.** Done: orgs and labels, the bridge, promotion by label, clean-up after merges.
2. **Working from Claude Code.** Done: the `forgejo` skill, and a first issue through the whole loop.
3. **CI runner.** I build it. Then block its LAN access, apply `DEFAULT_ACTIONS_URL` on the
   Forgejo host (a short restart), add a checks workflow to this repo (`docker compose config` for
   every service, Python and shell syntax), and turn its Actions on.
4. **More repos**, one at a time, with `fj convert`. They don't have to wait for phase 3.
5. **Maybe later.** Starting requested reviews without me: a timer on the workstation that starts
   Claude only when one is waiting. ntfy alerts when a PR's checks finish; GitHub review comments copied back to the
   Forgejo PR; importing a GitHub issue; more GitHub accounts than the bridge's two.

## To verify

- With the runner: that `IPAddressDeny=`/`IPAddressAllow=` on its unit catches QEMU user-networking
  traffic, including DNS; its default job timeout; whether `on: schedule` workflows run too.
- That the bridge's GitHub token may push a branch that changes `.github/workflows`.

## Verified on a test instance (Forgejo 15.0.14)

- 2026-12-22: Exclusive scoped labels work at org level, and the issue timeline shows who added each
  one. Issue dependencies are on by default; Forgejo refuses two issues that depend on each other,
  and refuses to close an issue that still has open dependencies.
- 2026-12-22: Without `.forgejo/workflows`, `.github/workflows` runs. With
  `DEFAULT_ACTIONS_URL=https://github.com`, a runner fetches `actions/checkout` from GitHub.
- 2026-12-22: With the branch protection that `setup.py` sets, only `bridge` can push the default
  branch and nobody can merge in Forgejo, admins included.
- 2026-12-24: The skill's script, against a real server and runner: approval by the wrong user, edits
  after approval, waiting dependencies, PRs, red and green checks, failed job logs, reviews.
- 2026-12-24: A job's log is `actions_log/ORG/REPO/<task id mod 256, hex>/<task id>.log.zst`, and the
  web page for it doesn't accept an API token.
- 2026-12-24: A user whose team may only create repos becomes admin of those it creates. It can't see
  other repos, or change the org, its teams or labels. Creating one needs the token scope
  `write:organization`.
- 2026-12-25: A review that only comments leaves its request open, so `fj review` clears it. A PR's
  author can't be requested as its reviewer.

## Decisions

| Date | Decision |
|---|---|
| 2026-12-19 | Fine-grained tokens for both GitHub accounts, not a GitHub App. |
| 2026-12-19 | Every repo is published through a GitHub PR. |
| 2026-12-20 | Forgejo Actions for local CI on a KVM runner built from GitHub's runner images. |
| 2026-12-20 | Keep `kind/*`. No `blocked` or `wontfix` labels; won't-fix is decided on GitHub. |
| 2026-12-20 | Order between issues uses Forgejo's native dependencies; a dependency counts as met when its issue closes (merged on GitHub). |
| 2026-12-22 | A `promote/*` label doesn't count if commits were pushed after it: what gets published is what was reviewed. |
| 2026-12-22 | The bridge refuses to publish commits whose messages would close a GitHub issue, and strips such references from PR bodies: Forgejo and GitHub number issues separately. |
| 2026-12-23 | **No unattended agents.** Work runs in Claude Code sessions with me present. This drops the dispatcher, the `harness` repo, headless Claude in runner VMs and its subscription token, and the `agent/*` labels that tracked them. That design is in this file's git history. |
| 2026-12-23 | Keep `mode/*`, `model/*` and `effort/*`: they set up the subagent that works on the issue. Without them the session's own model and effort apply. `budget/*` goes, since subagents have no such limit. |
| 2026-12-24 | The skill lives in this repo and is linked into `~/.claude/skills`, so one copy serves every repo. |
| 2026-12-24 | Converting a repo must need nothing from me but an OK: `fj convert` replaces `setup.py repo` and the manual steps, with a `provisioner` user instead of my admin token. |
| 2026-12-24 | Checks go in `.forgejo/workflows`, instead of turning GitHub's other workflows off by hand in Forgejo. |
| 2026-12-25 | The workflow is for agents, not for me: I can push straight to GitHub from a converted checkout, and a branch of any name can be promoted. A git hook keeps Claude's shells from pushing to GitHub by mistake. |
| 2026-12-25 | Claude reviews a PR when I request it as a reviewer and say so in a session. Starting reviews automatically can come later. |
| 2026-12-25 | Commit emails on the homelab's domain are refused only in repos that are public on GitHub. |
