"""
GitHub MCP Server

Exposes GitHub repository and pull-request data as MCP tools, so any MCP
client (this project's own agent, Claude Desktop, or another MCP-aware
application) can read — and optionally write to — a GitHub repo through a
standard, inspectable tool-calling interface rather than a bespoke API client
baked into the agent.

Run standalone (useful for testing with the MCP inspector):
    mcp dev src/mcp_server/github_server.py

Run over stdio (how the agent actually talks to it):
    python -m src.mcp_server.github_server
"""
import base64
from typing import Any, Dict, List, Optional

from github import Github, Auth
from github.GithubException import GithubException

try:
    # mcp SDK v2 ("mcp" package >= 2.0, the current default install)
    from mcp.server import MCPServer as _MCPServerClass
except ImportError:
    # mcp SDK v1 (older pinned installs)
    from mcp.server.fastmcp import FastMCP as _MCPServerClass

from src.config import settings

mcp = _MCPServerClass("github-code-review")

# NOTE on return type annotations below: every tool here is explicitly typed
# as Dict[str, Any] / List[Dict[str, Any]] / List[str] rather than bare
# `dict`/`list`. The MCP SDK only generates a structured-output JSON schema
# (and therefore populates `structured_content` for clients) when the return
# type is a *parameterized* type; a bare `dict` or `list` produces no schema,
# forcing clients to fall back to parsing text content blocks instead. Being
# explicit here keeps structured output working for any MCP client.


def _client() -> Github:
    if not settings.GITHUB_TOKEN:
        raise RuntimeError(
            "GITHUB_TOKEN is not set. Create a GitHub personal access token "
            "(repo scope for private repos, public_repo is enough for public "
            "ones) and set it in your .env file."
        )
    return Github(auth=Auth.Token(settings.GITHUB_TOKEN))


@mcp.tool()
def get_repository_info(repo: str) -> Dict[str, Any]:
    """Get basic metadata about a GitHub repository.

    Args:
        repo: Full repository name, e.g. "owner/repo-name".
    """
    gh = _client()
    r = gh.get_repo(repo)
    return {
        "full_name": r.full_name,
        "description": r.description,
        "default_branch": r.default_branch,
        "language": r.language,
        "stars": r.stargazers_count,
        "open_issues": r.open_issues_count,
        "visibility": "private" if r.private else "public",
        "url": r.html_url,
    }


@mcp.tool()
def list_pull_requests(repo: str, state: str = "open", limit: int = 20) -> List[Dict[str, Any]]:
    """List pull requests for a repository.

    Args:
        repo: Full repository name, e.g. "owner/repo-name".
        state: "open", "closed", or "all".
        limit: Max number of PRs to return.
    """
    gh = _client()
    r = gh.get_repo(repo)
    prs = []
    for pr in r.get_pulls(state=state)[:limit]:
        prs.append({
            "number": pr.number,
            "title": pr.title,
            "author": pr.user.login if pr.user else None,
            "state": pr.state,
            "created_at": pr.created_at.isoformat() if pr.created_at else None,
            "changed_files": pr.changed_files,
            "additions": pr.additions,
            "deletions": pr.deletions,
            "url": pr.html_url,
        })
    return prs


@mcp.tool()
def get_pull_request(repo: str, pr_number: int) -> Dict[str, Any]:
    """Get details of a single pull request, including its base/head refs
    needed to fetch file contents at the right commit.

    Args:
        repo: Full repository name, e.g. "owner/repo-name".
        pr_number: Pull request number.
    """
    gh = _client()
    r = gh.get_repo(repo)
    pr = r.get_pull(pr_number)
    return {
        "number": pr.number,
        "title": pr.title,
        "body": pr.body,
        "author": pr.user.login if pr.user else None,
        "state": pr.state,
        "base_ref": pr.base.ref,
        "base_sha": pr.base.sha,
        "head_ref": pr.head.ref,
        "head_sha": pr.head.sha,
        "changed_files": pr.changed_files,
        "additions": pr.additions,
        "deletions": pr.deletions,
        "mergeable": pr.mergeable,
        "url": pr.html_url,
    }


