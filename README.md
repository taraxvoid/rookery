# rookery

<a href="https://github.com/taraxvoid/voidflow">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://img.shields.io/badge/CI-voidflow-8b8fd9?labelColor=2b2d3a&style=flat">
    <img alt="CI: voidflow" src="https://img.shields.io/badge/CI-voidflow-5a5fb8?labelColor=3a3d4d&style=flat">
  </picture>
</a>

Tiered coding-agent personas with guardrails enforced as code.

rookery is how I run coding agents on real repos: a small set of personas,
each with a fixed level of capability and a model budget to match, plus the
config and checks that keep them inside those limits. The rules live in files a
validator and CI can check, not in prompts an agent can talk itself out of.

The personas are birds. Each name says what the bird does.

```
agents/   persona definitions (Claude Code subagent format)
skills/   shared skills personas can invoke
nest/     enforcement: Claude Code permissions, digest checks, spend report
roost/    durable lessons that outlive a worktree
flocks/   per-operator deployments; ravenflight/ is the reference one
docs/     decisions (ADRs) and plans
tests/    validator, digest and report.py tests (stdlib, mock data, no accounts needed)
```

Where this is heading: Claude Code for attended development, Copilot through
GitHub Agentic Workflows for unattended chores, with rookery as the policy
layer over both. See [decision 0002](docs/decisions/0002-claude-copilot-gh-aw.md).

## Design

Four rules carry the whole system:

1. **Capability and cost scale together, by tier.** Cheap or free models get
   read-only jobs. Write access, merges and architecture calls cost more and sit
   higher up.
2. **Dispatch only goes down.** A higher tier can hand work to a lower one,
   never the reverse.
3. **Enforcement beats instructions.** Every restriction in a persona's prose
   has a matching rule in a harness that actually enforces it, and
   `validate.py` fails CI when the two disagree.
4. **Nothing happens without an explicit signal.** An agent never picks up work
   nobody flagged for it.

## Tiers

### Tier 0: read and report

Narrow single-purpose personas on cheaper models (haiku, or sonnet where
haiku tested worse). They read code,
logs and metrics and report back to whoever dispatched them. They can't edit
files, run arbitrary shell commands or change git or GitHub state.

| Bird | Job |
|---|---|
| **magpie** | scoped code questions, bug hunts, dead code, and dives from one log line or stack trace to its cause |
| **finch** | security: secrets, leaked credentials, vulnerable dependencies, and triage of scanner output (gitleaks, grype, SARIF) |
| **owl** | digests a long window (overnight logs, usage and analytics) into what moved and checked issue candidates |

Three birds, not seven: an earlier set split these jobs across shrike, wren,
kingfisher, canary and tern. A persona earns a file when something runs it
and its job needs a different tool set or model, not when its job has a
different name.

Tier-0 descriptions say "use proactively", so an attended session hands them
read-only legwork on its own. Write-capable personas (crow, raven) start their
description with "Invoke only by name", and `validate.py` holds them to it: a
user-scope subagent with a general description gets handed general work.

### Tier 1: crows

Reasoning models with real capability: edit code, open issues and PRs, call
APIs, and merge into `main` once CI passes and a cross-family review agrees.
Crows dispatch tier-0 birds for investigative legwork.

**jackdaw** is the one read-only tier-1 persona. It runs on a frontier model
(tier-1 cost) but only reviews (`readonly: true`, held to tier-0 rules by
`validate.py`). Its value is being a different model family from the author of
the work it reviews; see [`skills/council`](skills/council/SKILL.md).

### Tier 2: ravens

Architecture and orchestration. Ravens merge to `main` (which deploys a
protected `dev.` preview), promote to staging (`next.`) through the project's
release flow, and watch both after promoting. Architecture calls go through a
three-model council first.

### Tier 3: goal, not a persona

