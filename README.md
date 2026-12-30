# MCP-Based Intelligent Code Analysis & Review Agent

An end-to-end agent that connects to GitHub repositories **through the Model
Context Protocol (MCP)** to analyze source code, flag likely vulnerabilities,
detect code-quality issues, and generate natural-language pull request
review reports — using open-source Hugging Face models, not a paid API.

## What it does

1. **Connects to GitHub via MCP.** A dedicated MCP server
   (`src/mcp_server/github_server.py`) wraps the GitHub API as a set of
   tools (list PRs, get PR files/diffs, read repo files, list commits, post
   a review comment). The agent is an MCP *client* that talks to this server
   over stdio — the same pattern used by Claude Desktop or any other
   MCP-aware application — rather than embedding a GitHub client directly in
   the agent's business logic.
2. **Runs deterministic static analysis** on every changed/scanned file:
   Python AST-based checks (bare `except`, mutable default args, long
   functions, wildcard imports, etc.) plus language-agnostic checks (long
   lines, TODO markers, trailing whitespace).
3. **Scans for known-insecure patterns** (`eval`/`exec`, shell injection via
   `subprocess(shell=True)`/`os.system`, unsafe `pickle`/`yaml.load`,
   hardcoded secrets, SQL built by string concatenation, disabled TLS
   verification, weak hashing, debug mode left on, insecure randomness) —
   each mapped to a CWE ID.
4. **Flags likely duplicate code** across a PR's changed Python functions
   using CodeBERT embeddings (cosine similarity on mean-pooled hidden
   states — no fine-tuned classifier required).
5. **Generates natural-language review comments and a PR summary** with an
   open-source instruction-tuned LLM (`google/flan-t5-base`), grounded in
   the deterministic findings above — the model explains and prioritizes,
   it doesn't invent new issues from scratch.
6. **Produces a Markdown report** per review, saved under `reports/`, and
   can optionally post a summary comment back to the PR (off by default).

### Why static analysis + an LLM, not a single "vulnerability detection" model?

Most fine-tuned vulnerability-classifier checkpoints on the Hub are narrow
(trained on one language, one CWE category, sometimes requiring custom
tokenizers) and can silently produce low-confidence or misleading results
outside their training distribution. This project instead uses the same
foundation real SAST tools (Bandit, Semgrep) use — an auditable, versioned
rule set — for the actual detection, and uses the open-source LLM purely to
explain and prioritize those findings in plain language. That's a more
honest and more reliable division of labor for a senior-engineer-grade tool.

## Architecture

```mermaid
flowchart LR
    subgraph Client
        CLI[CLI]
        API_CLIENT[API Client]
    end

    CLI --> AGENT
    API_CLIENT --> FASTAPI[FastAPI Service]
    FASTAPI --> AGENT[CodeReviewAgent]

    AGENT -- MCP over stdio --> MCPSERVER[GitHub MCP Server]
    MCPSERVER -- GitHub API --> GH[(GitHub)]

    AGENT --> STATIC[Static Analyzer<br/>Python AST + generic rules]
    AGENT --> SEC[Security Rules<br/>regex / CWE-mapped]
    AGENT --> EMBED[CodeBERT Embeddings<br/>duplicate detection]
    AGENT --> LLM[Flan-T5<br/>review comments + summary]
    AGENT --> REPORT[Markdown Report]

    EMBED -.->|HF Hub| HF[(Hugging Face<br/>Model Hub)]
    LLM -.->|HF Hub| HF
```

## Project layout

```
code_review_agent/
├── src/
│   ├── config.py                     # models, limits, env overrides
│   ├── mcp_server/
│   │   └── github_server.py          # MCP server: GitHub tools (read + gated write)
│   ├── mcp_client/
│   │   └── client.py                 # MCP client wrapper (stdio session, call() helper)
│   ├── analysis/
│   │   ├── static_analyzer.py        # AST-based + generic static checks
│   │   └── security_rules.py         # CWE-mapped insecure-pattern rules
│   ├── models/
│   │   ├── review_generator.py       # Flan-T5: review comments + summaries
│   │   └── code_embedder.py          # CodeBERT: duplicate-code detection
│   ├── agent/
│   │   └── code_review_agent.py      # orchestrator
│   ├── reporting/
│   │   └── report_generator.py       # Markdown report rendering
│   ├── api/
│   │   ├── main.py                   # FastAPI endpoints
│   │   └── schemas.py
│   └── cli.py                        # command-line interface
├── tests/
├── reports/                          # generated reports land here
├── requirements.txt
├── pytest.ini
├── Dockerfile
├── docker-compose.yml
├── .env.example
└── README.md
```

