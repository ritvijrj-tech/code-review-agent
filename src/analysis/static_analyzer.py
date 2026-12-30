"""
Deterministic static analysis — no ML involved here on purpose. This is the
part of the review that must be reliable and reproducible: the same file
always produces the same findings. The LLM layer (review_generator.py) is
used afterward to explain *why* these findings matter and suggest fixes in
natural language, not to decide whether they exist.

Covers two things:
1. Python-specific checks via the `ast` module (works on any valid Python
   file, no external linter dependency required).
2. Generic, language-agnostic checks via regex/line-scanning that apply to
   any text-based source file (long lines, TODO/FIXME markers, trailing
   whitespace, etc.)
"""
import ast
import re
from dataclasses import dataclass, asdict
from typing import List

from src.config import settings


@dataclass
class Finding:
    rule_id: str
    severity: str  # "critical" | "high" | "medium" | "low" | "info"
    line: int
    message: str
    recommendation: str

    def to_dict(self):
        return asdict(self)


def analyze_generic(content: str, filename: str = "") -> List[Finding]:
    """Language-agnostic checks that apply to any text source file."""
    findings: List[Finding] = []
    lines = content.splitlines()

    for i, line in enumerate(lines, start=1):
        stripped = line.strip()

        if len(line) > settings.LONG_LINE_CHAR_THRESHOLD:
            findings.append(Finding(
                rule_id="LONG_LINE",
                severity="low",
                line=i,
                message=f"Line exceeds {settings.LONG_LINE_CHAR_THRESHOLD} characters ({len(line)}).",
                recommendation="Break this line up for readability.",
            ))

        if re.search(r"\b(TODO|FIXME|HACK|XXX)\b", stripped, re.IGNORECASE):
            findings.append(Finding(
                rule_id="TODO_MARKER",
                severity="info",
                line=i,
                message=f"Found a TODO/FIXME marker: \"{stripped[:80]}\"",
                recommendation="Resolve or file a tracked issue before merging, if this blocks the PR's intent.",
            ))

        if line != line.rstrip():
            findings.append(Finding(
                rule_id="TRAILING_WHITESPACE",
                severity="info",
                line=i,
                message="Trailing whitespace.",
                recommendation="Strip trailing whitespace (most editors can do this automatically on save).",
            ))

    return findings


def analyze_python(content: str) -> List[Finding]:
    """Python-specific checks using the `ast` module. Falls back gracefully
    (returns a SYNTAX_ERROR finding) if the file doesn't parse — e.g. a
    partial diff hunk rather than a complete file."""
    findings: List[Finding] = []

    try:
        tree = ast.parse(content)
    except SyntaxError as e:
        return [Finding(
            rule_id="SYNTAX_ERROR",
            severity="high",
            line=e.lineno or 0,
            message=f"File does not parse as valid Python: {e.msg}",
            recommendation="Fix the syntax error before further review can run on this file.",
        )]

    for node in ast.walk(tree):
        # Bare except clauses swallow all errors, including KeyboardInterrupt/SystemExit
        if isinstance(node, ast.ExceptHandler) and node.type is None:
            findings.append(Finding(
                rule_id="BARE_EXCEPT",
                severity="medium",
                line=node.lineno,
                message="Bare `except:` clause catches all exceptions, including system-exiting ones.",
                recommendation="Catch a specific exception type, or at least `except Exception:`.",
            ))

        # Mutable default arguments are a classic Python footgun
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for default in node.args.defaults + node.args.kw_defaults:
                if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                    findings.append(Finding(
                        rule_id="MUTABLE_DEFAULT_ARG",
                        severity="medium",
                        line=node.lineno,
                        message=f"Function '{node.name}' uses a mutable default argument.",
                        recommendation="Use `None` as the default and initialize the mutable value inside the function body.",
                    ))

            # Long functions are harder to review and test
            if hasattr(node, "end_lineno") and node.end_lineno:
                length = node.end_lineno - node.lineno
                if length > settings.LONG_FUNCTION_LINE_THRESHOLD:
                    findings.append(Finding(
                        rule_id="LONG_FUNCTION",
                        severity="low",
                        line=node.lineno,
                        message=f"Function '{node.name}' is {length} lines long (threshold {settings.LONG_FUNCTION_LINE_THRESHOLD}).",
                        recommendation="Consider splitting into smaller, single-purpose functions.",
                    ))

            # Too many parameters often signals a function doing too much
            n_args = len(node.args.args) + len(node.args.kwonlyargs)
            if n_args > 6:
                findings.append(Finding(
                    rule_id="TOO_MANY_PARAMETERS",
                    severity="low",
                    line=node.lineno,
                    message=f"Function '{node.name}' has {n_args} parameters.",
                    recommendation="Consider grouping related parameters into a dataclass or config object.",
                ))

        # Wildcard imports hide where names come from
        if isinstance(node, ast.ImportFrom) and any(alias.name == "*" for alias in node.names):
            findings.append(Finding(
                rule_id="WILDCARD_IMPORT",
                severity="low",
                line=node.lineno,
                message=f"Wildcard import from '{node.module}'.",
                recommendation="Import specific names instead of using `from module import *`.",
            ))

    return findings


def analyze_file(content: str, filename: str) -> List[Finding]:
    """Dispatch to the right analyzer(s) based on file extension."""
    findings = analyze_generic(content, filename)
    if filename.endswith(".py"):
        findings.extend(analyze_python(content))
    return findings


def extract_python_functions(content: str, filename: str) -> dict:
    """Extract top-level and nested function bodies as {label: source}, used
    by the duplicate-code detector. Returns {} if the file doesn't parse."""
    try:
        tree = ast.parse(content)
    except SyntaxError:
        return {}

    lines = content.splitlines()
    functions = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and hasattr(node, "end_lineno"):
            # Skip trivial one-liner functions - not worth flagging as "duplicates"
            if node.end_lineno - node.lineno < 3:
                continue
            source = "\n".join(lines[node.lineno - 1: node.end_lineno])
            label = f"{filename}:{node.name}:L{node.lineno}"
            functions[label] = source
    return functions
