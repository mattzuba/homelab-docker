# Converting a repo to the Forgejo workflow

Takes a repo that lives on GitHub and puts Forgejo in front of it ("make this a Forgejo proxy").
GitHub keeps everything it has (issues, PRs, releases, secrets, collaborators); nothing there is
changed or moved, and it can be undone (see the end).

The owner approves; you do the rest:

1. `fj survey` in the repo's checkout. It only reads. Also run `gh pr list`.
2. Tell the owner in a few lines what you found, what needs a decision, and that `fj convert` will
   create ORG/NAME in Forgejo and change this checkout's remotes. Wait for the OK.
3. `fj convert`, in the background: it usually waits a few minutes for the bridge.
4. Offer the first PR (below).

One repo at a time. If a setting or token is missing, that's the one-time Setup in `SKILL.md`.

## What the survey tells you

`fj convert` refuses what the survey lists under "prevents converting": forks (the bridge opens PRs in
the repo itself, not in its parent), archived or empty repos, a GitHub owner without a Forgejo org,
LFS, relative submodule URLs, and a remote that is already called `github`. Don't work around these; say
what would fix them.

An owner without an org is the owner's decision: each org maps to one GitHub account
(`FORGEJO_ORGS`), and the bridge knows two (`PERSONAL_*` and `COMPANY_*` in its `.env`).

**For the owner to know or decide:**

| Found | What to do |
|---|---|
| Uncommitted files, stashes, unpushed branches | They survive the conversion |
| Commits only on the local default branch | They stay local. The owner can push them to GitHub before or after, with `git push` |
| Long-lived branches besides the default one (releases, `develop`) | Only the default branch is synced and PRs only target it. Fine if work never targets the others |
| Submodules with relative URLs | They would resolve on Forgejo. Make them absolute |
| Packed size over 100 MB | The first sync may fail with HTTP 413 behind a proxy. The notes in the homelab repo's `agents/README.md` say what to do |
| Signed commits required on GitHub (branch rules) | GitHub would refuse the agent's commits, which aren't signed. Don't convert unless the owner changes the rule |
| People or bots that push to GitHub's default branch | Fine. It reaches Forgejo within five minutes |
| Open GitHub PRs | Finish them on GitHub as before. New work starts in Forgejo |

## What convert does

1. Creates the private repo ORG/NAME in Forgejo, turns its Actions off and protects the default branch, so
   that only the bridge can push it and nobody can merge there.
2. Waits until the bridge has filled it from GitHub.
3. Only then changes this checkout: the GitHub remote is renamed to `github`, and `origin` becomes
   Forgejo. Local branches, stashes and worktrees stay as they are.
4. Sets up pushing, in the checkout's git config: `git push` on the default branch goes to GitHub,
   and a hook refuses GitHub pushes from Claude's shells. The hook leaves other hooks alone, and needs a
   git that can have hooks in its config; `fj convert` warns if this one can't.

It stops with the checkout unchanged if something fails, and can be run again to go on. If the sync
doesn't arrive, the usual cause is that the bridge's GitHub token can't see the repo.

Run it in every other checkout of the repo too, on each machine; there it only does the last steps.
`fj survey` says when a checkout that was converted earlier needs it again.
Servers and CI that clone from GitHub keep doing so.

## The owner's own work

Nothing here is only for agents. Tell the owner after converting:

| To | Do |
|---|---|
| just push | commit on the default branch, `git push`. It goes to GitHub, and Forgejo has it within five minutes. Until then, and a `git fetch`, `git status` says "ahead" |
| open a GitHub PR | `git push github my-branch`, and open it there |
| get checks or a review first | `git push -u origin my-branch`, open a Forgejo PR, request `claude-bot` as reviewer, and add `promote/ready` when it's good |

If GitHub refuses a push because it has newer commits than Forgejo: `git pull github <default branch>`.

## The first PR

It prepares the repo for agents, and tests the workflow. Create an issue for it with `fj new`; the
owner approves it, and it goes all the way: PR, `promote/ready`, merge on GitHub, clean-up by the
bridge. Leave out what the repo already has.

- **`.worktreeinclude`**: which git-ignored files Claude Code copies into the worktree it makes for
  a subagent or a parallel session. Same syntax as `.gitignore`; only ignored files that match are
  copied. The survey lists candidates. Take what the build and tests can't do without
  (`CLAUDE.local.md`, a development `.env`), and leave out production credentials, editor files and
  anything that can be rebuilt (`node_modules`, `vendor`).
- **`CLAUDE.md`**: how to install dependencies, build, and run the tests and linters in a fresh
  worktree; the commit message style; anything that must not be touched. A subagent starts with
  only this and the issue. Don't describe the workflow here, it's in this skill. In a public repo,
  no hostnames or other details of the homelab.
- **`.forgejo/workflows/checks.yml`**, if there is a runner: see below.

If tests need fixed ports, a shared database or fixed container names, parallel worktrees will
collide. Say so in `CLAUDE.md`, and run that repo's issues one at a time.

## Checks in Forgejo

Repos start with Actions off, and PRs can then be promoted without checks. With a `.forgejo/workflows`
folder Forgejo ignores `.github/workflows` completely. Use that: put only the checks in it, triggered
by `pull_request`, and leave GitHub's workflows alone.

| GitHub workflow | In `.forgejo/workflows` |
|---|---|
| Build, lint, test | Yes. These are what gates `promote/ready` |
| Deploy, release, publish, `id-token`, registry or cloud secrets | No. The bridge's sync is a push, so they would run then too |
| `schedule`, Dependabot, stale-issue, labeler and similar | No, GitHub still runs them |
| Checks that need secrets or the GitHub API (coverage upload, PR comments) | Leave those steps out |
| `runs-on` with macOS, Windows, larger or self-hosted runners | No. The job would wait forever and block promotion |

If a check is long, move its steps into a script that both workflows call. Don't copy GitHub's
secrets into Forgejo; if a check can't run without one (a private package registry), a read-only token
is the owner's call.

Once that is merged and synced, and with the owner's OK: `fj actions on`. From then on a PR without a
green check can't be promoted. `fj actions on` refuses without a `.forgejo/workflows` folder;
`--github-workflows` overrides that for a repo whose GitHub workflows are all checks.

## Undoing it

With the owner's OK, `fj unconvert`: it archives the repo in Forgejo, which the bridge then skips, and
makes GitHub `origin` again. It refuses while PRs are open in Forgejo. Nothing is deleted: issues and
unpublished branches stay readable in the archive, and `fj convert` brings it back. Run it in the other
checkouts too.
