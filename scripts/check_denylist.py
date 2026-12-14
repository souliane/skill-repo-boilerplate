#!/usr/bin/env -S uv run --script
# /// script
# dependencies = []
# requires-python = ">=3.14"
# ///
"""Refuse text that matches the deny-list kept outside the repository.

The list is a tab-separated file, one rule per row: a category, the source of its terms and a Python regular
expression. A first row starting with ``category<TAB>`` is a header. A row whose category starts with ``!`` is an
exception to that category: a hit that lies inside a match of its expression on the same text is allowed.

The list never enters the repository. The hooks read it from the file named by ``DENYLIST_PATH``, else from
``~/.denylist.tsv``; with neither, they pass and say that nothing was checked. CI writes the ``DENYLIST`` repository
secret to a temporary file and points ``DENYLIST_PATH`` at it. A finding names the place and the category, never the
matched text or the rule.

What is scanned:

- by default, the staged added lines and path names (pre-commit);
- under ``prek run --from-ref BASE --to-ref HEAD`` (or ``--range BASE HEAD``), each commit of that range on its own,
    so text added and removed again inside the range is still found: its added lines, path names and message (CI);
- with ``--message FILE``, a commit message file (commit-msg);
- with ``--ci``, the commits since the run's base: the event's base commit when it exists, else where HEAD left the
    default branch, else HEAD's parent; never the whole history. ``.github/actions/denylist-scan`` runs this mode.

Diffs are read with ``--text --no-textconv`` as bytes and split on newlines only; each line is matched whole and in
each of its pieces split at any other line break, so repository attributes, carriage returns, form feeds and non-UTF-8
content cannot hide text from plain or anchored rules. A commit without a parent is compared with the empty tree.

Exit codes: 0 nothing found (or no list where none is required), 1 findings, 2 the check could not run (an invalid
list, a required list missing, a shallow checkout in CI, or a git or gh failure).

``--store LIST [--repo OWNER/NAME ...]`` validates a list and stores it as the ``DENYLIST`` secret with ``gh``.
"""

import argparse
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

PATH_SETTING = "DENYLIST_PATH"
DEFAULT_PATH = "~/.denylist.tsv"
STORED_LIST_NAME = "DENYLIST"
HEADER_PREFIX = "category\t"
EXCEPTION_PREFIX = "!"
_FIELDS = 3
_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
_SCISSORS = "# ------------------------ >8 ------------------------"
_DIFF = ("diff", "--no-ext-diff", "--no-color", "--text", "--no-textconv", "-U0")


class ListError(ValueError):
    pass


class RunError(RuntimeError):
    pass


@dataclass(frozen=True)
class Rule:
    category: str
    pattern: re.Pattern[str]
    exceptions: tuple[re.Pattern[str], ...] = ()

    def finds(self, text: str) -> bool:
        allowed = [match.span() for exception in self.exceptions for match in exception.finditer(text)]
        return any(
            not any(start <= hit.start() and hit.end() <= end for start, end in allowed)
            for hit in self.pattern.finditer(text)
        )


@dataclass(frozen=True)
class Finding:
    where: str
    category: str


def parse(text: str) -> tuple[Rule, ...]:
    rules: list[Rule] = []
    exceptions: dict[str, list[re.Pattern[str]]] = {}
    exception_rows: dict[str, int] = {}
    for number, row in enumerate(text.splitlines(), 1):
        if not row.strip() or (number == 1 and row.startswith(HEADER_PREFIX)):
            continue
        fields = row.split("\t", _FIELDS - 1)
        if len(fields) != _FIELDS or not fields[0] or not fields[2]:
            message = f"row {number}: expected {_FIELDS} non-empty tab-separated fields"
            raise ListError(message)
        try:
            pattern = re.compile(fields[2])
        except re.error as exc:
            message = f"row {number} ({fields[0]}): the pattern does not compile: {exc.msg}"
            raise ListError(message) from None
        if fields[0].startswith(EXCEPTION_PREFIX):
            category = fields[0].removeprefix(EXCEPTION_PREFIX)
            exceptions.setdefault(category, []).append(pattern)
            exception_rows.setdefault(category, number)
        else:
            rules.append(Rule(fields[0], pattern))
    if not rules:
        message = "the list holds no rule"
        raise ListError(message)
    for category, number in exception_rows.items():
        if category not in {rule.category for rule in rules}:
            message = f"row {number} ({EXCEPTION_PREFIX}{category}): an exception to a category no rule names"
            raise ListError(message)
    return tuple(Rule(rule.category, rule.pattern, tuple(exceptions.get(rule.category, ()))) for rule in rules)


