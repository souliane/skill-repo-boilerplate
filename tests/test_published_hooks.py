"""The hooks in .pre-commit-hooks.yaml run in other repos, so a broken entry fails only there."""

import os
import re
from pathlib import Path

from tests._hook_blocks import hook_block, hook_setting

ROOT = Path(__file__).resolve().parent.parent
PUBLISHED = ROOT / ".pre-commit-hooks.yaml"
LOCAL = ROOT / ".pre-commit-config.yaml"


def test_every_published_entry_is_an_executable_file() -> None:
    entries = re.findall(r"^\s*entry:\s*(\S+)", PUBLISHED.read_text(encoding="utf-8"), re.MULTILINE)
    assert entries
    for entry in entries:
        assert os.access(ROOT / entry, os.X_OK), entry


def test_the_local_banned_terms_hook_matches_the_published_one() -> None:
    published = hook_block(PUBLISHED, "banned-terms")
    local = hook_block(LOCAL, "banned-terms")
    for key in ("entry", "language", "types"):
        assert hook_setting(local, key) == hook_setting(published, key), key
