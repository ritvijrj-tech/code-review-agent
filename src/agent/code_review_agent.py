"""
CodeReviewAgent - the orchestration layer.

Flow for a PR review:
  1. Connect to the GitHub MCP server (src/mcp_server/github_server.py) over
     stdio and fetch PR metadata + changed files (content + diff patch).
  2. Run deterministic static analysis (src/analysis/static_analyzer.py) and
     security pattern scanning (src/analysis/security_rules.py) per file.
  3. Optionally run duplicate-code detection across changed Python functions
     using CodeBERT embeddings (src/models/code_embedder.py).
  4. Use an open-source LLM (src/models/review_generator.py) to turn the
     deterministic findings into natural-language review comments and an
     overall PR summary.
  5. Aggregate everything into a structured report (and hand it to
     src/reporting/report_generator.py for Markdown rendering).
  6. Optionally post the summary back to GitHub as a PR comment, via the
     same MCP server (gated behind ALLOW_WRITE_OPERATIONS).
"""
import time
from typing import Dict, List, Optional

from src.config import settings
from src.mcp_client.client import github_mcp_session
from src.analysis import static_analyzer, security_rules
from src.models.review_generator import get_review_generator
from src.models.code_embedder import get_code_embedder


class CodeReviewAgent:
    def __init__(self):
        self._review_generator = None
        self._code_embedder = None

    @property
    def review_generator(self):
        if self._review_generator is None:
            self._review_generator = get_review_generator()
        return self._review_generator

    @property
    def code_embedder(self):
        if self._code_embedder is None:
            self._code_embedder = get_code_embedder()
        return self._code_embedder

    def _is_supported(self, filename: str) -> bool:
        return any(filename.endswith(ext) for ext in settings.SUPPORTED_EXTENSIONS)

    def _analyze_single_file(self, filename: str, content: Optional[str], patch: Optional[str],
                              include_ai_comment: bool, include_summary: bool) -> Dict:
        static_findings = []
        security_findings = []

        if content:
            truncated = content[: settings.MAX_FILE_CHARS_FOR_STATIC_ANALYSIS]
            static_findings = [f.to_dict() for f in static_analyzer.analyze_file(truncated, filename)]
            security_findings = [f.to_dict() for f in security_rules.scan(truncated)]

        diff_summary = None
        if include_summary:
            diff_summary = self.review_generator.summarize_diff(filename, patch)

        ai_comment = None
        if include_ai_comment:
            ai_comment = self.review_generator.generate_review_comment(
                filename, patch, static_findings, security_findings
            )

        severity_counts = {"critical": 0, "high": 0, "medium": 0, "low": 0, "info": 0}
        for f in static_findings + security_findings:
            severity_counts[f["severity"]] = severity_counts.get(f["severity"], 0) + 1

        return {
            "filename": filename,
            "diff_summary": diff_summary,
            "static_findings": static_findings,
            "security_findings": security_findings,
            "ai_review_comment": ai_comment,
            "severity_counts": severity_counts,
        }

    async def review_pull_request(
        self,
        repo: str,
        pr_number: int,
        include_duplicate_detection: bool = True,
        post_comment: bool = False,
    ) -> Dict:
        t0 = time.time()

        async with github_mcp_session() as mcp:
            pr_meta = await mcp.call("get_pull_request", repo=repo, pr_number=pr_number)
            changed_files = await mcp.call("get_pull_request_files", repo=repo, pr_number=pr_number)

        reviewable = [f for f in changed_files if self._is_supported(f["filename"]) and f["status"] != "removed"]
        reviewable = reviewable[: settings.MAX_FILES_PER_REVIEW]
        skipped = len(changed_files) - len(reviewable)

        file_reports = []
        all_functions: Dict[str, str] = {}
        for f in reviewable:
            report = self._analyze_single_file(
                f["filename"], f.get("content"), f.get("patch"),
                include_ai_comment=True, include_summary=True,
            )
            file_reports.append(report)
            if f["filename"].endswith(".py") and f.get("content"):
                all_functions.update(static_analyzer.extract_python_functions(f["content"], f["filename"]))

        duplicate_pairs = []
        if include_duplicate_detection and len(all_functions) > 1:
            duplicate_pairs = self.code_embedder.find_duplicates(all_functions)

        totals = {"critical": 0, "high": 0, "medium": 0, "low": 0, "info": 0}
        for report in file_reports:
            for sev, count in report["severity_counts"].items():
                totals[sev] += count

        overall_summary = self.review_generator.generate_pr_summary(
            [r["diff_summary"] for r in file_reports if r["diff_summary"]],
            total_critical=totals["critical"],
            total_high=totals["high"],
            total_other=totals["medium"] + totals["low"] + totals["info"],
        )

        result = {
            "repo": repo,
            "pr_number": pr_number,
            "pr_title": pr_meta.get("title"),
            "pr_author": pr_meta.get("author"),
            "pr_url": pr_meta.get("url"),
            "files_changed_total": len(changed_files),
            "files_reviewed": len(reviewable),
            "files_skipped": skipped,
            "file_reports": file_reports,
            "duplicate_code_pairs": [
                {"a": a, "b": b, "similarity": sim} for a, b, sim in duplicate_pairs
            ],
            "severity_totals": totals,
            "overall_summary": overall_summary,
            "comment_posted": False,
            "meta": {"latency_ms": round((time.time() - t0) * 1000, 1)},
        }

        if post_comment:
            comment_body = self._build_comment_markdown(result)
            async with github_mcp_session() as mcp:
                post_result = await mcp.call(
                    "post_pr_review_comment", repo=repo, pr_number=pr_number, body=comment_body
                )
            result["comment_posted"] = post_result.get("posted", False)
            result["comment_post_result"] = post_result

        return result

    async def review_repository(
        self,
        repo: str,
        ref: Optional[str] = None,
        max_files: Optional[int] = None,
    ) -> Dict:
        t0 = time.time()
        max_files = max_files or settings.MAX_FILES_PER_REVIEW

        async with github_mcp_session() as mcp:
            repo_info = await mcp.call("get_repository_info", repo=repo)
            all_paths = await mcp.call(
                "list_repository_files", repo=repo, ref=ref, extensions=settings.SUPPORTED_EXTENSIONS
            )
            paths = all_paths[:max_files]

            file_reports = []
            for path in paths:
                file_data = await mcp.call("get_file_content", repo=repo, path=path, ref=ref)
                report = self._analyze_single_file(
                    path, file_data.get("content"), patch=None,
                    include_ai_comment=False, include_summary=False,
                )
                file_reports.append(report)

        totals = {"critical": 0, "high": 0, "medium": 0, "low": 0, "info": 0}
        for report in file_reports:
            for sev, count in report["severity_counts"].items():
                totals[sev] += count

        return {
            "repo": repo,
            "ref": ref or repo_info.get("default_branch"),
            "files_in_repo_matching_filter": len(all_paths),
            "files_reviewed": len(file_reports),
            "file_reports": file_reports,
            "severity_totals": totals,
            "meta": {"latency_ms": round((time.time() - t0) * 1000, 1)},
        }

    @staticmethod
    def _build_comment_markdown(result: Dict) -> str:
        totals = result["severity_totals"]
        lines = [
            "## 🤖 Automated Code Review",
            "",
            result["overall_summary"],
            "",
            f"**Findings:** {totals['critical']} critical, {totals['high']} high, "
            f"{totals['medium']} medium, {totals['low']} low, {totals['info']} info "
            f"across {result['files_reviewed']} file(s).",
            "",
            "_Generated by an open-source, Hugging Face-powered review agent. "
            "Please verify findings before acting on them._",
        ]
        return "\n".join(lines)


_agent_singleton: Optional[CodeReviewAgent] = None


def get_agent() -> CodeReviewAgent:
    global _agent_singleton
    if _agent_singleton is None:
        _agent_singleton = CodeReviewAgent()
    return _agent_singleton
