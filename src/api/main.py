"""
FastAPI service exposing the MCP-based Code Analysis & Review Agent.

Run locally:
    uvicorn src.api.main:app --reload --port 8010

Docs: http://localhost:8010/docs
"""
import logging

from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse

from src.agent.code_review_agent import get_agent
from src.api.schemas import ReviewPRRequest, ReviewRepoRequest, HealthResponse
from src.config import settings
from src.reporting.report_generator import (
    render_pr_report_markdown, render_repo_report_markdown, save_report,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("code_review_agent.api")

app = FastAPI(
    title="MCP-Based Intelligent Code Analysis & Review Agent",
    description="Reviews GitHub PRs/repos via MCP, using open-source Hugging Face models + static analysis.",
    version="1.0.0",
)


@app.get("/health", response_model=HealthResponse)
def health():
    return HealthResponse(
        status="ok",
        github_configured=bool(settings.GITHUB_TOKEN),
        allow_write_operations=settings.ALLOW_WRITE_OPERATIONS,
        review_model=settings.REVIEW_LLM_MODEL,
    )


@app.post("/review/pr")
async def review_pr(req: ReviewPRRequest):
    try:
        agent = get_agent()
        result = await agent.review_pull_request(
            repo=req.repo,
            pr_number=req.pr_number,
            include_duplicate_detection=req.include_duplicate_detection,
            post_comment=req.post_comment,
        )
        markdown = render_pr_report_markdown(result)
        report_path = save_report(markdown, req.repo.replace("/", "-"), f"pr{req.pr_number}")
        result["report_path"] = report_path
        return result
    except RuntimeError as e:
        # e.g. missing GITHUB_TOKEN, MCP tool error
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.exception("review_pr failed")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/review/repository")
async def review_repository(req: ReviewRepoRequest):
    try:
        agent = get_agent()
        result = await agent.review_repository(repo=req.repo, ref=req.ref, max_files=req.max_files)
        markdown = render_repo_report_markdown(result)
        report_path = save_report(markdown, req.repo.replace("/", "-"), "repo-scan")
        result["report_path"] = report_path
        return result
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.exception("review_repository failed")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/reports/{filename}", response_class=PlainTextResponse)
def get_report(filename: str):
    import os
    path = os.path.join(settings.REPORTS_DIR, filename)
    if not os.path.isfile(path) or not filename.endswith(".md"):
        raise HTTPException(status_code=404, detail="Report not found")
    with open(path, encoding="utf-8") as f:
        return f.read()
