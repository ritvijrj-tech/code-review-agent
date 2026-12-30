"""
Command-line interface for the MCP-based Code Analysis & Review Agent.

Examples:
    python -m src.cli pr --repo owner/repo-name --pr 42
    python -m src.cli pr --repo owner/repo-name --pr 42 --post-comment
    python -m src.cli repo --repo owner/repo-name --ref main --max-files 30
"""
import argparse
import asyncio
import json

from src.agent.code_review_agent import get_agent
from src.reporting.report_generator import (
    render_pr_report_markdown, render_repo_report_markdown, save_report,
)


async def run_pr(args):
    agent = get_agent()
    result = await agent.review_pull_request(
        repo=args.repo,
        pr_number=args.pr,
        include_duplicate_detection=not args.no_duplicates,
        post_comment=args.post_comment,
    )
    markdown = render_pr_report_markdown(result)
    path = save_report(markdown, args.repo.replace("/", "-"), f"pr{args.pr}")
    print(f"Report saved to: {path}\n")
    print(json.dumps({k: v for k, v in result.items() if k != "file_reports"}, indent=2))


async def run_repo(args):
    agent = get_agent()
    result = await agent.review_repository(repo=args.repo, ref=args.ref, max_files=args.max_files)
    markdown = render_repo_report_markdown(result)
    path = save_report(markdown, args.repo.replace("/", "-"), "repo-scan")
    print(f"Report saved to: {path}\n")
    print(json.dumps({k: v for k, v in result.items() if k != "file_reports"}, indent=2))


def main():
    parser = argparse.ArgumentParser(description="MCP-Based Intelligent Code Analysis & Review Agent")
    subparsers = parser.add_subparsers(dest="command", required=True)

    pr_parser = subparsers.add_parser("pr", help="Review a single pull request")
    pr_parser.add_argument("--repo", required=True, help="owner/repo-name")
    pr_parser.add_argument("--pr", type=int, required=True, help="Pull request number")
    pr_parser.add_argument("--post-comment", action="store_true", help="Post summary back to the PR (requires ALLOW_WRITE_OPERATIONS=true)")
    pr_parser.add_argument("--no-duplicates", action="store_true", help="Skip duplicate-code detection")

    repo_parser = subparsers.add_parser("repo", help="Scan files across a repository")
    repo_parser.add_argument("--repo", required=True, help="owner/repo-name")
    repo_parser.add_argument("--ref", default=None, help="Branch/tag/SHA (defaults to default branch)")
    repo_parser.add_argument("--max-files", type=int, default=None, help="Max files to scan")

    args = parser.parse_args()

    if args.command == "pr":
        asyncio.run(run_pr(args))
    elif args.command == "repo":
        asyncio.run(run_repo(args))


if __name__ == "__main__":
    main()
