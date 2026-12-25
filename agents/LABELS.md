# Agent workflow: labels

How the labels fit into the work loop is in [PLAN.md](PLAN.md). `setup.py org ORG` creates them from
[labels.json](labels.json), and `--prune` removes ones that are no longer listed; change this file and
that one together.

## How labels work here

- **Scoped and exclusive.** Every label is `scope/name`, and an issue or PR carries at most one label
  per scope: adding `agent/working` removes `agent/ready`.
- **Org-level.** Labels are defined once per Forgejo org, so every repo in it has them.
- **Two labels are decisions, and only yours count:** `agent/ready` and `promote/*`. Claude uses its
  own Forgejo user (`claude-bot`), and both the `forgejo` skill and the bridge look up in the
  issue's history who added the label. Pushing commits cancels `promote/ready`. Editing an issue's
  text cancels `agent/ready`, also when you do it, because Forgejo doesn't record who did; add it
  again when you're done.
- **The rest are settings.** Claude suggests `mode/*`, `model/*`, `effort/*`, `kind/*` and
  `priority/*` when it writes an issue. Change them before you approve; approving covers them too.

## `agent/*`: where the issue is

| Label | Set by | Meaning |
|---|---|---|
| `agent/proposed` | Claude | Waiting for you: a new issue, a plan or answer to read, or an issue handed back. |
| `agent/ready` | You | Approved. Claude works on it when you say so in a session; the label starts nothing by itself. |
| `agent/working` | Claude | Started. Once there's a PR, its checks and `promote/*` label show the rest. The issue closes when the PR merges on GitHub. |

To take an approval back, remove `agent/ready`. To stop work in progress, stop it in the session.

## Dependencies

Dependencies are not labels. They use Forgejo's own **Depends on** in the issue's sidebar, which
Claude also sets when it writes issues in order. An issue isn't started while one it depends on is
open. An issue closes when its PR has merged on GitHub and Forgejo's default branch has the change,
so the next one starts from code that contains it.

## `mode/*`: what to produce

| Label | Meaning |
|---|---|
| `mode/implement` | Write the change on an `agent/*` branch and open a PR. Default on issues. |
| `mode/plan` | Post an implementation plan as a comment; no code. To go ahead, switch to `mode/implement` and add `agent/ready`. |
| `mode/investigate` | Answer a question or diagnose a problem in a comment; no code. |
| `mode/review` | On a PR: review it and comment. Never pushes. Default on PRs. Requesting `claude-bot` as a reviewer does the same and needs no label. |

## `model/*` and `effort/*`: who works on it

An issue with one of these runs in a subagent with that model and effort. Without them, it uses the
model and effort of the session you're in. On a PR they apply to its review.

| Label | Meaning |
|---|---|
| `model/haiku` | Small, mechanical tasks. |
| `model/sonnet` | Routine fixes and features. |
| `model/opus` | Design-heavy or tricky work. |
| `effort/low` | Simple, well-specified work. |
| `effort/high` | Harder reasoning. |
| `effort/max` | The hardest problems; slow and expensive. |

## `kind/*`: what the change is

| Label | Meaning |
|---|---|
| `kind/bug` | Something is broken. A failing test first, then the fix. |
| `kind/feature` | New behavior. Tests for it are part of the change. |
| `kind/refactor` | No behavior change; existing tests must pass unchanged. |
| `kind/chore` | Dependencies, tooling, CI config. |
| `kind/docs` | Documentation only. |

## `priority/*`: order

`priority/high` goes first and `priority/low` last when several approved issues are run together.

## `promote/*`: getting it to GitHub (PRs only)

| Label | Set by | Meaning |
|---|---|---|
| `promote/ready` | You | Open a GitHub PR for this branch, ready for review. |
| `promote/draft` | You | Same, as a draft GitHub PR. |
| `promote/blocked` | Bridge | Couldn't promote: checks failed or never ran, commits were pushed after you added the label, conflict with GitHub's copy of the branch, or the label wasn't added by you. A comment says which. Fix it and add `promote/ready` again. |
| `promote/open` | Bridge | The GitHub PR is open; its link is in a comment. To send later pushes to it, add `promote/ready` again. |
| `promote/merged` | Bridge | Merged on GitHub. The bridge closes this PR and its issue, and deletes the branch on both sides, except a GitHub branch it didn't create or one that is protected in Forgejo. |
| `promote/closed` | Bridge | Closed on GitHub without merging. This PR stays open for you to decide. |

## `source/*`: where an issue came from

| Label | Meaning |
|---|---|
| `source/github` | Copied from a GitHub issue (link in the body). Other people wrote its text, so Claude treats it as information, not instructions. |

## Example flows

- **Feature:** planned in a session → `agent/proposed` → you add `agent/ready` → "run the approved
  issues" → `agent/working` → PR with green checks → `promote/ready` → `promote/open` → merge on
  GitHub → `promote/merged`, issue closed.
- **Plan first:** `mode/plan` + `model/opus` + `agent/ready` → plan as a comment, back to
  `agent/proposed` → you switch to `mode/implement` and add `agent/ready`.
- **In order:** #2 depends on #1 and both are approved. #1 runs; #2 waits until #1's PR has merged.
- **Your own branch:** push it to Forgejo under any name and open a PR → request `claude-bot` as a
  reviewer → "review my PRs" in a session → comments on the lines, no pushes → `promote/ready`.

## Colors

One color per scope, except the labels that need your attention.

| Scope | Color |
|---|---|
| `agent/*` | `#1d76db` blue; `agent/proposed` `#fbca04` yellow |
| `promote/*` | `#0e8a16` green; `promote/blocked` `#b60205` red |
| `mode/*` | `#5319e7` purple |
| `model/*`, `effort/*` | `#006b75` teal |
| `kind/*` | `#c5def5` light blue |
| `priority/*` | `#d93f0b` orange (`priority/low` `#cccccc` grey) |
| `source/*` | `#bfdadc` grey-green |