def _pieces(text: str) -> list[str]:
    return [text, *text.splitlines()]


def scan(texts: Iterable[tuple[str, str]], rules: Sequence[Rule]) -> list[Finding]:
    found: dict[Finding, None] = {}
    for where, text in texts:
        for piece in _pieces(text):
            for rule in rules:
                if rule.finds(piece):
                    found[Finding(where, rule.category)] = None
    return list(found)


def _decode(data: bytes) -> str:
    return data.decode("utf-8", "surrogateescape")


def git(*args: str) -> str:
    probe = subprocess.run(["git", *args], capture_output=True, check=False)
    if probe.returncode != 0:
        message = f"git {args[0]} failed: {_decode(probe.stderr).strip()}"
        raise RunError(message)
    return _decode(probe.stdout)


def _git_output(*args: str) -> str | None:
    try:
        return git(*args).strip()
    except RunError:
        return None


def added_lines(diff: str, label: str = "") -> Iterator[tuple[str, str]]:
    path = ""
    line = 0
    in_header = False
    for raw in diff.split("\n"):
        if raw.startswith("diff --git "):
            in_header, path = True, ""
        elif in_header and raw.startswith("+++ "):
            path = raw[4:].removeprefix("b/")
        elif hunk := _HUNK.match(raw):
            in_header, line = False, int(hunk[1])
        elif not in_header and raw.startswith("+") and path:
            yield f"{label}{path}:{line}", raw[1:]
            line += 1


def path_names(names: str, label: str = "") -> Iterator[tuple[str, str]]:
    for name in filter(None, names.split("\0")):
        yield f"{label}{name} (path)", name


def message_lines(label: str, message: str) -> Iterator[tuple[str, str]]:
    for number, line in enumerate(message.split("\n"), 1):
        yield f"{label} message:{number}", line


def staged_texts() -> Iterator[tuple[str, str]]:
    yield from added_lines(git(*_DIFF, "--cached"))
    yield from path_names(git("diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR"))


def message_file_texts(path: Path) -> Iterator[tuple[str, str]]:
    kept: list[str] = []
    for line in _decode(path.read_bytes()).split("\n"):
        if line.startswith(_SCISSORS):
            break
        if not line.startswith("#"):
            kept.append(line)
    yield from message_lines("commit", "\n".join(kept))


def _parent_of(sha: str) -> str:
    parents = git("rev-list", "--parents", "--max-count=1", sha).split()
    return parents[1] if len(parents) > 1 else git("hash-object", "-t", "tree", os.devnull).strip()


def range_texts(base: str | None, head: str) -> Iterator[tuple[str, str]]:
    commits = [f"{base}..{head}"] if base else ["--max-count=1", head]
    for sha in git("rev-list", "--reverse", *commits).split():
        label = f"commit {sha[:12]}"
        parent = _parent_of(sha)
        yield from added_lines(git(*_DIFF, parent, sha), f"{label} ")
        yield from path_names(git("diff", "--name-only", "-z", "--diff-filter=ACMR", parent, sha), f"{label} ")
        yield from message_lines(label, git("log", "-1", "--format=%B", sha))


def ci_base(event_base: str, default_branch: str) -> str | None:
    if _git_output("rev-parse", "--is-shallow-repository") == "true":
        message = "the checkout is shallow, so the range cannot be read; check out with fetch-depth: 0"
        raise RunError(message)
    if event_base.strip("0") and _git_output("cat-file", "-e", f"{event_base}^{{commit}}") is not None:
        return event_base
    head = _git_output("rev-parse", "HEAD")
    fork_point = _git_output("merge-base", f"origin/{default_branch}", "HEAD") if default_branch else None
    if fork_point and fork_point != head:
        return fork_point
    return _git_output("rev-parse", "--verify", "--quiet", "HEAD~1")


