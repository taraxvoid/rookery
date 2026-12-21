# Agent dispatch

Adding `ready-for-agent` to an issue hands it to crow, running on gh-aw's
Copilot engine. crow reads the repo, edits files and asks for a draft PR. A
separate job checks that request and opens the PR. This page covers what each
piece guards, and how another repo wires itself in.

The rules live in one shared component,
[`.github/workflows/shared/agent-dispatch.md`](../.github/workflows/shared/agent-dispatch.md).
Each repo adds a short caller workflow that imports it pinned to a rookery
release. rookery's own caller is
[`.github/workflows/agent-dispatch.md`](../.github/workflows/agent-dispatch.md).

## What happens

1. Someone with write access adds `ready-for-agent` to an issue.
2. The workflow's gates run (see below). If one fails, nothing else happens.
3. The activation job removes `ready-for-agent` and posts a status comment
   linking the run. The `claim` job adds `agent-working`. Together they are the
   claim [CONVENTIONS.md](../CONVENTIONS.md#claiming) asks for.
4. crow works in gh-aw's sandbox: the token is read-only, the firewall
   allowlist applies, and there's no git or push.
5. crow finishes with one of two outcomes:
   - a PR request, which the `safe_outputs` job checks and opens as a draft
     on `agent/crow/<issue>-<slug>`, labeled `agent-authored` and `in-review`;
   - a comment saying what it's stuck on, plus `needs-you`.
   Either way it removes `agent-working`.
6. The `ledger` job writes one decision record: a neutral check run named
   `agent-ledger` whose `output.text` is a JSON object (verdict
   `pr-opened`, `needs-you` or `none`, PR, head SHA, engine, model, AI
   credits, run id and the pinned rookery import). It goes on the PR's head,
   or on the run's commit when there is no PR. An outcome collector reads
   these later to compare engines and models (taraxvoid/voidflow#588). gh-aw
   runs this job only when threat detection passed, so a run stopped by
   detection leaves no record.

## What guards what

| Risk | Guard | Where |
|---|---|---|
| A stranger's issue steers the agent | The run is skipped unless the issue's author is `OWNER`, `MEMBER` or `COLLABORATOR` | caller `on.skip-author-associations` |
| Someone without write access dispatches | Only `admin`, `maintainer` and `write` can trigger the run | caller `on.roles` |
| A manual run skips the author check | Runs only on the label event; `label_command`'s added `workflow_dispatch` never activates | caller `if:` |
| `no-agents` is ignored | `no-agents` on the issue skips the run | caller `if:` |
| Issue text smuggles links or markup | The agent sees the issue only through gh-aw's sanitized text, which redacts links outside the allowed domains, and the prompt tells it to treat the issue as data | shared body, `steps.sanitized.outputs.text` |
| The agent reads the raw issue or its comments | No `issues` or `pull_requests` toolset, so no tool returns them | shared `tools.github.toolsets: [repos]` |
| Repo content from outsiders reaches the agent | GitHub tools drop content whose author isn't an owner, member or collaborator. This goes by association, not live permission, so a read-only org member still passes | shared `tools.github.min-integrity: approved` |
| The agent writes somewhere it shouldn't | The agent job's token is read-only; every write it asks for is a safe output, applied by a separate job after threat detection. The only other write is the fixed `claim` job's label | gh-aw |
| The PR touches workflows, CODEOWNERS, manifests or agent instructions | Refused outright by gh-aw's list (`.github/`, CODEOWNERS, Node, Python, Go and other manifests, `AGENTS.md`). `CLAUDE.md`, `.claude/`, `Cargo.toml` and `Cargo.lock` are stripped from the patch | shared `protected-files: blocked`, `excluded-files` |
| The PR is too big or on the wrong branch | At most 20 files and 256 KB, on `agent/crow/*` only, as a draft | shared `create-pull-request` |
| The agent labels or comments freely | One comment, `needs-you` added, `agent-working` removed, all on the triggering issue only | shared `add-comment`, `add-labels`, `remove-labels` |
| A decision goes unrecorded, or the agent writes its own record | The fixed `ledger` job writes the `agent-ledger` check run with `checks: write` and read-only access otherwise; the agent has no checks permission | shared `jobs.ledger` |
| A run eats the budget | `max-ai-credits` per run and per day, plus a 30-minute timeout | caller |

The gates sit in the caller because gh-aw only lets a workflow declare its own
trigger. Copy them as written. A caller that drops one is no longer covered by
this table.

Known gap: if a run fails before crow finishes, `agent-working` stays on the
issue. Remove it by hand before re-adding `ready-for-agent`.

## Wiring a repo in

Prerequisites:

- The shared labels, through the reusable label sync
  ([CONVENTIONS.md](../CONVENTIONS.md#labels)). The workflow uses
  `ready-for-agent`, `no-agents`, `agent-working`, `needs-you`, `in-review` and
  `agent-authored`.
- The gh-aw CLI at the version rookery compiles with (see the header of
  `.github/workflows/agent-dispatch.lock.yml`):
  `gh extension install github/gh-aw --pin v1.2.2`
- Copilot inference. There are two ways:
  - On an org with a Copilot subscription and centralized billing, add
    `copilot-requests: write` to the caller's `permissions:`.
  - Otherwise, set a `COPILOT_GITHUB_TOKEN` secret holding a fine-grained
    token that has only the Copilot Requests permission. It pays for
    inference and nothing else: the agent's GitHub access still runs through
    the read-only token and safe outputs.
- Optional: the flock's GitHub App (next section). Without it, PRs are opened
  as `github-actions[bot]` and don't trigger CI.

Add `.github/workflows/agent-dispatch.md`. The model is `claude-sonnet-5.5`
because Copilot's GPT models are `/responses`-only and return 502 under
gh-aw (taraxvoid/voidlife#70, #71); taraxvoid/rookery#53 replaces the
Copilot engine.

```markdown
---
description: Hands an issue labeled ready-for-agent to crow (rookery agent dispatch).
on:
  label_command:
    name: ready-for-agent
    events: [issues]
  skip-author-associations:
    issues: [contributor, first_time_contributor, first_timer, mannequin, none]
  status-comment: true
  roles: [admin, maintainer, write]
if: "github.event_name == 'issues' && !contains(github.event.issue.labels.*.name, 'no-agents')"

permissions:
  contents: read
  issues: read
  pull-requests: read

imports:
  - taraxvoid/rookery/.github/workflows/shared/agent-dispatch.md@<sha> # vX.Y.Z

engine:
  id: copilot
  model: claude-sonnet-5.5

concurrency:
  group: agent-dispatch-${{ github.event.issue.number }}
  cancel-in-progress: false

timeout-minutes: 30
strict: true
max-ai-credits: 200
max-daily-ai-credits: 600

safe-outputs:
  github-app:
    client-id: ${{ vars.AGENTS_BOT_CLIENT_ID }}
    private-key: ${{ secrets.AGENTS_BOT_APP_PRIVATE_KEY }}
    ignore-if-missing: true
---

Work the triggering issue as the imported instructions describe.
```

Then:

1. Pin `<sha>` to a rookery release commit and put its tag in the comment, as
   for the label sync.
2. Use the variable and secret names from your flock's `flock.toml`
   `[github_app]` table: the client ID is a variable (`vars.`), the private
   key a secret (`secrets.`).
3. Run `gh aw compile --strict` and commit the `.lock.yml` along with
   `.github/aw/`, which holds the cached import and gh-aw's action pins.
4. Optional: pass `with: {max-patch-files: N, max-patch-size: KB}` on the
   import to change the PR size cap.

## The flock's GitHub App

Agent PRs opened with `GITHUB_TOKEN` don't trigger other workflows (GitHub's
recursion guard), so CI never runs on them, and they carry no bot identity.
Each flock gets its own App for this, kept separate from any release App so
the two credentials sit in separate trust domains.
[`flocks/ravenflight/README.md`](../flocks/ravenflight/README.md#github-app)
is the worked example.

1. Create the App under the account that owns the repos: org Settings or your
   personal Settings, then Developer settings, then GitHub Apps, then New
   GitHub App.
2. Turn the webhook **off**. The App only mints installation tokens inside
   workflows.
3. Repository permissions: Contents, Pull requests and Issues, each read and
   write. Metadata read-only is added automatically.
4. Installable "Only on this account". An App can only be installed on the
   account that owns it, so repos split across a personal account and an org
   need either an App per account or an App that can be installed on any
   account.
5. Install it on the repos in `flock.toml`, or on all repositories.
6. Generate a private key and keep it out of chat and screen shares.
7. Add the client ID as an Actions variable and the private key as an
   Actions secret, named as in `flock.toml`. A client ID isn't secret. Org
   variables and secrets only reach the org's own repos.
8. Set `status = "live"` in `flock.toml`.

gh-aw mints a short-lived installation token in the `safe_outputs` job and
scopes it to what each output needs. The agent never sees it. With
`ignore-if-missing: true`, a repo without the secrets falls back to
`GITHUB_TOKEN`, so the App can be added later without editing the caller.
