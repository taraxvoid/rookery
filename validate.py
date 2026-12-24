#!/usr/bin/env python3
"""Validate agents/*.md frontmatter and the shared Claude Code permissions in
nest/claude/settings.json.
No dependencies: parses frontmatter by hand.

Checks:
- required fields present (name, tier, description, model)
- name matches the filename
- tier is 0-3
- read-only personas never carry write/edit/orchestration capability in their
  Claude Code tools: frontmatter, and must set tools: explicitly. Read-only means tier 0, or any tier with `readonly: true`: tier tracks
  model cost, readonly tracks capability (e.g. jackdaw: tier 1, read-only)
- read-only personas never carry Bash in any form in agents/*.md. Claude Code's
  subagent tools: frontmatter parses `Bash(<pattern>)` but discards the
  parenthetical (anthropics/claude-code#61651, closed as not planned), so a
  "scoped" entry is unrestricted Bash there. A read-only bird that needs a
  scanner gets its output handed to it (CI, or a gh-aw step) instead.
- nest/claude/settings.json never allows git or gh wholesale, and keeps the
  deny rules that stop history rewrites, force pushes, pushes to main and
  hook bypasses. Settings-level rules are enforced, and subagents inherit them.
- nest/claude/unattended.json turns on every key in REQUIRED_UNATTENDED, and
  every `claude` run in scripts/*.sh passes a --settings file and sits behind
  a Claude Code version floor of at least MIN_UNATTENDED_CLAUDE. Older
  versions ignore the keys without a warning.
- every repo-relative file path in a tracked *.md (in backticks or a markdown
  link) resolves to a real file. Stale references survived two manual
  cleanups; re-reading prose doesn't catch them, so it has to be mechanical.
  docs/plans/ and docs/decisions/ are skipped: a plan names files that don't
  exist yet, and an ADR is history.
- write-capable personas (not read-only) start their description with
  "Invoke only by name". With agents/ linked as user-scope subagents, Claude
  Code picks a subagent from its description, so a description that sounds
  like general implementation work gets handed general implementation work.
  This steers the router; it is not enforcement. Enforcement is still
  nest/claude/settings.json and the target repo's branch protection.
- every flocks/<name>/ has a README.md and a flock.toml that matches the
  schema (no unknown keys, repos as owner/name), and at least one flock
  exists.
"""