def _repository_roots() -> list[Path]:
    probe = _git_output("rev-parse", "--show-toplevel", "--path-format=absolute", "--git-common-dir")
    if probe is None:
        return []
    top, common = probe.splitlines()
    return [Path(top).resolve(), Path(common).parent.resolve()]


def load_list(path_text: str) -> tuple[Rule, ...]:
    path = Path(path_text).expanduser().resolve()
    if any(path.is_relative_to(root) for root in _repository_roots()):
        message = f"the list must stay outside the repository, and {path} is inside it"
        raise ListError(message)
    if not path.is_file():
        message = f"no list file at {path}"
        raise ListError(message)
    return parse(path.read_text(encoding="utf-8"))


def configured_list() -> str:
    configured = os.environ.get(PATH_SETTING, "").strip()
    if configured:
        return configured
    return DEFAULT_PATH if Path(DEFAULT_PATH).expanduser().is_file() else ""


def store(list_path: str, repos: Sequence[str]) -> int:
    rules = load_list(list_path)
    content = Path(list_path).expanduser().read_text(encoding="utf-8")
    for repo in repos or [""]:
        target = ["--repo", repo] if repo else []
        subprocess.run(["gh", "secret", "set", STORED_LIST_NAME, *target], input=content, text=True, check=True)
        print(f"deny-list: {len(rules)} rules stored as the {STORED_LIST_NAME} secret of {repo or 'this repository'}")
    return 0


def _report(findings: list[Finding]) -> int:
    if not findings:
        return 0
    print(f"deny-list: {len(findings)} finding(s); the text is not shown, look at each place:", file=sys.stderr)
    for finding in findings:
        print(f"  {finding.where}  [{finding.category}]", file=sys.stderr)
    return 1


def _without_list(args: argparse.Namespace) -> int:
    if args.ci and os.environ.get("DENYLIST_WITHHELD"):
        print("deny-list: GitHub withholds the secret on this run, nothing checked")
        return 0
    if args.ci or args.require_list:
        print(f"deny-list: no list, and this run requires one ({PATH_SETTING} is unset)", file=sys.stderr)
        return 2
    print(f"deny-list: no list ({PATH_SETTING} is unset and {DEFAULT_PATH} is absent), nothing checked")
    return 0


def _texts(args: argparse.Namespace) -> Iterator[tuple[str, str]]:
    if args.ci:
        base = ci_base(os.environ.get("DENYLIST_EVENT_BASE", ""), os.environ.get("DENYLIST_DEFAULT_BRANCH", ""))
        return range_texts(base, "HEAD")
    if args.message:
        return message_file_texts(args.message)
    if args.range:
        return range_texts(*args.range)
    base, head = os.environ.get("PRE_COMMIT_FROM_REF", ""), os.environ.get("PRE_COMMIT_TO_REF", "")
    if base and head:
        return range_texts(base, head)
    return staged_texts()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--message", type=Path, help="a commit message file")
    mode.add_argument("--range", nargs=2, metavar=("BASE", "HEAD"), help="added lines, paths and messages")
    mode.add_argument("--ci", action="store_true", help="CI: the commits since the run's base")
    mode.add_argument("--store", metavar="LIST", help=f"validate a list and store it as the {STORED_LIST_NAME} secret")
    parser.add_argument("--repo", action="append", default=[], help="with --store: OWNER/NAME, repeatable")
    parser.add_argument("--require-list", action="store_true", help="a missing list fails instead of passing")
    args = parser.parse_args(argv)

    configured = "" if args.store else configured_list()
    if not args.store and not configured:
        return _without_list(args)
    try:
        if args.store:
            return store(args.store, args.repo)
        return _report(scan(_texts(args), load_list(configured)))
    except (ListError, RunError, subprocess.CalledProcessError, OSError, UnicodeDecodeError) as exc:
        print(f"deny-list: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
