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


def run_script(repo: Path, title: str) -> subprocess.CompletedProcess[str]:
    env = os.environ | {"TITLE": title, "RUNNER_TEMP": str(repo.parent)}
    # As GitHub runs a step with `shell: bash`.
    shell = ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", SCRIPT]
    return subprocess.run(shell, cwd=repo, env=env, capture_output=True, text=True, check=False)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    folder = tmp_path / "repo"
    folder.mkdir()
    git(folder, "init", "--quiet", "--initial-branch=main")
    git(folder, "commit", "--quiet", "--allow-empty", "--no-verify", "-m", "Before the rule")
    return folder


def pull_request(repo: Path, *commits: str) -> None:
    """Leave `repo` as actions/checkout does: on the merge of a branch with `commits` into main."""
    git(repo, "switch", "--quiet", "--create", "branch")
    for message in commits:
        git(repo, "commit", "--quiet", "--allow-empty", "--no-verify", "-m", message)
    git(repo, "switch", "--quiet", "main")
    git(repo, "merge", "--quiet", "--no-ff", "--no-verify", "-m", "Merge the branch into main", "branch")


def test_a_good_title_with_good_commits_passes(repo: Path) -> None:
    pull_request(repo, "feat: one", "fix(ci): two")
    done = run_script(repo, "feat(ci): check the title")
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.parametrize(
    "bad", ["Check the title", "fixup! feat: one", "Merge the two", "# feat: one", "$(touch pwned)"]
)
def test_a_bad_title_fails(repo: Path, bad: str) -> None:
    pull_request(repo, "feat: one")
    assert run_script(repo, bad).returncode == 1
    assert not (repo / "pwned").exists()


@pytest.mark.parametrize("bad", ["some work", "fixup! feat: one"])
def test_a_bad_commit_fails_wherever_it_stands(repo: Path, bad: str) -> None:
    pull_request(repo, "feat: one", bad, "feat: two")
    done = run_script(repo, "feat: one")
    assert done.returncode == 1
    assert bad in done.stdout


def test_a_checkout_without_the_history_fails(repo: Path) -> None:
    pull_request(repo, "feat: one")
    shallow = repo.parent / "shallow"
    git(repo, "clone", "--quiet", "--depth=1", repo.as_uri(), str(shallow))
    done = run_script(shallow, "feat: one")
    assert done.returncode not in {0, 1}


def test_the_action_and_the_hook_are_the_same_version() -> None:
    config = (ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    hook = re.search(r"compilerla/conventional-pre-commit\n\s+rev: (\w+)", config)
    assert hook
    assert f"conventional-pre-commit@{hook.group(1)}" in ACTION


def test_the_lint_job_runs_the_action_also_when_only_the_title_changed() -> None:
    assert "uses: ./.github/actions/conventional-commits" in WORKFLOW
    assert "types: [opened, synchronize, reopened, edited]" in WORKFLOW