import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).parent
AGENTS_DIR = ROOT / "agents"
CLAUDE_SETTINGS = ROOT / "nest" / "claude" / "settings.json"
UNATTENDED_SETTINGS = ROOT / "nest" / "claude" / "unattended.json"
SCRIPTS_DIR = ROOT / "scripts"
FLOCKS_DIR = ROOT / "flocks"
# Plans name files that don't exist yet, and decisions record files that
# have since gone (nest/kilo/, nest/spend.py), so the link check skips both.
LINK_CHECK_SKIP = (ROOT / "docs" / "plans", ROOT / "docs" / "decisions")
# flock.toml schema: key -> (type, required). Unknown keys fail, so a typo
# can't silently drop a setting.
FLOCK_KEYS = {"name": (str, True), "operator": (str, True), "repos": (list, True), "runners": (dict, False), "github_app": (dict, False)}
FLOCK_RUNNER_KEYS = {"self_hosted": bool, "label": str}
FLOCK_APP_KEYS = {"name": str, "client_id_variable": str, "private_key_secret": str, "status": str}
_REPO_SLUG = re.compile(r"^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$")
# Backtick spans and link targets that look like a path this repo owns.
_REPO_TOP_LEVEL = ("agents/", "nest/", "roost/", "skills/", "tests/", "flocks/", "docs/", ".github/", "../")
_PATH_LIKE = re.compile(r"`([^`\s]+/[^`\s]+)`|\]\(([^)\s]+)\)")
REQUIRED_FIELDS = ("name", "tier", "description", "model")
DISALLOWED_FOR_READONLY = ("Edit", "Write", "NotebookEdit", "Task")
EXPLICIT_ONLY_PREFIX = "Invoke only by name"
# Allow rules that would hand an agent a whole command family.
TOO_BROAD_ALLOW = ("Bash", "Bash(*)", "Bash(git *)", "Bash(git*)", "Bash(gh *)", "Bash(gh*)", "Bash(git push *)", "Bash(gh api *)")
# Deny rules the safe-git policy depends on. Removing one fails CI.
REQUIRED_DENY = (
    "Bash(git push --force*)",
    "Bash(git push * --force*)",
    "Bash(git push -f*)",
    "Bash(git push * -f*)",
    "Bash(git push *+*)",
    "Bash(git push *:*)",
    "Bash(git push * main)",
    "Bash(git push * HEAD*)",
    "Bash(git * --no-verify*)",
    "Bash(git -c *)",
    "Bash(git config *)",
    "Bash(git reset --hard*)",
    "Bash(git clean *)",
    "Bash(git rebase *)",
    "Bash(git filter-branch *)",
    "Bash(git filter-repo *)",
    "Bash(gh pr merge * --admin*)",
)
# Settings an unattended run depends on. They live in their own file, passed
# with --settings: denyInsteadOfPrompting is ignored in a repo's
# .claude/settings.json, and blockWritesOutsideWorkingDirectories takes
# EnterWorktree away from attended sessions.
REQUIRED_UNATTENDED = ("blockWritesOutsideWorkingDirectories", "denyInsteadOfPrompting")
MIN_UNATTENDED_CLAUDE = (2, 1, 321)
_MIN_CLAUDE = re.compile(r'^min_claude="(\d+)\.(\d+)\.(\d+)"$', re.MULTILINE)
# A `claude` run: the command at the start of a line, after VAR=value
# assignments, or inside $(...). `claude --version` isn't a run.
_CLAUDE_RUN = re.compile(r'(?:^|\$\()[ \t]*(?:\w+=\S+[ \t]+)*claude[ \t]+(?!--version)', re.MULTILINE)


def parse_frontmatter(text: str) -> dict[str, str]:
    match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    if not match:
        return {}
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if not line or line.startswith(" ") or line.startswith("#"):
            continue
        key, _, value = line.partition(":")
        if _:
            value = value.strip()
            if not value.startswith(('"', "'")):
                value = re.sub(r"\s+#.*$", "", value)  # YAML inline comment
            fields[key.strip()] = value.strip('"')
    return fields


def has_any_bash(tools: str) -> bool:
    # Bare "Bash" and "Bash(<pattern>)" are both disallowed for read-only
    # personas in agents/*.md: Claude Code reads this tools: line as subagent
    # config and doesn't enforce the parenthetical, so a "scoped" entry there
    # is indistinguishable from unrestricted Bash.
    return bool(re.search(r"\bBash\b", tools))


def is_readonly(fields: dict[str, str]) -> bool:
    return fields.get("tier") == "0" or fields.get("readonly") == "true"


def check_file(path: Path) -> list[str]:
    errors = []
    fields = parse_frontmatter(path.read_text())

    for field in REQUIRED_FIELDS:
        if field not in fields:
            errors.append(f"{path.name}: missing required field '{field}'")

    if "name" in fields and fields["name"] != path.stem:
        errors.append(
            f"{path.name}: frontmatter name '{fields['name']}' != filename '{path.stem}'"
        )

    tier = fields.get("tier")
    if tier not in ("0", "1", "2", "3"):
        errors.append(f"{path.name}: tier must be 0-3, got {tier!r}")

    if fields.get("readonly", "false") not in ("true", "false"):
        errors.append(f"{path.name}: readonly must be true or false, got {fields['readonly']!r}")

    if is_readonly(fields):
        tools = fields.get("tools")
        if not tools:
            errors.append(
                f"{path.name}: read-only persona must set 'tools:' explicitly (no implicit full access)"
            )
        else:
            if has_any_bash(tools):
                errors.append(
                    f"{path.name}: read-only persona must not have Bash in agents/*.md tools: "
                    "(unenforceable there even scoped: anthropics/claude-code#61651)"
                )
            for disallowed in DISALLOWED_FOR_READONLY:
                if disallowed in tools:
                    errors.append(
                        f"{path.name}: read-only persona must not have '{disallowed}' in tools"
                    )

    elif not fields.get("description", "").startswith(EXPLICIT_ONLY_PREFIX):
        errors.append(
            f"{path.name}: write-capable persona's description must start with "
            f"{EXPLICIT_ONLY_PREFIX!r} so it isn't auto-delegated (README rule 4)"
        )

    return errors


