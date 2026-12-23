"""CI holds the title and the commits of a pull request to Conventional Commits through the one shared action."""

import os
import re
import subprocess
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
ACTION = (ROOT / ".github" / "actions" / "conventional-commits" / "action.yml").read_text(encoding="utf-8")
SCRIPT = textwrap.dedent(ACTION.partition("run: |\n")[2])


def git(repo: Path, *args: str) -> str:
    identity = ("-c", "user.name=Ada", "-c", "user.email=ada@example.com", "-c", "commit.gpgsign=false")
    command = ["git", "-C", str(repo), *identity, *args]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()


def run_action(tmp_path: Path, title: str, *commits: str) -> subprocess.CompletedProcess[str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "--quiet")
    git(repo, "commit", "--quiet", "--allow-empty", "--no-verify", "-m", "Before the rule")
    base = git(repo, "rev-parse", "HEAD")
    for message in commits:
        git(repo, "commit", "--quiet", "--allow-empty", "--no-verify", "-m", message)
    refs = {"TITLE": title, "BASE": base, "HEAD": git(repo, "rev-parse", "HEAD"), "RUNNER_TEMP": str(tmp_path)}
    # As GitHub runs a step with `shell: bash`.
    shell = ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", SCRIPT]
    return subprocess.run(shell, cwd=repo, env=os.environ | refs, capture_output=True, text=True, check=False)


def test_a_good_title_with_good_commits_passes(tmp_path: Path) -> None:
    done = run_action(tmp_path, "feat(ci): check the title", "feat: one", "fixup! feat: one")
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.parametrize("title", ["Check the title", "fixup! feat: one", "Merge the two", "$(touch pwned) `id`"])
def test_a_bad_title_fails(tmp_path: Path, title: str) -> None:
    done = run_action(tmp_path, title, "feat: one")
    assert done.returncode == 1
    assert title in done.stdout
    assert not (tmp_path / "repo" / "pwned").exists()


def test_a_bad_commit_fails_and_so_does_one_before_a_good_one(tmp_path: Path) -> None:
    done = run_action(tmp_path, "feat: one", "some work", "feat: one")
    assert done.returncode == 1
    assert "some work" in done.stdout


def test_a_checkout_without_the_history_fails(tmp_path: Path) -> None:
    broken = SCRIPT.replace('"$BASE..$HEAD"', f'"{"0" * 39}1..$HEAD"')
    assert broken != SCRIPT
    git(tmp_path, "init", "--quiet")
    git(tmp_path, "commit", "--quiet", "--allow-empty", "--no-verify", "-m", "feat: one")
    refs = {"TITLE": "feat: one", "BASE": "", "HEAD": "HEAD", "RUNNER_TEMP": str(tmp_path)}
    shell = ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", broken]
    done = subprocess.run(shell, cwd=tmp_path, env=os.environ | refs, capture_output=True, text=True, check=False)
    assert done.returncode != 0


def test_the_action_and_the_hook_are_the_same_version() -> None:
    config = (ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    hook = re.search(r"compilerla/conventional-pre-commit\n\s+rev: (\w+)", config)
    assert hook
    assert f"conventional-pre-commit@{hook.group(1)}" in ACTION


def test_the_lint_job_runs_the_action_also_when_only_the_title_changed() -> None:
    assert "uses: ./.github/actions/conventional-commits" in WORKFLOW
    assert "types: [opened, synchronize, reopened, edited]" in WORKFLOW
