# 0004: Agent dispatch on gh-aw, with sanitized issue text

- Status: **accepted**
- Date: 2026-11-29
- Amends: [0002](0002-claude-copilot-gh-aw.md) (does Phase 2 step 3 of its
  plan ahead of the rest of Phase 2)
- Closes: taraxvoid/rookery#11

## Context

`agent-dispatch.yml` was a smoke test. It kept issue text away from the agent
by never giving it any: a fixed one-line edit, checked against an exact diff.
That proved the trigger but couldn't do real work, and nothing outside rookery
could reuse it. taraxvoid/voidflow wants `init --enable-agentic` to wire repos
into dispatch, so the rules have to be importable at a pinned ref.

#11 left two questions open: how the agent learns the task, and how its side
effects stay bounded once it does real work.

## Decision

- Dispatch is a gh-aw workflow. The rules are a shared component
  (`.github/workflows/shared/agent-dispatch.md`) that callers import at a
  rookery release SHA. The trigger gates stay in each caller, because gh-aw
  only lets a workflow declare its own `on:`.
- **The task comes from the issue, sanitized.** The agent gets gh-aw's
  sanitized issue text, and only when the issue's author is an owner, member
  or collaborator and the labeler has write access. GitHub tools run at
  `min-integrity: approved`. A maintainer-written task file was the other
  option. It was rejected as ceremony per task, since the author gate already
  limits who can write the text.
- **Side effects are safe outputs, not fixed steps.** One draft PR on
  `agent/crow/*`, capped in files and size, with protected files blocked. One
  comment, and two labels, on the triggering issue only. The claim label is a
  fixed job.
- **Copilot engine** for now. The operator is evaluating Copilot through the
  quota reset on 2026-11-30. Claude through Anthropic WIF (proven in
  taraxvoid/voidlife#56) is the fallback, and switching is a caller `engine:`
  change.
- **Each flock has its own GitHub App**, named in `flock.toml`. Callers pass
  its secrets with `ignore-if-missing: true`, so dispatch works before the App
  exists, but its PRs don't trigger CI.

## Consequences

- The exact-diff check is gone. The bound is now gh-aw's sandbox, threat
  detection and the safe-output limits, not "the agent can only make one
  known change". That's the point of #11, and the reason the caller's gates
  and the shared limits are documented together in `docs/agent-dispatch.md`.
- 0002's Phase 1 items 3 and 4 (an `allowed-files` refusal, and issue-text
  exposure) are now answered by this workflow's configuration rather than by a
  separate pilot. A first real run should still confirm that a protected-file
  patch is refused.
- `agent-working` stays on the issue if a run dies before crow finishes.
- The caller needs `COPILOT_GITHUB_TOKEN` on accounts without org Copilot
  billing. CONVENTIONS.md records the exception.
