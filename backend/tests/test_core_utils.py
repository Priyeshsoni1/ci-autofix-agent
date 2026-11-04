import hashlib
import hmac

from app.log_parser import parse_log
from app.patching import apply_edits, render_patch, validate_path
from app.security import redact_secrets, verify_github_signature


def test_parse_pytest_log(calc_log):
    parsed = parse_log(calc_log)
    assert parsed["category"] == "test_failure"
    assert parsed["failing_tests"][0]["test"] == "tests/test_stats.py::test_mean"
    assert "tests/test_stats.py" in parsed["referenced_files"]


def test_parse_python_traceback_and_runner_paths():
    log = """2024-05-01T10:00:00.1234567Z Traceback (most recent call last):
  File "/home/runner/work/shop/shop/app/billing.py", line 42, in total
    return price * qty
TypeError: unsupported operand type(s) for *: 'NoneType' and 'int'
  File "/usr/local/lib/python3.12/site-packages/x.py", line 1, in y
"""
    parsed = parse_log(log)
    assert parsed["frames"][0]["path"] == "app/billing.py"
    assert parsed["exceptions"][0]["type"] == "TypeError"
    assert parsed["category"] == "runtime_error"
    assert all("site-packages" not in f["path"] for f in parsed["frames"])


def test_redaction():
    text = "token=ghp_abcdefghijklmnopqrstuvwxyz0123 key AIzaSyA1234567890abcdefghijklmnopqrstu"
    out = redact_secrets(text)
    assert "ghp_" not in out and "AIza" not in out


def test_webhook_signature():
    body = b'{"a":1}'
    sig = "sha256=" + hmac.new(b"s", body, hashlib.sha256).hexdigest()
    assert verify_github_signature("s", body, sig)
    assert not verify_github_signature("s", body, "sha256=bad")
    assert not verify_github_signature("", body, sig)


def test_apply_edits_exact_and_fuzzy():
    files = {"a.py": "def f():\n    return 1\n\n\ndef g():\n    return 2   \n"}
    res = apply_edits(files.get, [
        {"path": "a.py", "search": "    return 1\n", "replace": "    return 10\n"},
        {"path": "a.py", "search": "def g():\n  return 2", "replace": "def g():\n  return 20"},  # indentation drift
    ])
    assert res.ok, res.errors
    assert "return 10" in res.files["a.py"] and "    return 20" in res.files["a.py"]
    rendered = render_patch(res)
    assert rendered["additions"] == 2 and rendered["deletions"] == 2
    assert rendered["diff"].startswith("--- a/a.py")


def test_apply_edits_rejects_unsafe_and_ambiguous():
    files = {"a.py": "x = 1\nx = 1\n"}
    res = apply_edits(files.get, [{"path": "a.py", "search": "x = 1", "replace": "x = 2"}])
    assert not res.ok and "matches 2 places" in res.errors[0]
    assert validate_path("../etc/passwd")
    assert validate_path(".github/workflows/ci.yml")
    assert validate_path(".env")
    assert validate_path("src/app.py") is None


def test_new_file_creation():
    res = apply_edits(lambda p: None, [{"path": "pkg/new.py", "search": "", "replace": "X = 1\n"}])
    assert res.ok and render_patch(res)["files"][0]["new_file"]
