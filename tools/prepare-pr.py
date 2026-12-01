#!/usr/bin/env python3
"""Preview or stage committed PR changes in a separate worktree using .pr-exclude."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path


class PreparationError(Exception):
    """The requested input or Git operation cannot be processed safely."""


def git(repo: Path, *args: str, data: bytes | None = None) -> bytes:
    """Run Git in repo and return raw output to preserve path bytes."""
    # Do not inherit repository or index overrides from the caller.
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        env.pop(key, None)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    result = subprocess.run(
        ["git", "-C", str(repo), *args], input=data,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
    )
    if result.returncode:
        detail = result.stderr.decode(errors="replace").strip()
        raise PreparationError(detail or f"Git exited with status {result.returncode}.")
    return result.stdout


def read_exclusions(path: Path) -> list[str]:
    """Read literal repository-relative exclusions, skipping blank lines and comments."""
    exclusions = []
    for number, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        entry = raw.strip()
        if not entry or entry.startswith("#"):
            continue
        # An optional leading or trailing slash does not change the match.
        entry = entry.removeprefix("/").removesuffix("/")
        if (not entry or any(part in ("", ".", "..") for part in entry.split("/"))
                or entry.startswith("!") or any(char in entry for char in "*?[]\\\x00")):
            raise PreparationError(
                f"{path}:{number}: expected a repository-relative file or directory; "
                "globs, negation, escapes and parent traversal are not supported."
            )
        if entry not in exclusions:
            exclusions.append(entry)
    return exclusions


def resolve_commit(repo: Path, ref: str) -> str:
    """Pin a ref to its commit for the duration of the export."""
    return git(repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}").decode().strip()


def changed_paths(repo: Path, start: str, end: str, paths: list[str]) -> list[str]:
    """List changed paths, treating both sides of a rename independently."""
    output = git(repo, "diff", "--no-ext-diff", "--no-textconv", "--no-renames",
                 "--name-only", "-z", start, end, "--", *paths)
    return [os.fsdecode(item) for item in output.split(b"\x00") if item]


def prepare(args: argparse.Namespace) -> None:
    """Preview the filtered diff or stage it on a new branch at the target commit."""
    # Only the exclusion list comes from the working tree.
    location = Path(__file__).resolve().parent.parent
    repo = Path(os.fsdecode(git(location, "rev-parse", "--show-toplevel")).rstrip("\n"))
    exclude_file = repo / args.exclude_file
    exclusions = read_exclusions(exclude_file)
    source = resolve_commit(repo, args.source)
    base = resolve_commit(repo, args.base)
    ancestors = git(repo, "merge-base", "--all", base, source).decode().splitlines()
    if len(ancestors) != 1:
        raise PreparationError("Expected exactly one merge base; reconcile the histories first.")
    ancestor = ancestors[0]

    # Diff from the merge base so upstream-only additions are not exported as deletions.
    paths = [".", *(f":(top,literal,exclude){entry}" for entry in exclusions)]
    all_changed = changed_paths(repo, ancestor, source, ["."])
    included = changed_paths(repo, ancestor, source, paths)
    included_set = set(included)
    excluded = [name for name in all_changed if name not in included_set]
    print(f"Repository: {repo}")
    print(f"Source: {args.source} ({source})")
    print(f"Base: {args.base} ({base})")
    print(f"Merge base: {ancestor}")
    print(f"Exclusions: {exclude_file} ({len(exclusions)} rules)")
    if not exclusions:
        print("The exclusion list is empty; no paths are filtered.")
    for title, names in (("Included", included), ("Excluded", excluded)):
        print(f"{title}: {len(names)} path(s)")
        for name in names:
            print(f"  {name!r}")
    if git(repo, "status", "--porcelain=v1", "--untracked-files=normal"):
        print("Working-tree changes and untracked files are not exported; "
              "only the exclusion file is read from the working tree.")

    if not args.create:
        print("Preview only. No branch, worktree, commit or push was created.")
        return
    if not included:
        print("No included changes; no branch or worktree was created.")
        return

    # Creation must leave the source checkout and existing PR worktrees alone.
    git(repo, "check-ref-format", "--branch", args.branch)
    existing = git(repo, "for-each-ref", "--format=%(refname)", "refs/heads/").decode().splitlines()
    if f"refs/heads/{args.branch}" in existing:
        raise PreparationError(f"Branch already exists: {args.branch}")
    worktree = Path(args.worktree).expanduser().absolute()
    if os.path.lexists(worktree):
        raise PreparationError(f"Worktree destination already exists: {worktree}")
    worktree = worktree.resolve()
    if worktree.is_relative_to(repo):
        raise PreparationError("The PR worktree must be outside the source working tree.")

    # Git patches preserve binary data, file modes, and symlinks.
    patch = git(repo, "diff", "--binary", "--full-index", "--no-renames",
                "--no-ext-diff", "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/",
                ancestor, source, "--", *paths)
    print(f"Creating branch {args.branch!r} at {base} in {str(worktree)!r}.", flush=True)
    # Do not track the base or run checkout hooks in the new worktree.
    git(repo, "-c", f"core.hooksPath={os.devnull}", "worktree", "add", "--no-track",
        "-b", args.branch, str(worktree), base)
    try:
        # Apply the source patch to the target; leave conflicts in place for review.
        git(worktree, "apply", "--index", "--3way", "--whitespace=nowarn", data=patch)
    except PreparationError as error:
        raise PreparationError(
            f"Patch application failed. Branch {args.branch!r} and worktree {str(worktree)!r} "
            f"were retained for inspection; no commit or push was made.\n{error}"
        ) from error
    print(git(worktree, "diff", "--cached", "--stat").decode(errors="replace"), end="")
    print("Prepared changes are staged in the PR worktree. Review them before committing.")
    print("The source branch and working tree were not changed. No commit or push was made.")


def main() -> int:
    """Preview by default; require an explicit branch and worktree for creation."""
    parser = argparse.ArgumentParser(
        description="Prepare a filtered PR branch from committed source changes; preview by default.",
        epilog="Uses local refs without fetching. Run git fetch upstream first when needed. "
               "Exclusions are root-relative literal file/directory paths, not gitignore patterns.",
    )
    parser.add_argument("--source", default="laxpud", help="source ref (default: laxpud)")
    parser.add_argument("--base", default="upstream/main", help="target ref (default: upstream/main)")
    parser.add_argument("--exclude-file", default=".pr-exclude",
                        help="exclusion file, relative to the repository root by default")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="preview only (the default)")
    mode.add_argument("--create", action="store_true", help="create a branch and stage its filtered patch")
    parser.add_argument("--branch", help="new PR branch name; required with --create")
    parser.add_argument("--worktree", help="new directory outside the source tree; required with --create")
    args = parser.parse_args()
    if args.create and (not args.branch or not args.worktree):
        parser.error("--create requires --branch and --worktree")
    try:
        prepare(args)
    except (PreparationError, OSError, UnicodeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
