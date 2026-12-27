"""Regression tests for hooks/check-in-hygiene/check_in_hygiene.py.

Pure-function cases cover the placeholder regex (every false positive that
shipped as a fix is pinned here: #8 checkboxes, #10 DAX brackets). Integration
cases run the hook against a throwaway git repo with real staged changes, the
same way pre-commit invokes it.
"""
import re
import subprocess
from pathlib import Path

import pytest

import check_in_hygiene as hyg

GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
}


# --- pure: placeholder regex -------------------------------------------------

@pytest.mark.parametrize("text", [
    "Project: [one-line description — what this repo does].",
    "- [Rule 1 — e.g. language/framework conventions]",
    "## Working state ([date])",
    "- [ ] [Work item, note what it's blocked on]",
])
def test_placeholder_regex_flags_unfilled_template_text(text):
    assert hyg.PLACEHOLDER_RE.search(text)


@pytest.mark.parametrize("text", [
    "- [ ] open task",          # checkbox, PR #8
    "- [x] done task",
    "- [X] done task",
    "Dim_Contract[CapHitPct]",  # DAX column reference, PR #10
    "use `[CapHit]` here",      # inline-code DAX measure, PR #10
    "see [the docs](docs/a.md)",  # markdown link
    "see [[memory-architecture]]",  # wikilink between memory files
    "no brackets at all",
])
def test_placeholder_regex_ignores_legitimate_brackets(text):
    assert not hyg.PLACEHOLDER_RE.search(text)


@pytest.mark.parametrize("path,expected", [
    ("docs/adr/0001-decision.md", True),
    ("docs/adr/0000-adr-template.md", False),
    ("docs/adr/notes.txt", False),
    ("other/docs/adr/0001-x.md", False),
])
def test_is_adr_path(path, expected):
    assert hyg.is_adr_path(path) is expected


# --- the hook's manifest -----------------------------------------------------

@pytest.mark.parametrize("path", sorted(hyg.PLACEHOLDER_CHECK_FILES | {"CONTEXT.md"}))
def test_hook_files_pattern_covers_placeholder_files(path):
    manifest = Path(__file__).parents[1] / ".pre-commit-hooks.yaml"
    pattern = re.search(r"^  files: '(.*)'$", manifest.read_text(encoding="utf-8"), re.M)
    assert re.search(pattern.group(1), path)


def test_hook_starts_when_a_change_only_deletes_files():
    # pre-commit never matches deleted files against `files`, so without
    # always_run it skips the hook and a link left dead that way passes
    manifest = Path(__file__).parents[1] / ".pre-commit-hooks.yaml"
    text = manifest.read_text(encoding="utf-8")
    assert "\n  always_run: true\n" in text
    # always_run would otherwise also start it after a checkout, with a range
    assert "\n  stages: [pre-commit, pre-merge-commit, pre-push, manual]\n" in text


# --- integration: real staged changes in a temp git repo ---------------------

@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    monkeypatch.chdir(root)
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    # set when the tests themselves run under `pre-commit run --from-ref`
    monkeypatch.delenv("PRE_COMMIT_FROM_REF", raising=False)
    monkeypatch.delenv("PRE_COMMIT_TO_REF", raising=False)
    git(root, "init", "-q")
    git(root, "config", "core.autocrlf", "false")
    return root


def git(root, *args):
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def stage(root, rel, text):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    git(root, "add", rel)


def test_filled_claude_md_passes(repo, capsys):
    stage(repo, "CLAUDE.md", "# CLAUDE.md\n\nProject: a real description.\n")
    assert hyg.main() == 0


def test_unfilled_placeholder_blocks_commit(repo, capsys):
    stage(repo, "CLAUDE.md", "Project: [one-line description].\n")
    assert hyg.main() == 1
    assert "unfilled placeholder" in capsys.readouterr().err


def test_unfilled_glossary_term_blocks_commit(repo, capsys):
    stage(repo, "GLOSSARY.md", "## Language\n\n**[Term]**:\n[Definition]\n")
    assert hyg.main() == 1
    assert "GLOSSARY.md: unfilled placeholder" in capsys.readouterr().err


