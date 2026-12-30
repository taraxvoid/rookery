#!/usr/bin/env python3
"""Fail when a pull request changes more lines than one review should hold.

Counts added plus deleted lines between two commits. Lockfiles and files the
*base* commit's .gitattributes marks `linguist-generated` don't count. The
base's, so a pull request can't mark its own changes as generated.

Stdlib only. Needs git 2.41+ (`--attr-source`).

    python3 pr_size.py --base HEAD^1 --head HEAD --limit 400 [--warn]
"""

import argparse
import os
import subprocess  # nosec B404: runs git only
import sys
from pathlib import PurePosixPath

LOCKFILES = {
    "actions.lock",
    "actions-lock.json",
    "bun.lock",
    "bun.lockb",
    "Cargo.lock",
    "composer.lock",
    "flake.lock",
    "Gemfile.lock",
    "go.sum",
    "npm-shrinkwrap.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "poetry.lock",
    "uv.lock",
    "yarn.lock",
}
TOP = 10


def git(*args: str, stdin: str | None = None) -> str:
    # Bytes, not text=True, which would turn a \r in a file name into \n.
    data = None if stdin is None else os.fsencode(stdin)
    result = subprocess.run(["git", *args], input=data, capture_output=True, check=True)  # nosec B603, B607: no shell
    return os.fsdecode(result.stdout)


def parse_numstat(out: str) -> dict[str, int]:
    """Changed lines per path from `git diff --numstat -z`; binary files are 0."""
    sizes: dict[str, int] = {}
    fields = iter(out.split("\0"))
    for field in fields:
        if not field:
            continue
        added, deleted, path = field.split("\t", 2)
        if not path:  # a rename: the old and new paths follow
            next(fields)
            path = next(fields)
        sizes[path] = sum(int(n) for n in (added, deleted) if n != "-")
    return sizes


def generated(paths: list[str], base: str) -> set[str]:
    """The paths `base` marks linguist-generated."""
    if not paths:
        return set()
    out = git("check-attr", f"--source={base}", "-z", "--stdin", "linguist-generated", stdin="\0".join(paths) + "\0")
    fields = out.split("\0")
    return {path for path, value in zip(fields[0::3], fields[2::3], strict=False) if value in ("set", "true")}


def measure(base: str, head: str) -> dict[str, int]:
    """Lines to review per path, without lockfiles and generated files."""
    # A commit id, so a value can't be read as a flag.
    base, head = (git("rev-parse", "--verify", "--end-of-options", f"{r}^{{commit}}").strip() for r in (base, head))
    # The base's attributes here too: `-diff` would make a file count as binary.
    sizes = parse_numstat(
        git(f"--attr-source={base}", "diff", "--numstat", "-z", "-M", "--no-ext-diff", "--no-textconv", base, head)
    )
    skip = generated(list(sizes), base)
    return {p: n for p, n in sizes.items() if n and p not in skip and PurePosixPath(p).name not in LOCKFILES}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--limit", type=int, required=True)
    parser.add_argument("--warn", action="store_true", help="report without failing")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit must be at least 1")

    sizes = measure(args.base, args.head)
    total = sum(sizes.values())
    if total <= args.limit:
        print(f"{total} changed lines, limit {args.limit}.")
        return 0
    for path, n in sorted(sizes.items(), key=lambda kv: -kv[1])[:TOP]:
        # repr: a path is the pull request's text, and a line starting with
        # :: would be read as a workflow command.
        print(f"  {n:>6}  {path!r}")
    print(
        f"::{'warning' if args.warn else 'error'} title=Pull request too big::{total} changed lines, limit {args.limit}, "
        "not counting lockfiles and generated files. Split it, or open an issue proposing the plan (CONVENTIONS.md, PRs)."
    )
    return 0 if args.warn else 1


if __name__ == "__main__":
    sys.exit(main())
