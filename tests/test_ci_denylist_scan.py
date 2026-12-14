"""CI scans every push and pull request with the deny-list through the one shared action."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
ACTION = (ROOT / ".github" / "actions" / "denylist-scan" / "action.yml").read_text(encoding="utf-8")


def test_the_lint_job_runs_the_shared_action_with_the_secret() -> None:
    assert "uses: ./.github/actions/denylist-scan" in WORKFLOW
    assert "denylist: ${{ secrets.DENYLIST }}" in WORKFLOW


def test_the_checkout_keeps_history_for_the_base() -> None:
    assert "fetch-depth: 0" in WORKFLOW


def test_the_action_runs_the_checker_in_ci_mode() -> None:
    assert 'scripts/check_denylist.py" --ci' in ACTION
    assert "DENYLIST_EVENT_BASE" in ACTION
    script = re.search(r"\$GITHUB_ACTION_PATH/([^\"\s]+)", ACTION)
    assert script
    assert (ROOT / ".github" / "actions" / "denylist-scan" / script.group(1)).resolve().is_file()
    assert "DENYLIST_DEFAULT_BRANCH" in ACTION


def test_banned_terms_is_not_in_preks_skip_list() -> None:
    skipped = re.findall(r"^\s*SKIP:\s*(.+)$", WORKFLOW, re.MULTILINE)
    assert not any("banned-terms" in line for line in skipped)
