# project-memory-template

This repository holds one [`pre-commit`](https://pre-commit.com) hook,
`check-in-hygiene`. The name is from the project-memory scaffold that used
to live here; Git history keeps it.

The hook blocks a commit, or a range of commits, that:

- leaves `[bracket]` template text in `CLAUDE.md`, `PLAN.md`, `GLOSSARY.md`,
  `CONTEXT.md`, `.claude/memory/MEMORY.md` or `docs/adr/*.md`, or
- leaves a relative link in `CLAUDE.md` or `README.md` pointing at a file
  that does not exist.

The details are in [the hook's README](hooks/check-in-hygiene/README.md).

## Pin it

In the consuming repository's `.pre-commit-config.yaml`:

```yaml
repos:
  - repo: https://github.com/benjamininja/project-memory-template
    rev: <full commit SHA>
    hooks:
      - id: check-in-hygiene
```

Then install `pre-commit` and set up the Git hook:

```bash
pip install pre-commit
pre-commit install
```

To check a branch, not only what is staged:

```bash
pre-commit run check-in-hygiene --from-ref origin/main --to-ref HEAD
```

The hook needs Python 3.9 or later and the standard library only.

## Run its tests

From a clone of this repository:

```bash
pip install -e ".[test]"
python -m pytest -q
```

CI runs the same on Linux and Windows, with Python 3.9 and 3.12
([workflow](.github/workflows/test.yml)).