def check_claude_settings(path: Path) -> list[str]:
    try:
        permissions = json.loads(path.read_text()).get("permissions", {})
    except json.JSONDecodeError as e:
        return [f"claude/{path.name}: invalid JSON — {e}"]

    errors = []
    allow, deny = permissions.get("allow", []), set(permissions.get("deny", []))
    for rule in allow:
        if rule in TOO_BROAD_ALLOW:
            errors.append(f"claude/{path.name}: allow rule {rule!r} grants a whole command family")
    for rule in REQUIRED_DENY:
        if rule not in deny:
            errors.append(f"claude/{path.name}: missing required deny rule {rule!r}")
    return errors


def check_unattended_settings(path: Path) -> list[str]:
    try:
        permissions = json.loads(path.read_text()).get("permissions", {})
    except json.JSONDecodeError as e:
        return [f"claude/{path.name}: invalid JSON: {e}"]
    return [
        f"claude/{path.name}: permissions.{key} must be true"
        for key in REQUIRED_UNATTENDED
        if permissions.get(key) is not True
    ]


def check_unattended_script(path: Path) -> list[str]:
    # Join continuation lines so each command is one line.
    text = path.read_text().replace("\\\n", " ")
    runs = [text[m.start():].lstrip("\n").split("\n", 1)[0] for m in _CLAUDE_RUN.finditer(text)]
    if not runs:
        return []

    errors = []
    where = f"scripts/{path.name}"
    floor = _MIN_CLAUDE.search(text)
    wanted = ".".join(map(str, MIN_UNATTENDED_CLAUDE))
    if not floor or tuple(map(int, floor.groups())) < MIN_UNATTENDED_CLAUDE:
        errors.append(f"{where}: runs claude without min_claude set to {wanted} or later")
    if UNATTENDED_SETTINGS.name not in text or any("--settings " not in run for run in runs):
        errors.append(f"{where}: every claude run must pass nest/claude/{UNATTENDED_SETTINGS.name} with --settings")
    return errors


def looks_like_repo_file(candidate: str) -> bool:
    if "*" in candidate or "<" in candidate or "://" in candidate:
        return False  # glob, <placeholder> or URL
    if not candidate.startswith(_REPO_TOP_LEVEL):
        return False
    basename = candidate.split("#", 1)[0].rstrip("/").rsplit("/", 1)[-1]
    return "." in basename  # names a file, not a directory


def check_links(path: Path) -> list[str]:
    errors = []
    for match in _PATH_LIKE.finditer(path.read_text()):
        candidate = match.group(1) or match.group(2)
        if not looks_like_repo_file(candidate):
            continue
        # Docs at the root write paths from the root; nested docs write them
        # relative to themselves. Accept either, as long as it stays in the repo.
        bare = candidate.split("#", 1)[0]
        targets = {(path.parent / bare).resolve(), (ROOT / bare).resolve()}
        inside = [t for t in targets if t.is_relative_to(ROOT.resolve())]
        if inside and not any(t.exists() for t in inside):
            errors.append(f"{path.relative_to(ROOT)}: '{candidate}' doesn't resolve to a file")
    return errors


