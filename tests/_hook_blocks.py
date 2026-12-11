"""Read one hook's settings from a pre-commit YAML file without a YAML dependency."""

import re
lazy from pathlib import Path


def hook_block(path: Path, hook_id: str) -> str:
    """The text of the `- id: <hook_id>` entry, up to the next hook or a shallower line."""
    lines = path.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if re.fullmatch(rf"\s*- id: {re.escape(hook_id)}\s*", line))
    indent = len(lines[start]) - len(lines[start].lstrip())
    block = [lines[start]]
    for line in lines[start + 1 :]:
        stripped = line.lstrip()
        depth = len(line) - len(stripped)
        if stripped and (depth < indent or (depth == indent and stripped.startswith("- "))):
            break
        block.append(line)
    return "\n".join(block)


def hook_setting(block: str, key: str) -> str | None:
    found = re.search(rf"^\s*(?:- )?{key}:\s*(.+?)\s*$", block, re.MULTILINE)
    return found.group(1) if found else None