## Setup

```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

Edit `.env` and set `GITHUB_TOKEN` to a GitHub personal access token:
- Classic token: `repo` scope for private repos, `public_repo` is enough for public ones.
- Fine-grained token: `Contents` (read) and `Pull requests` (read; also write if you want `post_comment` to work).

First run downloads the HF model weights (~1GB total for Flan-T5-base +
CodeBERT-base) and caches them under `~/.cache/huggingface`.

## Usage

### CLI
```bash
# Review a specific pull request
python -m src.cli pr --repo octocat/Hello-World --pr 1

# Also post the summary back to GitHub (requires ALLOW_WRITE_OPERATIONS=true in .env)
python -m src.cli pr --repo octocat/Hello-World --pr 1 --post-comment

# Scan files across a repository (not tied to a specific PR)
python -m src.cli repo --repo octocat/Hello-World --ref main --max-files 30
```
Each run prints a JSON summary to stdout and writes a full Markdown report
to `reports/`.

### API
```bash
uvicorn src.api.main:app --reload --port 8010
# Interactive docs: http://localhost:8010/docs
```
```bash
curl -X POST http://localhost:8010/review/pr \
  -H "Content-Type: application/json" \
  -d '{"repo": "octocat/Hello-World", "pr_number": 1}'
```
```bash
curl -X POST http://localhost:8010/review/repository \
  -H "Content-Type: application/json" \
  -d '{"repo": "octocat/Hello-World", "max_files": 20}'
```

### Inspecting the MCP server directly (optional)
The GitHub MCP server can be run and inspected on its own, independent of
this agent — useful for debugging or wiring it up to Claude Desktop/another
MCP client:
```bash
mcp dev src/mcp_server/github_server.py
```

### Docker
```bash
docker compose up --build
# API: http://localhost:8010/docs
```

### Tests
```bash
pytest tests/ -v
```
`test_static_analyzer.py` and `test_agent.py` run fully offline (the agent
tests mock the MCP session and the HF models). `test_review_generator.py`
downloads and runs the real Flan-T5 model, so it needs internet access on
first run.

## Sample report excerpt

```markdown
# Code Review Report — octocat/example PR #42

**Title:** Add config loader
**Author:** octocat

## Summary
This PR adds a configuration loader. One critical security issue was found
(use of eval() on externally-provided input) that should be fixed before
merging; the rest are minor style suggestions.

## Findings overview
- Files changed: 3 (reviewed 3, skipped 0)
- 🔴 Critical: 1  |  🟠 High: 0  |  🟡 Medium: 2  |  🔵 Low: 3  |  ⚪ Info: 1

## Per-file review

### `config.py`
_Adds a function that loads configuration values from a string._

**Review comment:** The use of eval() on the raw config string is a critical
security risk — any untrusted input could execute arbitrary code. Replace it
with json.loads() or ast.literal_eval() depending on the expected format.

**Security findings:**
| Severity | Line | Rule | Message |
|---|---|---|---|
| 🔴 critical | 12 | `DANGEROUS_EVAL` | Use of eval() on potentially untrusted input... |
```

## Design notes / extension points

- **Swap the review LLM** via `.env` (`REVIEW_LLM_MODEL`) — e.g. a
  code-specialized model if you want more code-aware phrasing, as long as
  it's loadable via `AutoModelForSeq2SeqLM`.
- **Add more security rules** in `src/analysis/security_rules.py` — each
  rule is a plain regex + metadata tuple, easy to extend or tune per
  language/framework.
- **Multi-language support**: static analysis is currently Python-AST-aware
  plus generic text checks for other supported extensions; add a
  language-specific analyzer (e.g. via `tree-sitter`) for deeper JS/Go/Java
  checks.
- **CI integration**: call `POST /review/pr` from a GitHub Actions workflow
  on `pull_request` events to get an automated comment on every PR.
- **Posting comments is opt-in** (`ALLOW_WRITE_OPERATIONS=false` by default)
  so you can safely test against real repositories before enabling writes.
- **MCP reusability**: because GitHub access is exposed as an MCP server,
  you can point other MCP clients (Claude Desktop, another agent) at the
  same `github_server.py` without duplicating any GitHub API code.
