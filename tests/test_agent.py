"""
Tests the agent's orchestration logic with the MCP session and HF models
mocked out, so these run fast and offline (no GitHub token, no model
download needed). The static_analyzer/security_rules logic itself is
exercised for real since those are pure functions with no external deps.
"""
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.agent.code_review_agent import CodeReviewAgent


class FakeMCPSession:
    def __init__(self, responses: dict):
        self._responses = responses

    async def call(self, tool_name: str, **kwargs):
        return self._responses[tool_name]


def _fake_session_factory(responses: dict):
    @asynccontextmanager
    async def _factory():
        yield FakeMCPSession(responses)
    return _factory


@pytest.fixture
def agent_with_mocks():
    agent = CodeReviewAgent()

    fake_generator = MagicMock()
    fake_generator.summarize_diff.return_value = "Adds input validation."
    fake_generator.generate_review_comment.return_value = "Looks fine, but watch the eval() call."
    fake_generator.generate_pr_summary.return_value = "Overall this PR is mostly safe; one critical issue to fix."
    agent._review_generator = fake_generator

    fake_embedder = MagicMock()
    fake_embedder.find_duplicates.return_value = []
    agent._code_embedder = fake_embedder

    return agent


@pytest.mark.asyncio
async def test_review_pull_request_flags_security_issue(agent_with_mocks):
    responses = {
        "get_pull_request": {
            "number": 42, "title": "Add config loader", "author": "octocat", "url": "https://github.com/x/y/pull/42",
        },
        "get_pull_request_files": [
            {
                "filename": "config.py",
                "status": "modified",
                "patch": "+value = eval(raw_input)\n",
                "content": "value = eval(raw_input)\n",
            }
        ],
    }
    with patch(
        "src.agent.code_review_agent.github_mcp_session",
        _fake_session_factory(responses),
    ):
        result = await agent_with_mocks.review_pull_request("x/y", 42, include_duplicate_detection=False)

    assert result["pr_number"] == 42
    assert result["files_reviewed"] == 1
    assert result["severity_totals"]["critical"] == 1
    file_report = result["file_reports"][0]
    assert any(f["rule_id"] == "DANGEROUS_EVAL" for f in file_report["security_findings"])


@pytest.mark.asyncio
async def test_review_pull_request_skips_unsupported_files(agent_with_mocks):
    responses = {
        "get_pull_request": {"number": 1, "title": "Update docs", "author": "octocat", "url": "https://x"},
        "get_pull_request_files": [
            {"filename": "README.md", "status": "modified", "patch": "+hello\n", "content": "hello\n"},
        ],
    }
    with patch(
        "src.agent.code_review_agent.github_mcp_session",
        _fake_session_factory(responses),
    ):
        result = await agent_with_mocks.review_pull_request("x/y", 1, include_duplicate_detection=False)

    assert result["files_reviewed"] == 0
    assert result["files_skipped"] == 1


@pytest.mark.asyncio
async def test_review_repository_aggregates_findings(agent_with_mocks):
    responses = {
        "get_repository_info": {"default_branch": "main"},
        "list_repository_files": ["app.py", "utils.py"],
        "get_file_content": {"path": "app.py", "ref": "main", "content": "password = 'hunter2hunter2'\n"},
    }
    with patch(
        "src.agent.code_review_agent.github_mcp_session",
        _fake_session_factory(responses),
    ):
        result = await agent_with_mocks.review_repository("x/y", max_files=2)

    assert result["files_reviewed"] == 2
    assert result["severity_totals"]["critical"] >= 1
