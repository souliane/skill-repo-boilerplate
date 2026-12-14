"""The hooks in .pre-commit-hooks.yaml run in other repos, so a broken entry fails only there."""

import os
import re
from pathlib import Path

import pytest

from tests._hook_blocks import hook_block, hook_setting

ROOT = Path(__file__).resolve().parent.parent
PUBLISHED = ROOT / ".pre-commit-hooks.yaml"
LOCAL = ROOT / ".pre-commit-config.yaml"


def test_every_published_entry_is_an_executable_file() -> None:
    entries = re.findall(r"^\s*entry:\s*(\S+)", PUBLISHED.read_text(encoding="utf-8"), re.MULTILINE)
    assert entries
    for entry in entries:
        assert os.access(ROOT / entry, os.X_OK), entry


@pytest.mark.parametrize("hook_id", ["banned-terms", "banned-terms-message"])
def test_the_local_hook_matches_the_published_one(hook_id: str) -> None:
    published = hook_block(PUBLISHED, hook_id)
    local = hook_block(LOCAL, hook_id)
    for key in ("entry", "language", "pass_filenames", "always_run", "stages"):
        assert hook_setting(local, key) == hook_setting(published, key), key