@mcp.tool()
def get_pull_request_files(repo: str, pr_number: int) -> List[Dict[str, Any]]:
    """Get the list of changed files in a pull request, including each
    file's unified diff patch and its full content at the PR's head commit.

    Args:
        repo: Full repository name, e.g. "owner/repo-name".
        pr_number: Pull request number.
    """
    gh = _client()
    r = gh.get_repo(repo)
    pr = r.get_pull(pr_number)
    results = []
    for f in pr.get_files():
        content = None
        if f.status != "removed":
            try:
                blob = r.get_contents(f.filename, ref=pr.head.sha)
                if isinstance(blob, list):
                    content = None  # it's a directory, shouldn't happen for a file entry
                elif blob.encoding == "base64":
                    content = base64.b64decode(blob.content).decode("utf-8", errors="replace")
            except GithubException:
                content = None
        results.append({
            "filename": f.filename,
            "status": f.status,  # added | modified | removed | renamed
            "additions": f.additions,
            "deletions": f.deletions,
            "patch": f.patch,  # unified diff hunk, may be None for binary/huge files
            "content": content,
        })
    return results


@mcp.tool()
def get_file_content(repo: str, path: str, ref: Optional[str] = None) -> Dict[str, Any]:
    """Get the raw content of a single file in a repository at a given ref.

    Args:
        repo: Full repository name, e.g. "owner/repo-name".
        path: File path within the repo, e.g. "src/app.py".
        ref: Branch, tag, or commit SHA. Defaults to the repo's default branch.
    """
    gh = _client()
    r = gh.get_repo(repo)
    ref = ref or r.default_branch
    blob = r.get_contents(path, ref=ref)
    if isinstance(blob, list):
        raise ValueError(f"{path} is a directory, not a file.")
    content = base64.b64decode(blob.content).decode("utf-8", errors="replace") if blob.encoding == "base64" else blob.content
    return {"path": path, "ref": ref, "content": content, "size": blob.size}


@mcp.tool()
def list_repository_files(repo: str, ref: Optional[str] = None, extensions: Optional[List[str]] = None) -> List[str]:
    """List file paths in a repository (recursively), optionally filtered by
    extension. Uses the Git Tree API so this works even for large repos
    without walking directories one at a time.

    Args:
        repo: Full repository name, e.g. "owner/repo-name".
        ref: Branch, tag, or commit SHA. Defaults to the repo's default branch.
        extensions: e.g. [".py", ".js"]. If omitted, returns all files.
    """
    gh = _client()
    r = gh.get_repo(repo)
    ref = ref or r.default_branch
    tree = r.get_git_tree(ref, recursive=True)
    paths = [item.path for item in tree.tree if item.type == "blob"]
    if extensions:
        paths = [p for p in paths if any(p.endswith(ext) for ext in extensions)]
    return paths


@mcp.tool()
def get_recent_commits(repo: str, limit: int = 10, ref: Optional[str] = None) -> List[Dict[str, Any]]:
    """List recent commits on a branch.

    Args:
        repo: Full repository name, e.g. "owner/repo-name".
        limit: Max number of commits to return.
        ref: Branch, tag, or commit SHA. Defaults to the repo's default branch.
    """
    gh = _client()
    r = gh.get_repo(repo)
    ref = ref or r.default_branch
    commits = []
    for c in r.get_commits(sha=ref)[:limit]:
        commits.append({
            "sha": c.sha,
            "message": c.commit.message,
            "author": c.commit.author.name if c.commit.author else None,
            "date": c.commit.author.date.isoformat() if c.commit.author else None,
            "url": c.html_url,
        })
    return commits


@mcp.tool()
def post_pr_review_comment(repo: str, pr_number: int, body: str) -> Dict[str, Any]:
    """Post a general (issue-style) comment on a pull request — e.g. an
    overall AI-generated review summary. This is a WRITE operation and is
    disabled unless ALLOW_WRITE_OPERATIONS=true is set in the environment.

    Args:
        repo: Full repository name, e.g. "owner/repo-name".
        pr_number: Pull request number.
        body: Markdown-formatted comment body.
    """
    if not settings.ALLOW_WRITE_OPERATIONS:
        return {
            "posted": False,
            "reason": "Write operations are disabled. Set ALLOW_WRITE_OPERATIONS=true to allow posting comments.",
        }
    gh = _client()
    r = gh.get_repo(repo)
    issue = r.get_issue(pr_number)  # PRs are issues under the hood in the GitHub API
    comment = issue.create_comment(body)
    return {"posted": True, "comment_id": comment.id, "url": comment.html_url}


if __name__ == "__main__":
    mcp.run(transport="stdio")
