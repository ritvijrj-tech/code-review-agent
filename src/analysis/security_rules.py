"""
Pattern-based security checks.

Rather than relying on a fine-tuned "vulnerability detector" neural network
(these exist on the Hub, but are mostly narrow — trained on one language/CWE
category, and some require custom tokenizers or unverified checkpoints),
this uses the same approach real-world SAST tools like Bandit and Semgrep
start from: a curated, auditable set of regex patterns for well-known
insecure constructs. It's deterministic, fast, has no model-download cost,
and every finding can be traced to an exact rule you can read and tune.

The Hugging Face model layer (review_generator.py) is used afterward to
explain *why* a flagged pattern is dangerous and suggest a concrete fix in
natural language — combining a trustworthy detector with a fluent explainer,
rather than asking one black-box model to do both.
"""
import re
from dataclasses import dataclass, asdict
from typing import List


@dataclass
class SecurityFinding:
    rule_id: str
    severity: str  # "critical" | "high" | "medium"
    line: int
    message: str
    recommendation: str
    cwe: str = ""

    def to_dict(self):
        return asdict(self)


# (rule_id, pattern, severity, message, recommendation, cwe)
_RULES = [
    (
        "DANGEROUS_EVAL",
        re.compile(r"\beval\s*\("),
        "critical",
        "Use of eval() on potentially untrusted input can lead to arbitrary code execution.",
        "Avoid eval(); use ast.literal_eval() for data, or a proper parser for the task.",
        "CWE-95",
    ),
    (
        "DANGEROUS_EXEC",
        re.compile(r"\bexec\s*\("),
        "critical",
        "Use of exec() can lead to arbitrary code execution if input is not fully trusted.",
        "Avoid exec(); redesign to not require dynamic code execution.",
        "CWE-95",
    ),
    (
        "OS_SYSTEM_CALL",
        re.compile(r"\bos\.system\s*\("),
        "high",
        "os.system() runs a shell command; unsanitized input enables shell injection.",
        "Use subprocess.run([...], shell=False) with a list of arguments instead.",
        "CWE-78",
    ),
    (
        "SUBPROCESS_SHELL_TRUE",
        re.compile(r"subprocess\.(run|call|Popen|check_call|check_output)\([^)]*shell\s*=\s*True"),
        "high",
        "subprocess call with shell=True enables shell injection if any argument is attacker-influenced.",
        "Pass command and arguments as a list and use shell=False (the default).",
        "CWE-78",
    ),
    (
        "PICKLE_LOAD",
        re.compile(r"\bpickle\.(load|loads)\s*\("),
        "high",
        "Unpickling data from an untrusted source can execute arbitrary code.",
        "Avoid pickle for untrusted data; use JSON or another safe serialization format.",
        "CWE-502",
    ),
    (
        "YAML_UNSAFE_LOAD",
        re.compile(r"yaml\.load\s*\((?!.*Loader\s*=\s*yaml\.SafeLoader)"),
        "high",
        "yaml.load() without SafeLoader can instantiate arbitrary Python objects from the input.",
        "Use yaml.safe_load() or yaml.load(data, Loader=yaml.SafeLoader).",
        "CWE-502",
    ),
    (
        "HARDCODED_SECRET",
        re.compile(
            r"(?i)\b(password|passwd|api[_-]?key|secret|token)\s*=\s*['\"][^'\"]{4,}['\"]"
        ),
        "critical",
        "Possible hardcoded credential or secret in source code.",
        "Move secrets to environment variables or a secrets manager; rotate this credential if it was real.",
        "CWE-798",
    ),
    (
        "SQL_STRING_FORMAT",
        re.compile(
            r"""(execute|executemany)\s*\(\s*(f['"]|['"].*%s.*['"]\s*%|['"].*\+)"""
        ),
        "high",
        "SQL query built via string formatting/concatenation is vulnerable to SQL injection.",
        "Use parameterized queries, e.g. cursor.execute(\"...WHERE id = %s\", (value,)).",
        "CWE-89",
    ),
    (
        "REQUESTS_VERIFY_FALSE",
        re.compile(r"requests\.(get|post|put|delete|patch)\([^)]*verify\s*=\s*False"),
        "medium",
        "TLS certificate verification is disabled, enabling man-in-the-middle attacks.",
        "Remove verify=False; fix the underlying certificate issue instead.",
        "CWE-295",
    ),
    (
        "WEAK_HASH",
        re.compile(r"\bhashlib\.(md5|sha1)\s*\("),
        "medium",
        "MD5/SHA1 are cryptographically broken for security-sensitive use (e.g. password hashing).",
        "Use hashlib with SHA-256+ for integrity checks, or a password-hashing KDF (bcrypt/argon2/scrypt) for credentials.",
        "CWE-327",
    ),
    (
        "FLASK_DEBUG_TRUE",
        re.compile(r"app\.run\([^)]*debug\s*=\s*True"),
        "medium",
        "Running Flask with debug=True in production exposes the interactive debugger (remote code execution risk).",
        "Disable debug mode in production; use an env-based flag.",
        "CWE-215",
    ),
    (
        "INSECURE_RANDOM_FOR_SECURITY",
        re.compile(r"\brandom\.(random|randint|choice)\s*\(.*(?:token|secret|password|key)", re.IGNORECASE),
        "medium",
        "The `random` module is not cryptographically secure.",
        "Use the `secrets` module (e.g. secrets.token_urlsafe()) for tokens, keys, or password generation.",
        "CWE-330",
    ),
]


def scan(content: str) -> List[SecurityFinding]:
    """Run all security rules against a file's content, line by line."""
    findings: List[SecurityFinding] = []
    lines = content.splitlines()
    for i, line in enumerate(lines, start=1):
        for rule_id, pattern, severity, message, recommendation, cwe in _RULES:
            if pattern.search(line):
                findings.append(SecurityFinding(
                    rule_id=rule_id,
                    severity=severity,
                    line=i,
                    message=message,
                    recommendation=recommendation,
                    cwe=cwe,
                ))
    return findings
