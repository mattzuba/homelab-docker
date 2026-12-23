# Agent harness: labels

How the labels fit into the work loop is in [PLAN.md](PLAN.md). `setup.py` creates them from
[labels.json](labels.json); change both files together. Nothing acts on them until phases 3 and 4.

## How labels work here

- **Scoped and exclusive.** Every label is `scope/name`. Each scope is created as an exclusive
  scope in Forgejo, so an issue or PR carries at most one label per scope; adding `agent/done`
  removes `agent/working`.
- **Org-level.** Labels are defined once per Forgejo org (personal and company) so every repo has
  them. A setup script creates them from a definition file, idempotently, in both orgs.
- **Who sets them.** *You* labels are instructions. *Dispatcher* and *Bridge* labels show state;
  you can read them but shouldn't set them. The dispatcher and bridge act only on instruction
  labels that **your** account added, checked in the issue's history, so nobody else (and no
  agent) can start or promote work.
- **Defaults.** A missing modifier means the default: `mode/implement` on issues, `model/sonnet`,
  medium effort, normal priority.
- **Issue or PR.** State labels sit on the issue until the agent opens a PR, then move to the PR.
  Modifiers are copied to the PR at the same time.

## `agent/*`: the agent's state

| Label | Set by | Meaning |
|---|---|---|
| `agent/ready` | You | Hand this to an agent. The trigger for every run. Re-add it to retry after `agent/failed`. |
| `agent/waiting-deps` | Dispatcher | Ready, but it depends on issues that are still open (see [Dependencies](#dependencies)). Moves to `agent/queued` on its own once they close. |
| `agent/queued` | Dispatcher | Accepted; waiting for a runner slot or for usage limits. |
| `agent/working` | Dispatcher | A job is running. The job link is in a comment. |
| `agent/waiting-ci` | Dispatcher | The agent pushed and exited; Forgejo checks are running. |
| `agent/needs-input` | Dispatcher | The agent asked you something in a comment. Your reply starts the next run. |
| `agent/paused` | Dispatcher | Hit a Claude usage limit. Retries on its own after the reset. |
| `agent/done` | Dispatcher | Checks are green; ready for your review. |
| `agent/failed` | Dispatcher | Gave up: checks still red after 2 fix attempts, or a turn, budget or job limit, or an error. A comment says which. |

To stop an agent, remove its `agent/*` label: a running job then discards its work when it
finishes. To stop it at once, also cancel the run in Forgejo (its API has no cancel call).

## Dependencies

Dependencies are not labels. They use Forgejo's own issue dependencies: on the issue that has to
wait, add the other one under **Depends on** in the sidebar. Forgejo shows the link on both
issues (the other one shows **Blocks**), and it works across repos.

- **Before starting**, the dispatcher reads an issue's dependencies from the API. If any of them
  is still open, it sets `agent/waiting-deps` and comments with the list. It checks again on
  every poll and moves the issue to `agent/queued` once all of them are closed.
- **"Closed" means merged on GitHub.** An issue closes when the bridge sees its GitHub PR merge,
  and by then the change is in Forgejo's `main`. The waiting issue therefore branches from code
  that already contains the change it depends on. A dependency that's `agent/done` or
  `promote/open` still counts as open.
- **The dispatcher doesn't start the other issues for you.** If one of them has no `agent/*`
  label, the waiting issue simply waits; the comment names it so you can see why.
- **Priority is inherited.** If a `priority/high` issue is waiting on others, the dispatcher
  treats those as high priority too.
- **Cycles.** If issues depend on each other in a loop, the dispatcher sets `agent/failed` on the
  one you just marked ready and names the loop in a comment.

Waiting for the GitHub merge is the safe default but can be slow when GitHub review takes days.
A later option is stacking: the waiting issue branches from its dependency's agent branch as soon
as that one is `agent/done`. That makes promotion harder (GitHub PRs based on other PRs, and
rebasing after squash merges), so it isn't planned yet.

## `mode/*`: what kind of job

| Label | Set by | Meaning |
|---|---|---|
| `mode/implement` | You | Default on issues. Write the change on an `agent/*` branch and open a PR. |
| `mode/plan` | You | Post an implementation plan as a comment; no code, no branch. To go ahead, switch to `mode/implement` and add `agent/ready`. |
| `mode/investigate` | You | Answer a question or diagnose a problem in a comment; no code. |
| `mode/review` | You | On a PR (yours or an agent's): review it and comment. Never pushes. |

Each mode has its own tool list, turn limit and budget cap.

## `model/*` and `effort/*`: how hard it thinks

| Label | Set by | Meaning |
|---|---|---|
| `model/haiku` | You | Small, mechanical tasks. |
| `model/sonnet` | You | Default. Routine fixes, features and CI repairs. |
| `model/opus` | You | Design-heavy or tricky work, and most `mode/plan` jobs. |
| `effort/low` | You | Simple, well-specified work. |
| `effort/high` | You | Harder reasoning. Default is medium (no label). |
| `effort/max` | You | The hardest problems; slow and expensive. |

Set these before `agent/ready`. Changing either mid-work makes the next run start fresh from the
handoff comment instead of resuming, because the prompt cache doesn't carry across a model or
effort change.

## `budget/*`: limits

| Label | Set by | Meaning |
|---|---|---|
| `budget/extended` | You | Raises the mode's turn limit and budget cap for a large task. |

## `promote/*`: getting it to GitHub (PRs only)

| Label | Set by | Meaning |
|---|---|---|
| `promote/ready` | You | Open a GitHub PR for this branch, ready for review. |
| `promote/draft` | You | Same, as a draft GitHub PR. |
| `promote/blocked` | Bridge | Couldn't promote: checks failed or never ran, commits were pushed after you added the label, conflict with GitHub's copy of the branch, or the label wasn't added by you. A comment says which. Fix it and add `promote/ready` again. |
| `promote/open` | Bridge | The GitHub PR is open; its link is in a comment. To send later pushes to it, add `promote/ready` again (later phase: forwarded automatically). |
| `promote/merged` | Bridge | Merged on GitHub. The bridge closes this PR and its issue, and deletes the branch on both sides. |
| `promote/closed` | Bridge | Closed on GitHub without merging. This PR stays open for you to decide. |

## `kind/*`: what the change is

Optional. Shapes the agent's instructions and helps you sort issues.

| Label | Set by | Meaning |
|---|---|---|
| `kind/bug` | You | Something is broken. The agent writes a failing test first, then the fix. |
| `kind/feature` | You | New behavior. Tests for it are part of the change. |
| `kind/refactor` | You | No behavior change; existing tests must pass unchanged. |
| `kind/chore` | You | Dependencies, tooling, CI config. |
| `kind/docs` | You | Documentation only. Checks still run. |

## `priority/*`: queue order

| Label | Set by | Meaning |
|---|---|---|
| `priority/high` | You | Goes to the front of the queue. |
| `priority/low` | You | Runs only when nothing else is waiting. Default is normal (no label). |

## `source/*`: where an issue came from

| Label | Set by | Meaning |
|---|---|---|
| `source/github` | Bridge | Imported from a GitHub issue (link in the body). Its text was written by other people, so the dispatcher passes it to the agent as data, not as instructions. |

## Triggers that aren't labels

| You do | What happens |
|---|---|
| Comment `@claude <instructions>` on an issue or PR | A new run with your comment as the instruction, using the item's current labels. Works when the state is `agent/done`, `agent/needs-input`, `agent/failed` or none. |
| Reply on an `agent/needs-input` item | The next run starts with your reply. |
| Submit a "request changes" review on an agent PR | A run that addresses the review's comments. |
| Remove the `agent/*` label | A running job discards its work when it finishes. |

Comments and reviews from any account other than yours are ignored as triggers.

## Example flows

- **Bug fix:** `kind/bug` + `agent/ready` → `queued` → `working` → `waiting-ci` → `done` → you
  review → `promote/ready` → `promote/open` → `promote/merged`.
- **Plan first:** `mode/plan` + `model/opus` + `agent/ready` → plan comment → you reply or edit →
  switch to `mode/implement` + `agent/ready`.
- **Dependent issues:** #2 depends on #1, and both get `agent/ready`. #1 runs; #2 sits in
  `agent/waiting-deps`. When #1's GitHub PR merges, the bridge closes #1, `main` syncs, and #2
  moves to `agent/queued` and starts from the new `main`.
- **Second opinion on your own PR:** `mode/review` + `agent/ready` on the PR → review comments,
  no pushes.
- **CI fix loop:** `waiting-ci` with red checks → `working` (fix attempt) → `waiting-ci` → after
  2 failed attempts, `agent/failed` and an ntfy alert.

## Colors

One color per scope, except the labels that need your attention.

| Scope | Color |
|---|---|
| `agent/*` | `#1d76db` blue; `agent/needs-input` `#fbca04` yellow; `agent/failed` `#b60205` red |
| `promote/*` | `#0e8a16` green; `promote/blocked` `#b60205` red |
| `mode/*` | `#5319e7` purple |
| `model/*`, `effort/*`, `budget/*` | `#006b75` teal |
| `kind/*` | `#c5def5` light blue |
| `priority/*` | `#d93f0b` orange (`priority/low` `#cccccc` grey) |
| `source/*` | `#bfdadc` grey-green |