def check_flock(flock_dir: Path) -> list[str]:
    where = f"flocks/{flock_dir.name}"
    config_path = flock_dir / "flock.toml"
    if not config_path.exists():
        return [f"{where}: missing flock.toml"]
    try:
        config = tomllib.loads(config_path.read_text())
    except tomllib.TOMLDecodeError as e:
        return [f"{where}/flock.toml: invalid TOML: {e}"]

    errors = []
    if not (flock_dir / "README.md").exists():
        errors.append(f"{where}: missing README.md")
    for key in sorted(set(config) - set(FLOCK_KEYS)):
        errors.append(f"{where}/flock.toml: unknown key {key!r}")
    for key, (kind, required) in FLOCK_KEYS.items():
        if key not in config:
            if required:
                errors.append(f"{where}/flock.toml: missing required key {key!r}")
        elif not isinstance(config[key], kind):
            errors.append(f"{where}/flock.toml: {key} must be a {kind.__name__}")
    if isinstance(config.get("name"), str) and config["name"] != flock_dir.name:
        errors.append(f"{where}/flock.toml: name {config['name']!r} != directory {flock_dir.name!r}")

    repos = config.get("repos")
    if isinstance(repos, list):
        if not repos:
            errors.append(f"{where}/flock.toml: repos must not be empty")
        for repo in repos:
            if not isinstance(repo, str) or not _REPO_SLUG.match(repo):
                errors.append(f"{where}/flock.toml: repo {repo!r} must be 'owner/name'")
        if len(set(map(str, repos))) != len(repos):
            errors.append(f"{where}/flock.toml: repos has duplicates")

    for table, schema in (("runners", FLOCK_RUNNER_KEYS), ("github_app", FLOCK_APP_KEYS)):
        section = config.get(table)
        if not isinstance(section, dict):
            continue
        for key, value in section.items():
            if key not in schema:
                errors.append(f"{where}/flock.toml: unknown key {table}.{key}")
            elif not isinstance(value, schema[key]):
                errors.append(f"{where}/flock.toml: {table}.{key} must be a {schema[key].__name__}")
    return errors


def main() -> int:
    all_errors = []

    # A validator that can silently check nothing is worse than none.
    for required in (AGENTS_DIR, CLAUDE_SETTINGS, UNATTENDED_SETTINGS):
        if not required.exists():
            all_errors.append(f"{required.relative_to(Path(__file__).parent)}: missing")
    agent_paths = sorted(AGENTS_DIR.glob("*.md"))
    if not agent_paths:
        all_errors.append("agents/: no personas found")

    for path in agent_paths:
        all_errors.extend(check_file(path))

    if CLAUDE_SETTINGS.exists():
        all_errors.extend(check_claude_settings(CLAUDE_SETTINGS))
    if UNATTENDED_SETTINGS.exists():
        all_errors.extend(check_unattended_settings(UNATTENDED_SETTINGS))
    for path in sorted(SCRIPTS_DIR.glob("*.sh")):
        all_errors.extend(check_unattended_script(path))

    flock_dirs = sorted(p for p in FLOCKS_DIR.glob("*") if p.is_dir()) if FLOCKS_DIR.exists() else []
    if not flock_dirs:
        all_errors.append("flocks/: no flocks found")
    for flock_dir in flock_dirs:
        all_errors.extend(check_flock(flock_dir))

    md_paths = [
        p for p in sorted(ROOT.rglob("*.md"))
        if not {".git", ".venv", "node_modules"} & set(p.parts)
        and not any(p.is_relative_to(skip) for skip in LINK_CHECK_SKIP)
    ]
    for path in md_paths:
        all_errors.extend(check_links(path))

    if all_errors:
        print("nest validation failed:\n")
        for error in all_errors:
            print(f"  - {error}")
        return 1

    print(f"agents: {len(agent_paths)} personas OK")
    print("nest/claude/settings.json: safe-git policy OK")
    print("nest/claude/unattended.json: unattended guardrails OK")
    print(f"flocks: {len(flock_dirs)} OK ({', '.join(d.name for d in flock_dirs)})")
    print(f"docs: file references in {len(md_paths)} markdown files OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