def test_unfilled_context_term_blocks_commit(repo, capsys):
    stage(repo, "CONTEXT.md", "## Language\n\n**[Term]**:\n[Definition]\n")
    assert hyg.main() == 1
    assert "CONTEXT.md: unfilled placeholder" in capsys.readouterr().err


def test_adr_template_is_exempt(repo):
    stage(repo, "docs/adr/0000-adr-template.md", "# [Title]\n\n[Context goes here]\n")
    assert hyg.main() == 0


def test_placeholder_in_unscoped_file_is_ignored(repo):
    stage(repo, "notes.txt", "[todo]\n")
    assert hyg.main() == 0


def test_dangling_link_in_readme_blocks_commit(repo, capsys):
    stage(repo, "README.md", "See [guide](docs/missing.md).\n")
    assert hyg.main() == 1
    assert "dangling reference" in capsys.readouterr().err


def test_valid_link_passes(repo):
    stage(repo, "docs/guide.md", "# guide\n")
    stage(repo, "README.md", "See [guide](docs/guide.md).\n")
    assert hyg.main() == 0


def test_link_pointing_outside_repo_is_not_judged(repo):
    stage(repo, "README.md", "See [elsewhere](../../outside.md).\n")
    assert hyg.main() == 0


def test_remote_and_anchor_links_are_skipped(repo):
    stage(repo, "README.md", "[a](https://example.com) [b](#section) [c](mailto:x@y.z)\n")
    assert hyg.main() == 0


def test_deleting_a_referenced_file_is_caught(repo, capsys):
    stage(repo, "docs/guide.md", "# guide\n")
    stage(repo, "README.md", "See [guide](docs/guide.md).\n")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "rm", "-q", "docs/guide.md")
    assert hyg.main() == 1
    assert "docs/guide.md" in capsys.readouterr().err


def test_nothing_staged_passes(repo):
    assert hyg.main() == 0


# --- integration: a range, as `pre-commit run --from-ref A --to-ref B` -------

FAULT = "Project: [one-line description].\n"
FILLED = "Project: a real description.\n"


def commit(root, files):
    for rel, text in files.items():
        stage(root, rel, text)
    git(root, "commit", "-q", "--allow-empty", "-m", "c")
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True, text=True,
    ).stdout.strip()


def give_range(monkeypatch, from_ref, to_ref):
    monkeypatch.setenv("PRE_COMMIT_FROM_REF", from_ref)
    monkeypatch.setenv("PRE_COMMIT_TO_REF", to_ref)


def test_range_reports_placeholder(repo, monkeypatch, capsys):
    base = commit(repo, {})
    give_range(monkeypatch, base, commit(repo, {"CLAUDE.md": FAULT}))
    assert hyg.main() == 1
    assert "CLAUDE.md: unfilled placeholder" in capsys.readouterr().err


def test_clean_range_passes_despite_a_staged_fault(repo, monkeypatch):
    base = commit(repo, {})
    give_range(monkeypatch, base, commit(repo, {"CLAUDE.md": FILLED}))
    stage(repo, "PLAN.md", FAULT)
    assert hyg.main() == 0


def test_range_reads_content_at_its_end_not_the_working_tree(repo, monkeypatch, capsys):
    base = commit(repo, {})
    end = commit(repo, {"CLAUDE.md": FAULT})
    commit(repo, {"CLAUDE.md": FILLED})  # fixed only after the range's end
    give_range(monkeypatch, base, end)
    assert hyg.main() == 1
    assert "CLAUDE.md: unfilled placeholder" in capsys.readouterr().err


def test_range_link_target_must_exist_at_its_end(repo, monkeypatch, capsys):
    base = commit(repo, {})
    give_range(monkeypatch, base, commit(repo, {"README.md": "[g](docs/guide.md)\n"}))
    commit(repo, {"docs/guide.md": "# guide\n"})  # added only after the range's end
    assert hyg.main() == 1
    assert "dangling reference to 'docs/guide.md'" in capsys.readouterr().err


def test_range_link_target_present_at_its_end_passes(repo, monkeypatch, capsys):
    base = commit(repo, {})
    end = commit(repo, {
        "docs/guide.md": "# guide\n",
        "README.md": "[f](docs/guide.md#top) [d](docs) [root](.)\n",
    })
    git(repo, "rm", "-q", "docs/guide.md")  # gone from the working tree only
    give_range(monkeypatch, base, end)
    stage(repo, "PLAN.md", FAULT)
    assert hyg.main() == 0, capsys.readouterr().err


