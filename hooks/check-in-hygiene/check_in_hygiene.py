#!/usr/bin/env python3
"""check-in-hygiene — pre-commit hook for a project's memory files.

Blocks a commit, or a range of commits, when:
  1. An added/modified memory file still contains unfilled
     template placeholder text (`[bracket text]` not immediately followed
     by `(` — i.e. not a markdown link) — 0000-adr-template.md is exempt,
     it's the copy source and is meant to keep its placeholders forever.
  2. CLAUDE.md or README.md reference a relative file path that doesn't
     exist on disk — checked whenever CLAUDE.md/README.md themselves
     change, or whenever a file is deleted/renamed in this
     commit or range (so a reference that just went dangling is still caught even
     if the file naming the reference wasn't itself touched).

Reads the diff directly via `git diff --name-status` rather than trusting
pre-commit's passed argv (this hook runs with pass_filenames: false), so
deletions are visible regardless of how pre-commit would otherwise filter
them.

What it reads: when PRE_COMMIT_FROM_REF and PRE_COMMIT_TO_REF are both set
(pre-commit sets them for `--from-ref`/`--to-ref` and for pre-push), the
changes in FROM...TO with every file's content taken at TO. Otherwise the
staged changes with content from the working tree.

Scoped to what THIS commit or range touches, not a full-repo scan — a pre-existing
stale file you aren't editing never blocks an unrelated commit.

ponytail: the placeholder heuristic (bracket text not forming a markdown
link) will false-negative on a placeholder someone accidentally wrapped in
link syntax. Good enough for a first pass; tighten if it bites in practice.
Markdown task-list checkboxes (`[ ]`/`[x]`/`[X]`) are excluded explicitly —
bit on the very first real commit against a PLAN.md using them.
Brackets directly preceded by a word character or backtick are excluded
too — DAX column/measure references (`Dim_Contract[CapHitPct]`, inline-code
`[CapHit]`) bit on the first Dynasty PLAN.md commit after adoption; real
template placeholders always follow whitespace or punctuation.
Double-bracket wikilinks (`[[memory-architecture]]`) are excluded as well —
memory files link to each other that way, and neither bracket pair is a
placeholder.
"""
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Optional

PLACEHOLDER_CHECK_FILES = {
    "CLAUDE.md", "PLAN.md", "GLOSSARY.md", "CONTEXT.md", ".claude/memory/MEMORY.md",
}
ADR_TEMPLATE_NAME = "0000-adr-template.md"
LINK_CHECK_FILES = {"CLAUDE.md", "README.md"}

PLACEHOLDER_RE = re.compile(r"(?<![\w`\]\[])\[(?![ xX]\])[^\[\]\n]+\](?![(\]])")
MARKDOWN_LINK_RE = re.compile(r"\[[^\]\n]+\]\(([^)]+)\)")


def repo_root() -> Path:
    out = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    return Path(out)


def given_range() -> Optional[tuple]:
    """(from_ref, to_ref) as pre-commit hands them over, or None."""
    from_ref = os.environ.get("PRE_COMMIT_FROM_REF")
    to_ref = os.environ.get("PRE_COMMIT_TO_REF")
    return (from_ref, to_ref) if from_ref and to_ref else None


def diff_name_status(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "diff", "--name-status", *args, "--"],
        capture_output=True, text=True,
    )


def read_changes(refs: Optional[tuple]) -> dict:
    """Return {path: status_letter}, e.g. {'GLOSSARY.md': 'D'}, for the range or the index."""
    if refs is None:
        diff = diff_name_status("--cached")
    else:
        # Same file set as pre-commit's own: from the merge base, or a plain
        # two-dot diff when the two ends have no common history.
        diff = diff_name_status("{}...{}".format(*refs))
        if diff.returncode:
            diff = diff_name_status("{}..{}".format(*refs))
    if diff.returncode:
        sys.stderr.write(diff.stderr)
    diff.check_returncode()  # an unreadable range must fail, never pass as empty
    out = diff.stdout
    changes = {}
    for line in out.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        status, path = parts[0], parts[-1]
        changes[path] = status[0]  # 'A', 'M', 'D', 'R100' -> 'R'
    return changes


