from typing import Optional
from pydantic import BaseModel, Field


class ReviewPRRequest(BaseModel):
    repo: str = Field(..., description="Full repo name, e.g. 'owner/repo-name'")
    pr_number: int
    include_duplicate_detection: bool = True
    post_comment: bool = Field(
        default=False,
        description="If true AND ALLOW_WRITE_OPERATIONS=true on the server, posts the summary to the PR.",
    )


class ReviewRepoRequest(BaseModel):
    repo: str = Field(..., description="Full repo name, e.g. 'owner/repo-name'")
    ref: Optional[str] = Field(default=None, description="Branch/tag/SHA; defaults to default branch")
    max_files: Optional[int] = Field(default=None, description="Override MAX_FILES_PER_REVIEW for this call")


class HealthResponse(BaseModel):
    status: str
    github_configured: bool
    allow_write_operations: bool
    review_model: str
