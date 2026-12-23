# Agent harness: plan

Status: **phase 1 is running** with one pilot repo, plus the `promote/*` labels from phase 4. This directory holds the bridge
(`bridge.py`) and the Forgejo setup script (`setup.py`); the dispatcher comes in phase 3. How to run
them is in [README.md](README.md), labels are documented in [LABELS.md](LABELS.md).

## Goal

Use Forgejo as the workspace for AI agents in front of personal and company GitHub repos.
Issues and PRs in Forgejo drive the agent loop, Forgejo Actions run each repo's own checks
locally, and finished work goes to GitHub as an ordinary pull request.

Principles:

- **GitHub stays the source of truth.** Forgejo's `main` is always a copy of GitHub's `main`.
- **Agents only talk to Forgejo.** They never hold a GitHub credential. Only the bridge does.
- **Nothing reaches GitHub without a human decision** (the `promote/*` labels) and green
  Forgejo checks.
- **Nothing connects in to the agents VM.** The dispatcher polls Forgejo; runners poll for jobs.

## Components

| Piece | Where | Holds | Does |
|---|---|---|---|
| Forgejo | existing `forgejo/` VM | code, issues, PRs, Actions | the workspace and CI front end |
| Bridge | `agents` VM (this directory) | GitHub tokens, ntfy token | syncs `main` from GitHub, promotes branches to GitHub PRs, closes things out when GitHub PRs merge |
| Dispatcher | `agents` VM (this directory) | Forgejo `bridge` token, ntfy token | polls Forgejo for labels, mentions, reviews and check results; starts `harness` workflow runs |
| Runner host | a machine that runs KVM natively, not a VM on XCP-ng | runner registration | starts one ephemeral KVM VM per job from GitHub's runner images |
| Job VMs | on the runner host | per-job secrets only | run CI jobs and agent sessions, then are destroyed |
| `harness` repo | Forgejo, under your user | Claude and `claude-bot` tokens (Actions secrets), per-repo agent guides | the only home of agent workflows and prompts |

New VMs: one, plus a home for the runner.

- **`agents`**: default size (2 vCPU, 2 GiB, 25 GiB), outbound only. Runs no repo code.
  Kept separate from Forgejo so the GitHub tokens don't sit on the same machine as Forgejo, and
  never on the runner host, which runs untrusted code.
- **Runner host**: built separately by Matt after the storage upgrade. Its location barely
  matters because runners only connect outward. Sizing: about 16 GB RAM per CI slot and 4 to 8 GB
  per agent slot, so 24 to 32 GB to start, plus most of the new storage for runner images and
  per-job overlays. It can't be a VM on XCP-ng: its documentation calls nested
  virtualization unsupported and insecure, with a risk of crashing the host.

## Repos and sync

- One Forgejo org per GitHub account (one personal, one company). The org decides which GitHub
  token the bridge uses, so no mapping file is needed and company repo names stay out of this
  repo.
- Forgejo repos are **normal repos, not mirrors**. Pull mirrors are read-only, and push mirrors
  copy every ref and can overwrite branches other people own on GitHub.
- The bridge fast-forwards each Forgejo `main` from GitHub every ~5 minutes with a cheap
  `ls-remote` poll (no GitHub webhooks, which would need a company org admin). Branch protection
  lets only the bridge push to Forgejo `main`. A fast-forward failure is an alert, never a force
  push.
- Every agent run syncs `main` first and branches from it.
- Issues are not synced. The bridge imports one GitHub issue on request and labels it
  `source/github`.
- Local machines: `origin` is Forgejo; a `github` remote is fetch-only for company repos
  (`git remote set-url --push github no_push`). Local Claude Code sessions use the `tea` CLI or a
  Forgejo MCP server, so local work flows through Forgejo issues and PRs too.

## The work loop

1. You write an issue (or import one) and add `agent/ready`, plus any modifiers (`mode/*`,
   `model/*`, `effort/*`, `kind/*`).
