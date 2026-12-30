"""
These tests download real Hugging Face model weights on first run, so the
first invocation will be slow and needs internet access.
"""
import pytest
from src.models.review_generator import get_review_generator


@pytest.fixture(scope="module")
def generator():
    return get_review_generator()


def test_summarize_diff(generator):
    patch = "+def add(a, b):\n+    return a + b\n"
    summary = generator.summarize_diff("math_utils.py", patch)
    assert isinstance(summary, str)
    assert len(summary) > 0


def test_generate_review_comment_with_findings(generator):
    static_findings = [{"rule_id": "BARE_EXCEPT", "severity": "medium", "line": 4, "message": "Bare except clause."}]
    security_findings = [{"rule_id": "DANGEROUS_EVAL", "severity": "critical", "line": 2, "message": "eval() used on input."}]
    comment = generator.generate_review_comment("app.py", "+eval(x)\n", static_findings, security_findings)
    assert isinstance(comment, str)
    assert len(comment) > 0


def test_generate_review_comment_no_findings(generator):
    comment = generator.generate_review_comment("clean.py", "+x = 1\n", [], [])
    assert "No automated issues" in comment


def test_generate_pr_summary(generator):
    summary = generator.generate_pr_summary(["Adds a utility function."], total_critical=1, total_high=0, total_other=2)
    assert isinstance(summary, str)
    assert len(summary) > 0
