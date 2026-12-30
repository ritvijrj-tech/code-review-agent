from src.analysis import static_analyzer, security_rules


def test_bare_except_detected():
    code = "try:\n    pass\nexcept:\n    pass\n"
    findings = static_analyzer.analyze_python(code)
    assert any(f.rule_id == "BARE_EXCEPT" for f in findings)


def test_mutable_default_arg_detected():
    code = "def f(x, items=[]):\n    return items\n"
    findings = static_analyzer.analyze_python(code)
    assert any(f.rule_id == "MUTABLE_DEFAULT_ARG" for f in findings)


def test_wildcard_import_detected():
    code = "from os import *\n"
    findings = static_analyzer.analyze_python(code)
    assert any(f.rule_id == "WILDCARD_IMPORT" for f in findings)


def test_syntax_error_handled_gracefully():
    code = "def f(:\n"
    findings = static_analyzer.analyze_python(code)
    assert len(findings) == 1
    assert findings[0].rule_id == "SYNTAX_ERROR"


def test_long_line_detected():
    code = "x = 1  # " + "a" * 150
    findings = static_analyzer.analyze_generic(code)
    assert any(f.rule_id == "LONG_LINE" for f in findings)


def test_todo_marker_detected():
    code = "# TODO: fix this later\nx = 1\n"
    findings = static_analyzer.analyze_generic(code)
    assert any(f.rule_id == "TODO_MARKER" for f in findings)


def test_extract_python_functions():
    code = (
        "def short():\n    return 1\n\n"
        "def longer_function():\n    a = 1\n    b = 2\n    c = 3\n    return a + b + c\n"
    )
    functions = static_analyzer.extract_python_functions(code, "test.py")
    assert any("longer_function" in label for label in functions)


# --- Security rules ---

def test_eval_flagged_critical():
    code = "result = eval(user_input)\n"
    findings = security_rules.scan(code)
    assert any(f.rule_id == "DANGEROUS_EVAL" and f.severity == "critical" for f in findings)


def test_shell_true_flagged():
    code = 'subprocess.run(cmd, shell=True)\n'
    findings = security_rules.scan(code)
    assert any(f.rule_id == "SUBPROCESS_SHELL_TRUE" for f in findings)


def test_hardcoded_secret_flagged():
    code = 'api_key = "sk-abcdef1234567890"\n'
    findings = security_rules.scan(code)
    assert any(f.rule_id == "HARDCODED_SECRET" for f in findings)


def test_weak_hash_flagged():
    code = "h = hashlib.md5(data).hexdigest()\n"
    findings = security_rules.scan(code)
    assert any(f.rule_id == "WEAK_HASH" for f in findings)


def test_clean_code_has_no_security_findings():
    code = (
        "import secrets\n"
        "token = secrets.token_urlsafe(32)\n"
        "cursor.execute('SELECT * FROM users WHERE id = %s', (user_id,))\n"
    )
    findings = security_rules.scan(code)
    assert findings == []