2. The dispatcher sees the label (only when your account added it). If the issue depends on
   issues that are still open (Forgejo's own **Depends on** links), it marks it
   `agent/waiting-deps` until they close; otherwise `agent/queued`. It starts a `harness` run
   when the runner and usage limits allow, in priority order, then oldest first.
3. The agent works on `agent/<issue>-<slug>`, runs the repo's build and tests in its job VM,
   opens a Forgejo PR with `Closes #<issue>`, then **pushes and exits** (`agent/waiting-ci`).
   The state label moves from the issue to the PR.
4. The dispatcher polls the PR's checks.
   - Green: `agent/done`, and an ntfy "ready for review".
   - Red: a new run reads the failing log and fixes it, up to 2 attempts, then `agent/failed`.
5. You review in Forgejo. A "request changes" review or an `@claude` comment starts another run
   on the same branch. The agent can ask you something with `agent/needs-input`; your reply
   starts the next run.
6. You add `promote/ready` (or `promote/draft`). The bridge checks the checks are green, pushes
   the branch to GitHub and opens the GitHub PR (`promote/open`).
7. When the GitHub PR merges, the next sync brings `main` back. The bridge closes the Forgejo PR
   and the issue with a link (`promote/merged`); squash merges change commit hashes, so Forgejo
   can't detect the merge itself.

To stop an agent, remove its `agent/*` label. Forgejo 15's API can't cancel a run, so the job's
finish step must check that the label is still there and discard its work if not; to stop it at
once, use the cancel button in Forgejo.

## Forgejo Actions (local CI)

- Actions stay **enabled** on every Forgejo copy. Without a `.forgejo/workflows` folder Forgejo
  runs `.github/workflows`, so company repos need no Forgejo-specific files.
- Set `FORGEJO__actions__DEFAULT_ACTIONS_URL=https://github.com` so `uses: actions/checkout@v4`
  and friends come from GitHub, matching GitHub-hosted runs. (Forgejo's default is
  `data.forgejo.org`.)
- The runner registers with the labels workflows use (`ubuntu-latest`, `ubuntu-24.04`, ...) so
  `runs-on:` matches without edits. Agent jobs use their own label, `agent`.
- **The bridge's sync of `main` is a push**, so `on: push` workflows for `main` (deploys,
  releases) fire on the runner. They lack the secrets and cloud trust to do anything, but they
  waste slots. Disable those workflows per repo in Forgejo's web UI: a push can't skip CI
  except through text in the commit message, which the bridge must not change.
- **Never copy GitHub secrets into Forgejo.**
- Expect parity for build and test. Steps that call the GitHub API (`gh`, PR comments, check
  annotations) reach Forgejo's partly compatible API or fail.

## Promotion to GitHub

