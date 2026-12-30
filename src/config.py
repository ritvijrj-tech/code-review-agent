"""
Central configuration for the MCP-Based Intelligent Code Analysis & Review Agent.

All ML models are open-source, pulled from the Hugging Face Hub — no paid API
key needed for the analysis itself. A GitHub token IS required (classic PAT or
fine-grained token) since the agent reads real repository/PR data via the
GitHub API, wrapped behind an MCP server.
"""
import os
from dotenv import load_dotenv
from dataclasses import dataclass, field
from typing import List
load_dotenv()


@dataclass(frozen=True)
class Settings:
    # --- GitHub access (required) ---
    GITHUB_TOKEN: str = os.getenv("GITHUB_TOKEN", "")

    # Set to "true" to allow the agent to actually post comments back to
    # GitHub. Defaults to false so the agent is read-only / side-effect-free
    # until you deliberately opt in.
    ALLOW_WRITE_OPERATIONS: bool = os.getenv("ALLOW_WRITE_OPERATIONS", "false").lower() == "true"

    # --- Open-source HF models ---
    # Instruction-tuned seq2seq model used to turn static-analysis findings
    # and raw diffs into natural-language review comments / summaries.
    REVIEW_LLM_MODEL: str = os.getenv("REVIEW_LLM_MODEL", "google/flan-t5-base")

    # Pretrained code encoder, used ONLY for embeddings (mean-pooled hidden
    # states) to flag likely-duplicated code blocks across a PR's changed
    # files. No classification head is used, so no fine-tuning is required
    # for this to produce meaningful signal.
    CODE_EMBEDDING_MODEL: str = os.getenv("CODE_EMBEDDING_MODEL", "microsoft/codebert-base")

    DEVICE: int = int(os.getenv("DEVICE", "-1"))  # -1 = CPU, 0 = first GPU

    # --- Review scope / limits ---
    SUPPORTED_EXTENSIONS: List[str] = field(default_factory=lambda: [
        ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".go", ".rb", ".php", ".c", ".cpp", ".cs",
    ])
    MAX_FILES_PER_REVIEW: int = int(os.getenv("MAX_FILES_PER_REVIEW", "25"))
    MAX_DIFF_CHARS_FOR_LLM: int = int(os.getenv("MAX_DIFF_CHARS_FOR_LLM", "2500"))
    MAX_FILE_CHARS_FOR_STATIC_ANALYSIS: int = int(os.getenv("MAX_FILE_CHARS_FOR_STATIC_ANALYSIS", "100_000"))
    DUPLICATE_CODE_SIMILARITY_THRESHOLD: float = float(os.getenv("DUPLICATE_CODE_SIMILARITY_THRESHOLD", "0.92"))

    LONG_FUNCTION_LINE_THRESHOLD: int = int(os.getenv("LONG_FUNCTION_LINE_THRESHOLD", "60"))
    LONG_LINE_CHAR_THRESHOLD: int = int(os.getenv("LONG_LINE_CHAR_THRESHOLD", "120"))

    REPORTS_DIR: str = os.getenv("REPORTS_DIR", "reports")


settings = Settings()