The goal tier, not live and with no persona file: CI end to end, business and
market signal, and a morning digest of what needs a human's judgment. It earns
autonomy from real lower-tier data and is reviewed before anything runs
unattended (taraxvoid/rookery#14). Until then, tier 3 is the operator.

## Enforcement

| Restriction | Where it's enforced |
|---|---|
| Tier-0 birds can't edit, run shell, dispatch or write anywhere | Each persona's Claude Code `tools:` line (no `Bash`, `Edit`, `Write`, `NotebookEdit`, `Agent` or `Task`), held there by `validate.py`. Unattended runs move to gh-aw: a read-only token, writes only through safe outputs ([0002](docs/decisions/0002-claude-copilot-gh-aw.md)) |
| Scanners for a tier-0 bird (finch's `gitleaks`, `grype`) | They run in CI or a workflow step, never as the bird. Today only `gitleaks` runs (in `nest-validate.yml`); finch reading scanner output waits on its gh-aw workflow ([0002](docs/decisions/0002-claude-copilot-gh-aw.md)) |
| Agents only run safe git commands | [`nest/claude/settings.json`](nest/claude/settings.json): an allowlist of git and `gh` commands plus deny rules for history rewrites, force pushes, pushes to `main`, hook bypasses and config changes. Run headless with `--permission-mode dontAsk` and anything off the list is refused |
| Unattended runs never wait on a prompt or write outside the working directories | [`nest/claude/unattended.json`](nest/claude/unattended.json), passed by [`scripts/claude-unattended.sh`](scripts/claude-unattended.sh), which refuses Claude Code older than 2.1.321. The write block covers `Write`, `Edit` and `NotebookEdit`, not shell commands |
| Model choice and spend per tier | Claude subagent `model:` per persona; gh-aw `engine.model` and `max-ai-credits` per workflow; vendor limits, see [Spend](#spend) |
| Persona prose and enforcement agree | [`validate.py`](validate.py), run in CI |
| `main` | Branch protection on the target repo, independent of anything here |

One thing I learned the hard way: Claude Code subagent `tools:` frontmatter
accepts `Bash(<pattern>)` but discards the pattern and grants unrestricted Bash
(reported as anthropics/claude-code#61651, closed as not planned). Syntax that
parses cleanly is not evidence it's enforced. So no read-only persona carries
`Bash` in any form in `agents/*.md`, `validate.py` rejects it, and scoped shell
access lives only where it's enforced: Claude Code's settings-level permission
rules.

## Spend

Since [decision 0002](docs/decisions/0002-claude-copilot-gh-aw.md) there are
no OpenRouter keys or guardrails to manage. Limits live with each vendor:
Copilot's premium-request budget plus gh-aw `max-ai-credits` per run, and an
Anthropic workspace spend limit for any headless Claude. The outer bound is a
merchant-locked, spend-capped virtual card per vendor.

`nest/report.py publish` pushes an amount-free containment summary (card
containment flags today; per-persona usage once taraxvoid/rookery#10 lands) to a
[voidlight](https://github.com/taraxvoid/voidlight) status endpoint. The card
counts cover only the merchants in its `CARD_MERCHANTS` list (OpenRouter and
Cloudflare today), so a card for any other vendor isn't in them. It never sends
amounts, balances or card details. `--dry-run` prints exactly what would go to
voidlight; with a Mercury token it still calls Mercury to build that summary.

Leaving OpenRouter: revoke the `rookery-tier0` and `rookery-tier1` keys and the
management key in the OpenRouter dashboard, cancel the OpenRouter card, and
drop the old keychain entries:

```sh
uvx keyring del rookery-openrouter management
uvx keyring del rookery-openrouter OPENROUTER_API_KEY_TIER0
uvx keyring del rookery-openrouter OPENROUTER_API_KEY_TIER1
```

```sh
uv run nest/report.py publish --dry-run
```

`nest/report.py.lock` pins the script's dependencies by hash, and uv installs
from it. To move them, run `uv lock --upgrade --script nest/report.py`.

## Working with GitHub

Work enters through labels and is tracked through labels: nothing is picked up
without `ready-for-agent`, a claim comment plus `agent-working` stops two tools
taking the same issue, and agent branches are `agent/<bird>/<issue>-<slug>`.
[CONVENTIONS.md](CONVENTIONS.md) has the full label set, the bar an issue must
clear to be `ready-for-agent`, and how agents escalate. Labels live in
[`.github/labels.yml`](.github/labels.yml) and sync on merge. Other repos call
the reusable `sync-labels-reusable.yml` pinned by SHA instead of copying the
files (see CONVENTIONS.md).

### Dispatch workflow

[`agent-dispatch.md`](.github/workflows/agent-dispatch.md) is a gh-aw
workflow. It runs when `ready-for-agent` is added and hands the issue to crow
on the Copilot engine. Other repos import the same rules from
[`shared/agent-dispatch.md`](.github/workflows/shared/agent-dispatch.md),
pinned to a release. [docs/agent-dispatch.md](docs/agent-dispatch.md) has the
caller, the App setup and the full list of guards. In short:

- It only runs when the person adding the label has write access **and** the
  issue's author is a repo owner, member or collaborator.
- The agent sees the issue only as gh-aw's sanitized text. Its GitHub tools
  read the repository only, and drop content whose author isn't an owner,
  member or collaborator.
- The agent job's token is read-only. Every write the agent asks for is a safe
  output, which a separate job applies after threat detection (the only other
  write is a fixed job adding `agent-working`): one draft PR on
  `agent/crow/*` with a size cap, no protected files (workflows,
  CODEOWNERS, manifests), and a comment and labels on that one issue only.
- PRs are opened as the flock's GitHub App when its secrets are set, so CI
  runs on them. Otherwise they fall back to `GITHUB_TOKEN`.

### Digests

`scripts/run-digest.sh owl <repo-path> <owner/repo>` runs the digest bird,
then a crow to triage what it found. Digests read logs and analytics that
anyone can write into, so the same rule applies as for dispatch:

- The bird runs read-only in `dontAsk` mode; nothing it reads can make it act.
- Only the digest's `issue-candidates` block reaches the crow, after
  [`nest/digest.py`](nest/digest.py) checks it: known fields, length limits, at
  most 10 entries, and the target repo set by the caller, never by the digest.
- The crow can only search, comment and file issues in that one repo. Filed
  issues carry `from-digest` and never `ready-for-agent`, so a human decides what
  becomes agent work.

It runs by hand or from cron today; a scheduled workflow is the next step.

## Roost

Worktrees are disposable; the roost isn't. Any persona above tier 0 that learns
something durable (a convention, a gotcha, a decision and why) appends it to
`roost/` before its worktree goes away, and agents read the relevant entries
before starting.

## Using it

- **Claude Code**: symlink `~/.claude/agents` to `agents/` (user scope, so every
  project sees the personas). Merge `nest/claude/settings.json` into the target
  repo's `.claude/settings.json` or pass it with `--settings`.
- **Unattended runs**: start them with `scripts/claude-unattended.sh`, which
  takes the same arguments as `claude`, checks its version and passes
  `nest/claude/unattended.json`. Don't merge that file into a repo's
  `.claude/settings.json`: Claude Code ignores `denyInsteadOfPrompting` there,
  and `blockWritesOutsideWorkingDirectories` removes `EnterWorktree` from every
  attended session in that repo. A bird that needs a scratch path outside the
  project gets it with `--add-dir`.
- **Checks**: `python3 validate.py` and `python3 -m unittest discover -s tests`.
  Both are stdlib only.

### Is a persona earning its file?

Linking `agents/` makes the personas available; it doesn't make them useful.
Three checks, cheapest first:

1. **Does it run?** `python3 scripts/persona-usage.py --days 30` counts
   subagent dispatches per type from local Claude Code transcripts. A persona
   with no runs in 30 days of normal work gets merged into another or deleted.
   The baseline before consolidation: 92 dispatches in 90 days, every one of
   them `general-purpose`, and none of the eleven birds.
2. **Does it beat the default?** For magpie and finch, hand the same five
   real questions to the persona and to a `general-purpose` subagent. Score
   right/wrong against file:line, and note turns used. Keep the persona only
   if it's as right and cheaper, or more right.
3. **Does its model fit?** If magpie on haiku loses step 2, rerun it on
   sonnet before deleting it: a model change is one frontmatter line.

Record each result as a dated entry in `roost/LEARNED.md`.

Repo-specific behavior belongs in each target repo's own `CLAUDE.md`; this repo
only holds what's shared across repos.

## Flocks

A flock is one operator's deployment: which repos it covers, its runners, its
GitHub App and its own roost entries. Start one from
[`flocks/example/`](flocks/example/flock.toml); `validate.py` checks every
`flock.toml` against the schema in [`flocks/README.md`](flocks/README.md).
[`flocks/ravenflight/`](flocks/ravenflight/README.md) is how RavenFlight runs
rookery, kept here as the worked example.

Planned work is tracked in [issues](https://github.com/taraxvoid/rookery/issues).

## License

[MIT](LICENSE)
