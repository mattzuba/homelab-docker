# Converting a repo to the Forgejo workflow

Takes a repo that lives on GitHub and puts Forgejo in front of it. GitHub keeps everything it has
(issues, PRs, releases, secrets, collaborators); nothing there is changed or moved. Each step can be
undone (see the end).

Do one repo at a time. Survey it, tell the owner what you found and what you'd do about it, and get
an OK before step 1.

## Survey

Run `fj survey` in the repo's checkout. It only reads. Also check, with `gh` if it's signed in:
`gh repo view --json isFork,visibility,defaultBranchRef,owner` and `gh pr list`.

**Don't convert it if:**
- It's a **fork you use to contribute upstream**, or someone else's repo. The bridge opens PRs in
  the repo itself, not in its parent.
- It's archived or you no longer change it.
- Its GitHub owner has no Forgejo org yet. Each org maps to one GitHub account, and the bridge knows
  two (`PERSONAL_*` and `COMPANY_*` in `agents/.env`). A third owner needs a change to the bridge.

**Sort out first:**

| Found | What to do |
|---|---|
| Uncommitted files, stashes, unpushed branches | Owner decides. They survive the conversion, but unpushed work on the default branch can't be pushed to either side afterwards: move it to an `agent/*` branch |
| LFS | Not synced; a checkout from Forgejo gets pointer files. Don't convert until that's solved |
| Long-lived branches besides the default one (releases, `develop`) | Only the default branch is synced and PRs only target it. Fine if work never targets the others |
| Submodules with relative URLs | They would resolve on Forgejo. Make them absolute, or convert those repos too |
| Packed size over 100 MB | The first sync may fail with HTTP 413 behind a proxy. See the notes in `agents/README.md` |
| Signed commits required on GitHub (branch rules) | The bridge's pushes would be refused; agent commits aren't signed |
| People or bots that push to GitHub's default branch | Fine. It reaches Forgejo within five minutes |
| Open GitHub PRs | Finish them on GitHub as before. New work starts in Forgejo |

**Workflows.** Without a `.forgejo/workflows` folder, Forgejo runs everything in
`.github/workflows`, unchanged. Go through the survey's list and put each one in a group:

| Workflow | On Forgejo |
|---|---|
| Build, lint, test on `push` or `pull_request` | Keep. These are the checks that gate `promote/ready` |
| Deploy, release, publish, `id-token`, registry or cloud secrets | Turn off in Forgejo. The sync to the default branch is a push, so they'd run there too, without secrets, and fail |
| `schedule`, Dependabot, stale-issue, labeler and similar | Turn off in Forgejo; GitHub still runs them |
| Checks that need secrets or the GitHub API (coverage upload, PR comments) | They fail or misbehave and would block promotion. Turn off, or guard the step with `if: github.server_url == 'https://github.com'` |
| `runs-on` with macOS, Windows, larger or self-hosted runners | No runner has that label, so the job waits forever and blocks promotion. Turn off |

Don't copy GitHub's secrets into Forgejo. If a check can't run without one (a private package
registry), a read-only token is the owner's call. If only some jobs in a workflow fit, a
`.forgejo/workflows` folder replaces `.github/workflows` completely on Forgejo; it's a copy to
maintain, so prefer turning workflows off.

If a workflow triggers on both `push` (no branch filter) and `pull_request`, every PR runs it twice.
Limiting `push` to the default branch helps on GitHub as well.

## 1. Let the bridge reach it (owner)

On GitHub, Settings > Developer settings > Fine-grained tokens, add the repo to the bridge's token.
Choosing "All repositories" saves this step for every later repo, but lets that token write to all
of them. Do this before step 2, or the bridge sends an alert about a repo it can't see.

## 2. Create it in Forgejo (owner's token)

The name must be the same as on GitHub. From the homelab checkout, in a terminal:

```sh
.claude/lib/hl-secret set forgejo-token
agents/setup.py repo ORG/NAME --default-branch BRANCH --no-actions
.claude/lib/hl-secret clear forgejo-token
```

Leave out `--no-actions` when there is a runner and the repo has workflows. With Actions on, a PR
without any check can't be promoted by label; with Actions off it can. The command can be run again
to switch.

Within five minutes the bridge fills it. Check that both sides are at the same commit:

```sh
git ls-remote https://github.com/OWNER/NAME.git HEAD
fj status -R ORG/NAME        # "at <commit>"; EMPTY means not synced yet
```

Then, with Actions on, turn off the workflows from the survey: Forgejo > the repo > Actions > pick
the workflow > "..." > Disable. The first sync may already have started some; cancel those.

## 3. Point the checkout at Forgejo

In every checkout of the repo, on each machine. Renaming keeps what local branches track:

```sh
git remote rename origin github
git remote set-url --push github no_push
git remote add origin git@FORGEJO_SSH_HOST:ORG/NAME.git
git fetch origin
git remote set-head origin --auto
git branch --set-upstream-to=origin/BRANCH BRANCH
```

- `no_push` makes an accidental `git push github` fail. Leave that line out only if the owner wants
  to be able to push to GitHub directly.
- If there's already a remote called `github`, look at it first.
- `gh` may ask which repo it should use: `gh repo set-default OWNER/NAME`.
- Existing worktrees share the remotes and need nothing.
- Servers and CI that clone from GitHub keep doing so.

## 4. Prepare the repo for agents

These go in as the repo's first PR through the new workflow, which also tests it. Leave out what the
repo already has.

- **`.worktreeinclude`**: which git-ignored files Claude Code copies into the worktree it makes for
  a subagent or a parallel session. Same syntax as `.gitignore`; only ignored files that match are
  copied. The survey lists candidates. Take what the build and tests can't do without
  (`CLAUDE.local.md`, a development `.env`), and leave out production credentials, editor files and
  anything that can be rebuilt (`node_modules`, `vendor`).
- **`CLAUDE.md`**: how to install dependencies, build, and run the tests and linters in a fresh
  worktree; the commit message style; anything that must not be touched. A subagent starts with
  only this and the issue. Don't describe the workflow here, it's in this skill. In a public repo,
  no hostnames or other details of the homelab.
- **A checks workflow**, if there is none and there is a runner: `.github/workflows/checks.yml` on
  `pull_request`, running what `CLAUDE.md` says to run. It works on GitHub too.

If tests need fixed ports, a shared database or fixed container names, parallel worktrees will
collide. Say so in `CLAUDE.md`, and run that repo's issues one at a time.

## 5. Try it

1. `fj status`: bot user, `labels ok`, the right default branch, the GitHub remote.
2. Create an issue for step 4 with `fj new`. The owner approves it and says go.
3. Take it all the way: PR, checks, `promote/ready`, merge on GitHub. The bridge should then close
   the PR and issue and delete the branches.

Changing `.github/workflows` in that PR also shows that the bridge's token has the Workflows
permission.

## Undoing it

```sh
git remote remove origin
git remote rename github origin
git remote set-url --push origin git@github.com:OWNER/NAME.git
git branch --set-upstream-to=origin/BRANCH BRANCH
```

Then archive the repo in Forgejo (its settings, or delete it). The bridge skips archived repos.
Publish or drop open `agent/*` branches first: they exist only in Forgejo.
