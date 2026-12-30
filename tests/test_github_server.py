"""
Tests the GitHub MCP server's tool *logic* directly (calling the plain
Python functions the @mcp.tool() decorator wraps) with PyGithub mocked out,
so these run fully offline with no GitHub token or network access.

The MCP transport/wire-protocol behavior itself (stdio, structured_content,
etc.) is covered separately — see the manual smoke test in README's
"Inspecting the MCP server directly" section.
"""
import base64
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.mcp_server import github_server


class FakeUser:
    def __init__(self, login):
        self.login = login


class FakeRef:
    def __init__(self, ref, sha):
        self.ref = ref
        self.sha = sha


class FakePullRequest:
    def __init__(self, number, title, body="", author="octocat"):
        self.number = number
        self.title = title
        self.body = body
        self.user = FakeUser(author)
        self.state = "open"
        self.created_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.changed_files = 2
        self.additions = 10
        self.deletions = 2
        self.html_url = f"https://github.com/x/y/pull/{number}"
        self.base = FakeRef("main", "basesha123")
        self.head = FakeRef("feature", "headsha456")
        self.mergeable = True
        self._files = []

    def get_files(self):
        return self._files


class FakeFile:
    def __init__(self, filename, status="modified", patch="+x = 1\n", additions=1, deletions=0):
        self.filename = filename
        self.status = status
        self.patch = patch
        self.additions = additions
        self.deletions = deletions


class FakeContentFile:
    def __init__(self, text: str, size: int = None):
        self.encoding = "base64"
        self.content = base64.b64encode(text.encode()).decode()
        self.size = size or len(text)


class FakeTreeItem:
    def __init__(self, path, type_="blob"):
        self.path = path
        self.type = type_


class FakeTree:
    def __init__(self, items):
        self.tree = items


class FakeCommitAuthor:
    def __init__(self, name):
        self.name = name
        self.date = datetime(2026, 1, 1, tzinfo=timezone.utc)


class FakeCommitInner:
    def __init__(self, message, author_name):
        self.message = message
        self.author = FakeCommitAuthor(author_name)


class FakeCommit:
    def __init__(self, sha, message, author_name):
        self.sha = sha
        self.commit = FakeCommitInner(message, author_name)
        self.html_url = f"https://github.com/x/y/commit/{sha}"


class FakeComment:
    def __init__(self):
        self.id = 999
        self.html_url = "https://github.com/x/y/pull/1#issuecomment-999"


class FakeIssue:
    def create_comment(self, body):
        return FakeComment()


class SliceableList(list):
    """PyGithub's PaginatedList supports slicing; a plain list already does too,
    but this makes the intent explicit in the fakes below."""
    pass


class FakeRepo:
    def __init__(self):
        self.full_name = "x/y"
        self.description = "A test repo"
        self.default_branch = "main"
        self.language = "Python"
        self.stargazers_count = 42
        self.open_issues_count = 3
        self.private = False
        self.html_url = "https://github.com/x/y"
        self._pulls = {}
        self._contents = {}
        self._tree_items = []
        self._commits = []

    def get_pulls(self, state="open"):
        return SliceableList(self._pulls.values())

    def get_pull(self, number):
        return self._pulls[number]

    def get_contents(self, path, ref=None):
        return self._contents[path]

    def get_git_tree(self, ref, recursive=True):
        return FakeTree(self._tree_items)

    def get_commits(self, sha=None):
        return SliceableList(self._commits)

    def get_issue(self, number):
        return FakeIssue()


@pytest.fixture
def fake_repo(monkeypatch):
    repo = FakeRepo()
    fake_gh = MagicMock()
    fake_gh.get_repo.return_value = repo
    monkeypatch.setattr(github_server, "_client", lambda: fake_gh)
    return repo


def test_get_repository_info(fake_repo):
    result = github_server.get_repository_info("x/y")
    assert result["full_name"] == "x/y"
    assert result["visibility"] == "public"
    assert result["stars"] == 42


def test_list_pull_requests(fake_repo):
    fake_repo._pulls[1] = FakePullRequest(1, "Add feature")
    fake_repo._pulls[2] = FakePullRequest(2, "Fix bug")
    result = github_server.list_pull_requests("x/y", state="open", limit=20)
    assert len(result) == 2
    assert {r["number"] for r in result} == {1, 2}
    assert result[0]["author"] == "octocat"


def test_get_pull_request(fake_repo):
    fake_repo._pulls[5] = FakePullRequest(5, "Refactor module")
    result = github_server.get_pull_request("x/y", 5)
    assert result["number"] == 5
    assert result["base_ref"] == "main"
    assert result["head_sha"] == "headsha456"


def test_get_pull_request_files(fake_repo):
    pr = FakePullRequest(7, "Add validation")
    pr._files = [FakeFile("app.py", patch="+eval(x)\n")]
    fake_repo._pulls[7] = pr
    fake_repo._contents["app.py"] = FakeContentFile("eval(x)\nprint('done')\n")

    result = github_server.get_pull_request_files("x/y", 7)
    assert len(result) == 1
    assert result[0]["filename"] == "app.py"
    assert "eval(x)" in result[0]["content"]


def test_get_pull_request_files_skips_removed(fake_repo):
    pr = FakePullRequest(8, "Remove old file")
    pr._files = [FakeFile("old.py", status="removed", patch=None)]
    fake_repo._pulls[8] = pr

    result = github_server.get_pull_request_files("x/y", 8)
    assert result[0]["content"] is None


def test_get_file_content(fake_repo):
    fake_repo._contents["README.md"] = FakeContentFile("# Hello\n")
    result = github_server.get_file_content("x/y", "README.md", ref="main")
    assert result["content"] == "# Hello\n"
    assert result["ref"] == "main"


def test_list_repository_files_filters_by_extension(fake_repo):
    fake_repo._tree_items = [
        FakeTreeItem("app.py"),
        FakeTreeItem("README.md"),
        FakeTreeItem("src/utils.py"),
        FakeTreeItem("src", type_="tree"),
    ]
    result = github_server.list_repository_files("x/y", extensions=[".py"])
    assert set(result) == {"app.py", "src/utils.py"}


def test_get_recent_commits(fake_repo):
    fake_repo._commits = [
        FakeCommit("sha1", "Initial commit", "octocat"),
        FakeCommit("sha2", "Fix typo", "octocat"),
    ]
    result = github_server.get_recent_commits("x/y", limit=10)
    assert len(result) == 2
    assert result[0]["sha"] == "sha1"


def test_post_pr_review_comment_blocked_by_default(fake_repo, monkeypatch):
    # `settings` is a frozen dataclass instance, so we swap the whole module-level
    # reference rather than mutate one of its attributes.
    monkeypatch.setattr(github_server, "settings", SimpleNamespace(ALLOW_WRITE_OPERATIONS=False))
    result = github_server.post_pr_review_comment("x/y", 1, "Nice work!")
    assert result["posted"] is False


def test_post_pr_review_comment_allowed(fake_repo, monkeypatch):
    monkeypatch.setattr(github_server, "settings", SimpleNamespace(ALLOW_WRITE_OPERATIONS=True))
    result = github_server.post_pr_review_comment("x/y", 1, "Nice work!")
    assert result["posted"] is True
    assert "url" in result