- Every repo, personal and company, goes through a GitHub PR. Nothing is merged in Forgejo.
- The bridge opens the PR only when: the `promote/*` label was added by your account, the
  Forgejo checks on the head commit are green, and the branch is an `agent/*` branch (a fixed
  refspec in the bridge's code, since the token can push to any unprotected branch).
- PRs are opened with fine-grained tokens, so they show as you. Each PR body ends with a line
  saying an agent wrote it.
- Later phase: the bridge copies GitHub review comments into the Forgejo PR so the agent can
  address them; its new pushes go to the same GitHub branch.

## Agent jobs

- Agent workflows live only in the `harness` repo and run with `runs-on: agent` on the KVM
  runner, as ephemeral VMs just like CI jobs. The dispatcher starts them with `workflow_dispatch`
  (`POST .../actions/workflows/<file>/dispatches`), which needs write access to Actions on the
  `harness` repo.
- The agent works on GitHub's own runner image, so it builds and tests with the same toolchain as
  CI.
- **Push and exit; never wait inside a job.** With one or two slots, an agent waiting for its own
  checks would hold the slot those checks need. The dispatcher starts a new run when checks
  finish.
- Runner limits: an `agent` VM profile (about 2 vCPU, 4 to 8 GB), at most one agent job at a
  time (subscription limits), and at least one slot always left for CI.
- Network: job VMs use QEMU user networking, so their traffic leaves as the QEMU process of the
  runner's systemd unit, with no tap interface to filter. Filter it on the unit instead:
  `IPAddressDeny=` the private ranges and `IPAddressAllow=` the DNS server the host forwards to,
  so no job can reach LAN services. Agent runners go further: `IPAddressDeny=any`, with only a
  filtering HTTPS proxy on the host allowed, which lets through Anthropic, Forgejo (by its public
  name) and package registries. (In runner-images-qemu, as an override of its unit.)
- Job timeout: Forgejo runner's default (3 hours, verify) must cover the longest session;
  push-and-exit keeps sessions well under it.
- In `-p` mode Claude Code runs the repo's own hooks and `.mcp.json` servers without asking. Use
  `--strict-mcp-config` with the harness's own MCP config and disable project hooks in the job's
  settings (verify both). `--bare` would skip them but cannot use a subscription token.

## Running Claude Code headless efficiently

The prompt cache is server-side, so a fresh VM costs nothing extra by itself. On a subscription
the main conversation's cache lasts 1 hour (subagents: 5 minutes). Each new job pays one cache
write for its starting context; continuing work is the real cost.

1. **Continuation: resume within the hour, otherwise start fresh from a handoff.** Each job saves
   its transcript (`~/.claude/projects/<dir>/<session-id>.jsonl`) as an artifact, and the agent
   leaves a handoff comment on the PR (done, pending, unsure). If the next run starts within
   about 50 minutes, it downloads the transcript and runs `claude -p --resume <id>`; otherwise it
   starts fresh with the handoff, diff and check log as its prompt. Resuming requires the same
   checkout path in every job (`/work/<repo>`), the same flags passed again (tools, settings,
   allowed tools), and the same Claude Code version.
2. **Install a pinned Claude Code version in each agent job, not in the runner image.** The
   GitHub-parity image stays exactly as GitHub's Packer build makes it. A local `setup-claude`
   action in the `harness` repo installs the version named in one variable there
   (`install.sh | bash -s <version>`), along with `tea`. Only `harness` workflows use it, so no
   repo's own workflows change. Set `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` (also disables
   auto-update). A new version changes the system prompt, which resets the cache and can break
   resume, so bump the variable deliberately. The installer's download hosts go on the agent
   jobs' network allow-list. The alternative under consideration is a Claude disk layer for `agent`
   VMs only; see [Claude layer](#claude-layer-option).
3. **Give the agent its context up front.** The dispatcher puts the issue, comments, PR diff and
   failing check log in the prompt. Dependencies are installed before Claude starts.
4. **Per-repo agent guides live in the `harness` repo** (under ~200 lines each) and are added with
   `--append-system-prompt-file`. Company repos stay free of agent files. Keep a guide unchanged
   during a session.
5. **Few tools.** The `tea` CLI or `curl` for Forgejo rather than an MCP server. `--tools` and
   `--allowedTools` limited to what the mode needs, with `--permission-mode dontAsk`.
6. **Model and effort per job,** from the `model/*` and `effort/*` labels (default Sonnet,
   medium). Haiku for exploring subagents. Model and effort stay fixed for a session; changing
   either resets the cache.
7. **Limits.** `--max-turns` per mode, and `--max-budget-usd` as a runaway cap (an API-price
   estimate, still useful on a subscription). `budget/extended` raises both.
8. **Measure.** Run with `--output-format stream-json`. The dispatcher records each run's usage
   (cache reads vs. writes, turns, estimated cost) and posts a one-line summary on the PR.

### Claude layer (option)

The runner host runs `runner-images-qemu` (a separate repo): it builds versioned,
immutable qcow2 images from GitHub's unmodified templates and boots each job on a throwaway
overlay. Its `forgejo` image no longer includes Claude Code (removed 2026-12-20), so agent jobs
install it per job for now. If that download ever becomes a nuisance, a layer adds Claude for
agent VMs only, without touching the base image:

```
ubuntu26-forgejo-<ver>.qcow2         base: GitHub's build + forgejo-runner (CI jobs boot this)
  └─ claude-<cc ver>.qcow2           layer: Claude Code only (agent jobs boot this)
       └─ per-job overlay            thrown away after the job, as today
```

- **Build:** create the layer as an overlay of the newest base
  (`qemu-img create -f qcow2 -F qcow2 -b <base> <layer>`), then run an install script (like the
  former `image/install-claude-code.sh`) into it with `virt-customize --network --run`. That mounts the
  disk in a small helper VM and never boots the guest, so no first-boot state is used up and the
  base file isn't written. About a minute. (Alternative without libguestfs: boot the layer once
  with a seed that runs the install, then the existing `image/deprovision.sh`.)
- **Pinned to its base:** a qcow2 overlay is only valid on the exact file it was made from. The
  layer directory keeps a hard link to its base and points the layer at that link, so the base
  directory can rotate to `.prev` without breaking it.
- **Rebuild when:** a new base is built (in the same update run, right after it) or the pinned
  `CLAUDE_CODE_VERSION` in `update.env` changes. Both go in the layer's `build-info.json`.