def object_at(ref: str, path: str) -> tuple:
    """(kind, content) of `path` at `ref`, following symlinks as a checkout would.

    kind is 'blob', 'tree', 'symlink' (one that leaves the repository) or None.
    """
    out = subprocess.run(
        ["git", "cat-file", "--batch", "--follow-symlinks"],
        input=f"{ref}:{path}\n".encode("utf-8"), capture_output=True, check=True,
    ).stdout
    header, _, body = out.partition(b"\n")
    fields = header.split()
    if len(fields) == 3 and fields[1] in (b"blob", b"tree"):
        return fields[1].decode(), body[:int(fields[2])]
    if len(fields) == 2 and fields[0] == b"symlink":
        return "symlink", b""
    return None, b""


def in_submodule(ref: str, path: str) -> bool:
    """Whether `path` is a submodule at `ref`, or lies inside one."""
    out = subprocess.run(
        ["git", "ls-tree", "-r", "-z", "--full-tree", ref],
        capture_output=True, check=True,
    ).stdout.decode("utf-8", errors="replace")
    return any(
        f"{path}/".startswith(entry.split("\t", 1)[1] + "/")
        for entry in out.split("\0") if entry.startswith("160000 ")
    )


def read_file(root: Path, path: str, ref: Optional[str]) -> Optional[str]:
    """Text of `path` at `ref`, or in the working tree without one. None if absent."""
    if ref is None:
        full = root / path
        return full.read_text(encoding="utf-8", errors="ignore") if full.exists() else None
    kind, content = object_at(ref, path)
    return content.decode("utf-8", errors="ignore") if kind == "blob" else None


def target_exists(root: Path, target: Path, ref: Optional[str]) -> bool:
    if ref is None:
        return target.exists()
    rel = target.relative_to(root).as_posix()
    # a symlink out of the repository or a submodule's content is not ours to judge
    return object_at(ref, "" if rel == "." else rel)[0] is not None or in_submodule(ref, rel)


def is_adr_path(path: str) -> bool:
    return (
        path.startswith("docs/adr/")
        and path.endswith(".md")
        and Path(path).name != ADR_TEMPLATE_NAME
    )


def check_placeholders(root: Path, changes: dict, ref: Optional[str] = None) -> list:
    problems = []
    for path, status in changes.items():
        if status == "D":
            continue
        if path not in PLACEHOLDER_CHECK_FILES and not is_adr_path(path):
            continue
        text = read_file(root, path, ref)
        if text is None:
            continue
        matches = PLACEHOLDER_RE.findall(text)
        if matches:
            shown = ", ".join(matches[:3])
            more = f" (+{len(matches) - 3} more)" if len(matches) > 3 else ""
            problems.append(f"{path}: unfilled placeholder(s) still present: {shown}{more}")
    return problems


def check_dangling_references(root: Path, changes: dict, ref: Optional[str] = None) -> list:
    problems = []
    deleted_or_renamed = {
        path for path, status in changes.items()
        if status == "D" or status.startswith("R")
    }
    trigger = bool(deleted_or_renamed) or any(path in LINK_CHECK_FILES for path in changes)
    if not trigger:
        return problems

    for name in LINK_CHECK_FILES:
        full = root / name
        text = read_file(root, name, ref)
        if text is None:
            continue
        for link in MARKDOWN_LINK_RE.findall(text):
            if link.startswith(("http://", "https://", "#", "mailto:")):
                continue
            linked = full.parent / link.split("#")[0]
            # A range is judged by its own tree, so the working tree's symlinks
            # and letter case must not rewrite the path.
            target = linked.resolve() if ref is None else Path(os.path.normpath(linked))
            try:
                target.relative_to(root)
            except ValueError:
                continue  # points outside the repo (e.g. an absolute machine path) — not ours to judge
            if not target_exists(root, target, ref):
                problems.append(f"{name}: dangling reference to '{link}' — target does not exist")
    return problems


def main() -> int:
    root = repo_root()
    refs = given_range()
    changes = read_changes(refs)
    ref = refs[1] if refs else None
    problems = check_placeholders(root, changes, ref) + check_dangling_references(root, changes, ref)
    if problems:
        print(f"check-in-hygiene: blocked {'range' if refs else 'commit'} —", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        print(
            "\nFill in the placeholder(s) or delete the file, or fix/remove the dangling "
            "reference, then re-commit.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