def test_range_that_deletes_a_referenced_file_is_caught(repo, monkeypatch, capsys):
    base = commit(repo, {"docs/guide.md": "# guide\n", "README.md": "[g](docs/guide.md)\n"})
    git(repo, "rm", "-q", "docs/guide.md")
    give_range(monkeypatch, base, commit(repo, {}))
    assert hyg.main() == 1
    assert "docs/guide.md" in capsys.readouterr().err


def test_range_ignores_what_the_base_changed_after_the_branch_point(repo, monkeypatch, capsys):
    fork = commit(repo, {})
    base = commit(repo, {"CLAUDE.md": FAULT})
    git(repo, "checkout", "-q", "-b", "topic", fork)
    give_range(monkeypatch, base, commit(repo, {"PLAN.md": FILLED}))
    stage(repo, "GLOSSARY.md", FAULT)
    assert hyg.main() == 0, capsys.readouterr().err


def test_range_between_unrelated_histories_is_still_read(repo, monkeypatch, capsys):
    base = commit(repo, {})
    git(repo, "checkout", "-q", "--orphan", "other")
    give_range(monkeypatch, base, commit(repo, {"CLAUDE.md": FAULT}))
    assert hyg.main() == 1
    assert "CLAUDE.md: unfilled placeholder" in capsys.readouterr().err


def test_unknown_ref_fails_the_run(repo, monkeypatch):
    commit(repo, {})
    give_range(monkeypatch, "no-such-ref", "HEAD")
    with pytest.raises(subprocess.CalledProcessError):
        hyg.main()


def add_entry(root, mode, sha, rel):
    """Put a symlink or submodule into the index without needing one on disk."""
    git(root, "update-index", "--add", "--cacheinfo", f"{mode},{sha},{rel}")


def add_symlink(root, rel, target):
    sha = subprocess.run(
        ["git", "hash-object", "-w", "--stdin"],
        cwd=root, check=True, capture_output=True, input=target.encode(),
    ).stdout.decode().strip()
    add_entry(root, "120000", sha, rel)


def test_range_follows_a_symlinked_memory_file(repo, monkeypatch, capsys):
    base = commit(repo, {})
    add_symlink(repo, "CLAUDE.md", "AGENTS.md")
    give_range(monkeypatch, base, commit(repo, {"AGENTS.md": FAULT + "[g](gone.md)\n"}))
    assert hyg.main() == 1
    err = capsys.readouterr().err
    assert "CLAUDE.md: unfilled placeholder" in err
    assert "CLAUDE.md: dangling reference to 'gone.md'" in err


def test_range_link_case_must_match_at_its_end(repo, monkeypatch, capsys):
    base = commit(repo, {})
    end = commit(repo, {"docs/guide.md": "# guide\n", "README.md": "[g](docs/Guide.md)\n"})
    give_range(monkeypatch, base, end)
    assert hyg.main() == 1
    assert "dangling reference to 'docs/Guide.md'" in capsys.readouterr().err


def test_range_does_not_judge_links_into_a_submodule(repo, monkeypatch, capsys):
    base = commit(repo, {})
    add_entry(repo, "160000", "1" * 40, "vendor/lib")
    end = commit(repo, {"README.md": "[a](vendor/lib) [b](vendor/lib/README.md)\n"})
    give_range(monkeypatch, base, end)
    assert hyg.main() == 0, capsys.readouterr().err


def test_range_judges_a_symlinked_link_target_by_where_it_points(repo, monkeypatch, capsys):
    base = commit(repo, {})
    add_symlink(repo, "outside", "../elsewhere.md")
    add_symlink(repo, "broken", "gone.md")
    give_range(monkeypatch, base, commit(repo, {"README.md": "[o](outside) [b](broken)\n"}))
    assert hyg.main() == 1
    err = capsys.readouterr().err
    assert "dangling reference to 'broken'" in err
    assert "'outside'" not in err


def test_without_a_range_committed_faults_are_not_read(repo, monkeypatch):
    commit(repo, {"CLAUDE.md": FAULT})
    assert hyg.main() == 0
    stage(repo, "PLAN.md", FAULT)
    assert hyg.main() == 1
