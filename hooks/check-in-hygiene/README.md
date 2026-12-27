# check-in-hygiene

A [`pre-commit`](https://pre-commit.com) framework hook that checks a
project's memory files. It is a `pre-commit` hook, and not a Claude Code
`settings.json` hook, so that it catches commits from every tool (terminal,
IDE, Claude Code). How to pin it and run its tests is in the
[root README](../../README.md).

## What it blocks

1. **Unfilled placeholders**: an added or modified `CLAUDE.md`, `PLAN.md`,
   `GLOSSARY.md`, `CONTEXT.md`, `.claude/memory/MEMORY.md`, or
   `docs/adr/*.md` (except `0000-adr-template.md`, a copy source) that still
   contains bracket-style template text (`[Term]`, `[date]`, etc.) not
   forming a markdown link.
2. **Dangling references**: `CLAUDE.md` or `README.md` linking
   (`[text](path)`) to a relative path that does not exist. Checked when
   either of those two files changes, or when any file is deleted or renamed
   in the same change.

Both checks start from what the current commit or range touches: a stale
placeholder in a file you aren't editing never blocks an unrelated commit.
A link that is already dead does block a commit that deletes or renames a
file. There is no git-recency-based staleness detection and no offer to
delete; the hook blocks with a message and you decide.

## What it reads

| Given | Changes | File content and link targets |
|---|---|---|
| Nothing (a commit) | the staged changes | the working tree |
| `PRE_COMMIT_FROM_REF` and `PRE_COMMIT_TO_REF` | `FROM...TO` (from the merge base) | the commit at `TO` |

`pre-commit` sets the two variables for `pre-commit run --from-ref A --to-ref B`
and at the `pre-push` stage. A range that cannot be read fails the run.

A push that `pre-commit` treats as all files (a new branch whose history the
remote does not have at all) sets no range, so the hook reads the staged
changes.

## When it starts

On every commit, merge commit and push where `pre-commit` is installed for
that Git hook, whatever files changed (`always_run`): `pre-commit` does not
match deleted files against a hook's `files` pattern, so a change that only
deletes would otherwise skip the check. It needs `pre-commit` 3.2.0 or later.
It is Python standard library only.

## Verify

In a repository that has pinned the hook, use a file name that is not taken:

```bash
mkdir -p docs/adr
printf '# [Title]\n' > docs/adr/9999-hygiene-test.md
git add docs/adr/9999-hygiene-test.md
pre-commit run check-in-hygiene
# fails, naming the placeholder

git reset docs/adr/9999-hygiene-test.md && rm docs/adr/9999-hygiene-test.md
```

## Tests

Regression tests are in `tests/` at the repository root. Any false positive
found in a real adoption should land there as a pinned case alongside its
fix.