- **Runners:** agent runners follow the newest layer the way CI runners follow the newest base,
  with their own settings file (`RUNNER_LABELS=agent`, the layer directory) and unit instance.
- **What it buys:** the CI image goes back to GitHub's build plus the runner only; Claude
  upgrades take a minute instead of a full rebuild and happen only when the pin changes; nothing
  is downloaded per job.

Auth: `CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token` (valid one year), stored as an Actions
secret in the `harness` repo only. When a run hits a usage limit the dispatcher sets
`agent/paused`, alerts, and retries after the reset.

## Credentials

Nothing secret goes in git. Secrets live in three places:

1. **`agents/.env` on the `agents` VM**, `root:root` mode `0600` like every other host. Compose
   passes each container only the variables it needs (listed one by one under `environment:`,
   no `env_file:`), so the dispatcher never sees the GitHub tokens.
2. **Forgejo Actions secrets**, stored encrypted in Forgejo's database (verify), so they are
   covered by Forgejo's backup. The runner hands them to a job's VM for that job only, and the VM
   is destroyed afterwards.
3. **The runner host**, which keeps its runner registration file (`root`, `0600`).

| Secret | Created by | Stored in | Used by | Expiry |
|---|---|---|---|---|
| GitHub fine-grained token, personal | You, in GitHub settings | `agents/.env`; a copy in Vaultwarden | bridge | Your choice. The bridge reads the expiry GitHub reports on each API call and alerts 14 days ahead. |
| GitHub fine-grained token, company | You, in GitHub settings (the org may need to approve it) | `agents/.env`; a copy in Vaultwarden | bridge | The org may cap it. Same alert. |
| Forgejo token, `bridge` user | Claude, with the admin CLI on the Forgejo VM, copied host to host without being displayed | `agents/.env` | bridge, dispatcher | none; rotate if exposed |
| Forgejo token, `claude-bot` user | Claude, the same way | `harness` repo Actions secret | the workflow steps around the agent, never the Claude process | none |
| Claude subscription token | You, `claude setup-token` (browser sign-in) | `harness` repo Actions secret; a copy in Vaultwarden | the Claude step | 1 year. Its creation date goes in `agents/.env` (`CLAUDE_TOKEN_CREATED`) so the bridge can alert. |
| ntfy token | Claude, `ntfy user add` and `ntfy token add` on the ntfy VM, write-only to `git` | `agents/.env` | bridge, dispatcher | none |
| Watchtower's ntfy URL | existing | `common/watchtower/.env`, copied from another host as usual | Watchtower | none |
| Runner registration | You, when building the runner | runner host | forgejo-runner | until the runner is removed |
| Private registry tokens, only if a repo's checks need private packages | You | Forgejo org-level Actions secrets (and the `harness` repo if agents need them) | CI and agent jobs | Read-only tokens only. Never deploy or cloud credentials. |

**Two Forgejo bot users.** `bridge` is the only account allowed to push to `main` (branch
protection) and to close issues and PRs as merged. `claude-bot` can push branches, open PRs and
comment, and is a member (not an owner) of the two orgs. The tokens are scoped to repositories
and issues only. Both users are created with the admin CLI and have no password.

**The Claude process holds no Forgejo token.** Each agent job is three steps:

1. A setup step (with the `claude-bot` token) installs the pinned Claude Code, checks out the
   repo, installs its dependencies and writes the issue, comments, diff and check log into the
   prompt.
2. The Claude step gets only `CLAUDE_CODE_OAUTH_TOKEN`. It edits and commits in the checkout and
   writes its outcome to a file: PR title and body, comments, a handoff note, or a question for
   you.
3. A finish step (with the `claude-bot` token) pushes the branch and makes the Forgejo API calls
   from that file.

So text in a repo or an issue can't steer the agent into using a Forgejo token. Also set
`CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1` (verify) so commands Claude runs don't see the Claude token.

**Leftovers.** Transcripts uploaded as artifacts can contain anything the agent saw. They live in
the `harness` repo, which only you and the bots can read, with a short retention (7 days). The
`harness` repo sits under your own user, outside the two GitHub-backed orgs, and is never synced
to GitHub.

**Creating them.** You create the tokens that need a browser sign-in or a GitHub settings page
(GitHub, Claude). Claude creates the Forgejo and ntfy ones on the servers and moves them host to
host without printing them. Only the tokens you create are worth a Vaultwarden copy; the others
are cheaper to regenerate.

## Notifications

Everything goes to the ntfy topic `git`:

