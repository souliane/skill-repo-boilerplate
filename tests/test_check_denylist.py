"""The deny-list hook refuses listed text in staged changes, commit ranges and commit messages.

Every case runs against a real temporary git repository: the hook reads git's own diff output, so a fake would only
prove the fake.
"""

import os
import shutil
import stat
import subprocess
lazy from pathlib import Path

import check_denylist as hook
import pytest

TERM = "zzlistedterm"
LIST = (
    "category\tsource_of_terms\tpattern\n"
    f"client\ttest fixture\t(?i)\\b{TERM}\\b\n"
    f"!client\tlink form\tdocs/{TERM}\\.md\n"
)
GIT = shutil.which("git") or "git"


def git(repo: Path, *args: str) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com"}
    env |= {"GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    return subprocess.run([GIT, "-C", str(repo), *args], capture_output=True, text=True, check=True, env=env).stdout


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for name in (
        "PRE_COMMIT_FROM_REF",
        "PRE_COMMIT_TO_REF",
        hook.PATH_SETTING,
        "DENYLIST_EVENT_BASE",
        "DENYLIST_WITHHELD",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return monkeypatch


@pytest.fixture
def repo(tmp_path: Path, env: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    (path / "README.md").write_text("start\n", encoding="utf-8")
    git(path, "add", ".")
    git(path, "commit", "-q", "-m", "start")
    env.chdir(path)
    return path


@pytest.fixture
def listed(tmp_path: Path, env: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "list.tsv"
    path.write_text(LIST, encoding="utf-8")
    env.setenv(hook.PATH_SETTING, str(path))
    return path


def stage(repo: Path, name: str, text: str) -> None:
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(text, encoding="utf-8")
    git(repo, "add", name)


@pytest.mark.usefixtures("listed")
class TestStaged:
    def test_a_listed_term_in_an_added_line_fails_and_names_the_place(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        stage(repo, "notes.md", f"one\nmentions {TERM.upper()} here\n")
        assert hook.main([]) == 1
        err = capsys.readouterr().err
        assert "notes.md:2  [client]" in err
        assert TERM not in err.lower()

    def test_a_listed_term_in_a_path_fails(self, repo: Path) -> None:
        stage(repo, f"{TERM}/a.md", "clean\n")
        assert hook.main([]) == 1

    def test_clean_changes_pass(self, repo: Path) -> None:
        stage(repo, "notes.md", "nothing listed\n")
        assert hook.main([]) == 0

    def test_an_added_line_that_looks_like_a_file_header_is_still_scanned(self, repo: Path) -> None:
        stage(repo, "notes.md", f"++ {TERM}\n")
        assert hook.main([]) == 1

    def test_attributes_cannot_hide_a_file_as_binary(self, repo: Path) -> None:
        stage(repo, ".gitattributes", "*.md binary\n")
        stage(repo, "notes.md", f"{TERM}\n")
        assert hook.main([]) == 1

    @pytest.mark.parametrize("separator", ["\r", "\x0c", "\u2028"])
    def test_unusual_line_breaks_do_not_hide_text(self, repo: Path, separator: str) -> None:
        stage(repo, "notes.md", f"clean{separator}{TERM}\n")
        assert hook.main([]) == 1

    def test_anchored_rules_match_crlf_lines_and_pieces(
        self, repo: Path, tmp_path: Path, env: pytest.MonkeyPatch
    ) -> None:
        anchored = tmp_path / "anchored.tsv"
        anchored.write_text(f"client\ttest fixture\t^{TERM}$\n", encoding="utf-8")
        env.setenv(hook.PATH_SETTING, str(anchored))
        stage(repo, "crlf.md", f"{TERM}\r\n")
        assert hook.main([]) == 1
        git(repo, "reset", "-q")
        stage(repo, "piece.md", f"clean\r{TERM}\n")
        assert hook.main([]) == 1

    def test_anchored_exceptions_apply_to_crlf_lines(self, repo: Path, tmp_path: Path, env: pytest.MonkeyPatch) -> None:
        excused = tmp_path / "excused.tsv"
        excused.write_text(f"client\ttest fixture\t{TERM}\n!client\ttest fixture\t^ok {TERM}$\n", encoding="utf-8")
        env.setenv(hook.PATH_SETTING, str(excused))
        stage(repo, "crlf.md", f"ok {TERM}\r\n")
        assert hook.main([]) == 0

    def test_a_fake_header_after_a_form_feed_does_not_reset_the_path(self, repo: Path) -> None:
        stage(repo, "notes.md", f"x\x0cdiff --git a b\n{TERM}\n")
        assert hook.main([]) == 1

    def test_non_utf8_content_is_scanned_without_crashing(self, repo: Path) -> None:
        (repo / "blob.bin").write_bytes(b"\xff\xfe\x00 " + TERM.encode() + b"\n")
        git(repo, "add", "blob.bin")
        assert hook.main([]) == 1

    def test_clean_non_utf8_content_passes(self, repo: Path) -> None:
        (repo / "blob.bin").write_bytes(b"\xff\xfe\x00 clean\n")
        git(repo, "add", "blob.bin")
        assert hook.main([]) == 0

    def test_a_hit_inside_an_exception_passes(self, repo: Path) -> None:
        stage(repo, "notes.md", f"see docs/{TERM}.md\n")
        assert hook.main([]) == 0


@pytest.mark.usefixtures("listed")
class TestRange:
    def test_added_lines_paths_and_messages_of_the_range_are_scanned(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        base = git(repo, "rev-parse", "HEAD").strip()
        stage(repo, "a.md", "clean\n")
        git(repo, "commit", "-q", "-m", f"subject\n\nbody with {TERM}")
        assert hook.main(["--range", base, "HEAD"]) == 1
        assert "message:3  [client]" in capsys.readouterr().err

    def test_prek_refs_select_the_range(self, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        base = git(repo, "rev-parse", "HEAD").strip()
        stage(repo, "a.md", f"{TERM}\n")
        git(repo, "commit", "-q", "-m", "add")
        monkeypatch.setenv("PRE_COMMIT_FROM_REF", base)
        monkeypatch.setenv("PRE_COMMIT_TO_REF", "HEAD")
        assert hook.main([]) == 1

    def test_text_added_then_removed_inside_the_range_is_found(self, repo: Path) -> None:
        base = git(repo, "rev-parse", "HEAD").strip()
        stage(repo, "a.md", f"{TERM}\n")
        git(repo, "commit", "-q", "-m", "add")
        stage(repo, "a.md", "clean\n")
        git(repo, "commit", "-q", "-m", "remove")
        assert hook.main(["--range", base, "HEAD"]) == 1

    def test_a_merge_of_unrelated_history_is_scanned_without_crashing(self, repo: Path, tmp_path: Path) -> None:
        base = git(repo, "rev-parse", "HEAD").strip()
        other = tmp_path / "other"
        other.mkdir()
        git(other, "init", "-q", "-b", "main")
        (other / "b.md").write_text(f"{TERM}\n", encoding="utf-8")
        git(other, "add", ".")
        git(other, "commit", "-q", "-m", "other root")
        git(repo, "fetch", "-q", str(other), "main")
        git(repo, "merge", "-q", "--allow-unrelated-histories", "-m", "merge", "FETCH_HEAD")
        assert hook.main(["--range", base, "HEAD"]) == 1

    @pytest.mark.usefixtures("repo")
    def test_an_unknown_ref_is_an_error_not_a_crash(self) -> None:
        assert hook.main(["--range", "no-such-ref", "HEAD"]) == 2

    def test_a_clean_range_passes(self, repo: Path) -> None:
        base = git(repo, "rev-parse", "HEAD").strip()
        stage(repo, "a.md", "clean\n")
        git(repo, "commit", "-q", "-m", "clean")
        assert hook.main(["--range", base, "HEAD"]) == 0


@pytest.mark.usefixtures("repo", "listed")
class TestMessage:
    def test_a_listed_term_in_the_message_fails(self, tmp_path: Path) -> None:
        message = tmp_path / "COMMIT_EDITMSG"
        message.write_text(f"subject {TERM}\n", encoding="utf-8")
        assert hook.main(["--message", str(message)]) == 1

    def test_the_diff_below_the_scissors_line_is_ignored(self, tmp_path: Path) -> None:
        message = tmp_path / "COMMIT_EDITMSG"
        scissors = "# ------------------------ >8 ------------------------"
        message.write_text(f"subject\n{scissors}\n-removed {TERM}\n", encoding="utf-8")
        assert hook.main(["--message", str(message)]) == 0

    @pytest.mark.usefixtures("repo")
    def test_a_list_that_is_not_utf8_is_an_error_not_a_crash(self, tmp_path: Path, env: pytest.MonkeyPatch) -> None:
        broken = tmp_path / "broken.tsv"
        broken.write_bytes(b"client\ttest fixture\t\xff\n")
        env.setenv(hook.PATH_SETTING, str(broken))
        assert hook.main([]) == 2

    def test_a_missing_message_file_is_an_error_not_a_crash(self, tmp_path: Path) -> None:
        assert hook.main(["--message", str(tmp_path / "absent")]) == 2

    def test_comment_lines_are_ignored(self, tmp_path: Path) -> None:
        message = tmp_path / "COMMIT_EDITMSG"
        message.write_text(f"subject\n# {TERM} in a git comment\n", encoding="utf-8")
        assert hook.main(["--message", str(message)]) == 0


class TestWhereTheListComesFrom:
    def test_no_list_passes_and_says_nothing_was_checked(self, repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
        stage(repo, "a.md", f"{TERM}\n")
        assert hook.main([]) == 0
        assert "nothing checked" in capsys.readouterr().out

    @pytest.mark.usefixtures("repo")
    def test_no_list_fails_when_one_is_required(self) -> None:
        assert hook.main(["--require-list"]) == 2

    def test_the_default_path_is_read_when_the_setting_is_unset(self, repo: Path, tmp_path: Path) -> None:
        default = tmp_path / "home" / ".denylist.tsv"
        default.parent.mkdir()
        default.write_text(LIST, encoding="utf-8")
        stage(repo, "a.md", f"{TERM}\n")
        assert hook.main([]) == 1

    def test_a_list_inside_the_repository_is_refused(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        (repo / "list.tsv").write_text(LIST, encoding="utf-8")
        monkeypatch.setenv(hook.PATH_SETTING, str(repo / "list.tsv"))
        assert hook.main([]) == 2
        assert "outside the repository" in capsys.readouterr().err

    @pytest.mark.usefixtures("repo")
    def test_a_missing_list_file_is_an_error(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        monkeypatch.setenv(hook.PATH_SETTING, str(tmp_path / "absent.tsv"))
        assert hook.main([]) == 2

    def test_outside_a_repository_only_the_file_check_applies(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "list.tsv").write_text(LIST, encoding="utf-8")
        monkeypatch.chdir(elsewhere)
        assert len(hook.load_list(str(elsewhere / "list.tsv"))) == 1


class TestListFormat:
    @pytest.mark.parametrize(
        ("text", "reason"),
        [
            ("client\tonly two fields\n", "expected 3"),
            ("client\tsource\t(unclosed\n", "does not compile"),
            ("category\tsource\tpattern\n", "holds no rule"),
            ("client\ts\tx\n!other\ts\ty\n", "no rule names"),
        ],
    )
    def test_a_malformed_list_is_refused(self, text: str, reason: str) -> None:
        with pytest.raises(hook.ListError, match=reason):
            hook.parse(text)

    def test_blank_rows_and_the_header_are_skipped(self) -> None:
        assert [rule.category for rule in hook.parse(f"{LIST}\n\n")] == ["client"]

    def test_a_finding_is_reported_once_per_place_and_category(self) -> None:
        rules = hook.parse(LIST)
        assert len(hook.scan([("a:1", f"{TERM} {TERM}"), ("a:1", TERM)], rules)) == 1


@pytest.mark.usefixtures("repo")
class TestStore:
    @pytest.fixture
    def gh_log(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        log = tmp_path / "gh.log"
        fake = bin_dir / "gh"
        fake.write_text(f'#!/bin/sh\necho "$@" >> {log}\ncat >> {log}\n', encoding="utf-8")
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
        return log

    def test_store_validates_and_sets_the_secret_of_each_repo(self, tmp_path: Path, gh_log: Path) -> None:
        listed = tmp_path / "list.tsv"
        listed.write_text(LIST, encoding="utf-8")
        assert hook.main(["--store", str(listed), "--repo", "o/a", "--repo", "o/b"]) == 0
        log = gh_log.read_text(encoding="utf-8")
        assert "secret set DENYLIST --repo o/a" in log
        assert "secret set DENYLIST --repo o/b" in log
        assert log.count(TERM) == 4

    def test_store_without_repo_targets_the_current_one(self, tmp_path: Path, gh_log: Path) -> None:
        listed = tmp_path / "list.tsv"
        listed.write_text(LIST, encoding="utf-8")
        assert hook.main(["--store", str(listed)]) == 0
        assert "secret set DENYLIST\n" in gh_log.read_text(encoding="utf-8")

    def test_a_gh_failure_is_an_error_not_a_crash(self, tmp_path: Path, gh_log: Path) -> None:
        (tmp_path / "bin" / "gh").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        listed = tmp_path / "list.tsv"
        listed.write_text(LIST, encoding="utf-8")
        assert hook.main(["--store", str(listed)]) == 2
        assert not gh_log.exists()

    def test_an_invalid_list_is_never_stored(self, tmp_path: Path, gh_log: Path) -> None:
        listed = tmp_path / "list.tsv"
        listed.write_text("client\tbroken\n", encoding="utf-8")
        assert hook.main(["--store", str(listed)]) == 2
        assert not gh_log.exists()


class TestCi:
    def commit(self, repo: Path, text: str) -> str:
        stage(repo, "a.md", text)
        git(repo, "commit", "-q", "-m", "change")
        return git(repo, "rev-parse", "HEAD").strip()

    def test_the_event_base_is_used_when_it_exists(self, repo: Path) -> None:
        base = git(repo, "rev-parse", "HEAD").strip()
        self.commit(repo, "one\n")
        assert hook.ci_base(base, "main") == base

    def test_a_new_branch_push_scans_from_where_it_left_the_default_branch(self, repo: Path) -> None:
        fork_point = git(repo, "rev-parse", "HEAD").strip()
        git(repo, "update-ref", "refs/remotes/origin/main", fork_point)
        self.commit(repo, "one\n")
        self.commit(repo, "two\n")
        assert hook.ci_base("0" * 40, "main") == fork_point

    def test_an_unreachable_base_after_a_force_push_falls_back(self, repo: Path) -> None:
        fork_point = git(repo, "rev-parse", "HEAD").strip()
        git(repo, "update-ref", "refs/remotes/origin/main", fork_point)
        self.commit(repo, "one\n")
        assert hook.ci_base("1" * 40, "main") == fork_point

    def test_on_the_default_branch_itself_only_the_last_commit_is_scanned(self, repo: Path) -> None:
        parent = git(repo, "rev-parse", "HEAD").strip()
        head = self.commit(repo, "one\n")
        git(repo, "update-ref", "refs/remotes/origin/main", head)
        assert hook.ci_base("", "main") == parent

    @pytest.mark.usefixtures("repo")
    def test_a_single_commit_repository_has_no_base(self) -> None:
        assert hook.ci_base("", "") is None

    @pytest.mark.usefixtures("listed")
    def test_the_root_commit_is_scanned_when_there_is_no_base(self, tmp_path: Path, env: pytest.MonkeyPatch) -> None:
        fresh = tmp_path / "fresh"
        fresh.mkdir()
        git(fresh, "init", "-q", "-b", "main")
        (fresh / "a.md").write_text(f"{TERM}\n", encoding="utf-8")
        git(fresh, "add", ".")
        git(fresh, "commit", "-q", "-m", "first")
        env.chdir(fresh)
        assert hook.main(["--ci"]) == 1

    @pytest.mark.usefixtures("listed")
    def test_a_shallow_checkout_cannot_be_checked(self, repo: Path, tmp_path: Path, env: pytest.MonkeyPatch) -> None:
        self.commit(repo, "one\n")
        shallow = tmp_path / "shallow"
        git(tmp_path, "clone", "-q", "--depth", "1", f"file://{repo}", str(shallow))
        env.chdir(shallow)
        assert hook.main(["--ci"]) == 2

    @pytest.mark.usefixtures("listed")
    def test_ci_mode_scans_the_commits_since_the_base(self, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        base = git(repo, "rev-parse", "HEAD").strip()
        self.commit(repo, f"{TERM}\n")
        self.commit(repo, "clean\n")
        monkeypatch.setenv("DENYLIST_EVENT_BASE", base)
        assert hook.main(["--ci"]) == 1

    @pytest.mark.usefixtures("repo")
    def test_ci_without_a_list_fails(self) -> None:
        assert hook.main(["--ci"]) == 2

    @pytest.mark.usefixtures("repo")
    def test_ci_without_a_list_passes_when_github_withholds_the_secret(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setenv("DENYLIST_WITHHELD", "yes")
        assert hook.main(["--ci"]) == 0
        assert "withholds" in capsys.readouterr().out