- an agent needs input, or is paused at a usage limit
- checks failed after the agent's retries (`agent/failed`)
- a PR is ready for review (`agent/done`)
- a GitHub PR was opened, merged or closed
- a sync or promote failed, or a fast-forward was refused
- a token is about to expire

## Phases

1. **Repos and sync.** Forgejo orgs and labels, the bridge's sync, a manual `promote` script that
   checks the Forgejo checks, `DEFAULT_ACTIONS_URL`, local remotes and `tea`.
2. **KVM runner** (Matt, after the storage upgrade). Phase 1 works without it; promotion simply
   has no checks to wait for yet.
3. **Agents.** The `agents` VM, the dispatcher, the `harness` repo and its workflows, the CI-fix
   loop, usage summaries.
4. **Automation.** The `promote/*` labels handled by the bridge (done early, with phase 1), GitHub
   review comments copied back, all ntfy alerts.
5. **Extras.** A reviewer agent (`mode/review` on every agent PR), parallel agents when limits
   allow.

## To verify before building

- The runner's default job timeout; whether Forgejo encrypts Actions secrets at rest; whether
  `on: schedule` workflows in `.github/workflows` run too.
- Claude Code: `--strict-mcp-config` and the setting that disables project hooks in `-p` mode;
  `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB`.
- Which hosts `claude.ai/install.sh` downloads from (likely `downloads.claude.ai`), for the
  agent jobs' proxy allow-list.
- runner-images-qemu: that systemd's `IPAddressDeny=`/`IPAddressAllow=` on the runner unit
  catches QEMU user-networking traffic, including its DNS forwarding.
- Whether any GitHub repo requires signed commits. Agent commits are unsigned, so the bridge's
  pushes to such a repo would be refused.
- The company org's rules for fine-grained tokens (approval, maximum lifetime).

## Verified on a test instance (Forgejo 15.0.14, 2026-12-22)

- Exclusive scoped labels work at org level, and the issue timeline shows who added each one.
- Issue dependencies are on by default. Forgejo refuses two issues that depend on each other, but
  not longer loops, so the dispatcher has to detect those. It also refuses to close an issue that
  still has open dependencies, which the bridge must expect when it closes issues.
- Without `.forgejo/workflows`, `.github/workflows` runs.
- With the branch protection that `setup.py` sets, only `bridge` can push the default branch and
  nobody can merge in Forgejo, admins included.
- With `DEFAULT_ACTIONS_URL=https://github.com`, a runner fetches `actions/checkout` from GitHub.
- Artifacts are kept 90 days by default (from the docs); the `harness` uploads must set
  `retention-days: 7`.

## Decisions

| Date | Decision |
|---|---|
| 2026-12-19 | Fine-grained tokens for both GitHub accounts, not a GitHub App. |
| 2026-12-19 | Every repo, personal included, is published through a GitHub PR. |
| 2026-12-19 | Agents use a Claude subscription token. |
| 2026-12-20 | Forgejo Actions stay enabled for local CI on a KVM runner built from GitHub's runner images. |
| 2026-12-20 | Agent sessions run on the same KVM runner (label `agent`), not a separate Docker runner. |
| 2026-12-20 | The dispatcher polls; alerts go to the ntfy topic `git`. |
| 2026-12-20 | Keep `kind/*`. No `blocked` or `wontfix` labels; won't-fix is decided on GitHub. |
| 2026-12-20 | Order between issues uses Forgejo's native dependencies; a dependency counts as met when its issue closes (merged on GitHub). |
| 2026-12-20 | Secrets live in `agents/.env`, Forgejo Actions secrets and the runner host; two Forgejo bot users (`bridge`, `claude-bot`); agent jobs run in three steps so the Claude process holds no Forgejo token. |
| 2026-12-20 | Claude Code is installed per agent job at a pinned version; the runner image stays identical to GitHub's build. |
| 2026-12-22 | A `promote/*` label doesn't count if commits were pushed after it: what gets published is what was reviewed. |
| 2026-12-22 | The bridge refuses to publish commits whose messages would close a GitHub issue, and strips such references from PR bodies: Forgejo and GitHub number issues separately. |
| 2026-12-20 | The install is a local composite action in `harness` running Anthropic's official installer, not a third-party action: `anthropics/claude-code-base-action` always runs Claude and fixes the version per release, and `pleaseai/setup-claude-code` is a small third-party project. |
