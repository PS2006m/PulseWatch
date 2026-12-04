"""Static guarantees about the code itself: no way to run commands, no leaked secrets, secrets kept apart."""

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SOURCES = [
    p
    for base in ("libs", "services")
    for p in (ROOT / base).rglob("*.py")
    if "/tests/" not in p.as_posix() and "site-packages" not in p.as_posix() and not p.as_posix().endswith("conftest.py")
]
FORBIDDEN_CALLS = {
    "eval",
    "exec",
    "compile",
    "__import__",
    "os.system",
    "os.popen",
    "os.execv",
    "os.execl",
    "os.spawnl",
    "subprocess.run",
    "subprocess.Popen",
    "subprocess.call",
    "subprocess.check_output",
    "pickle.loads",
    "pickle.load",
    "marshal.loads",
    "yaml.load",
    "shelve.open",
}
FORBIDDEN_IMPORTS = {"subprocess", "pickle", "marshal", "shelve", "ctypes", "pty"}


def _dotted(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    return ""


def test_sources_were_found():
    assert len(SOURCES) > 25


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: p.relative_to(ROOT).as_posix())
def test_no_command_execution_or_unsafe_deserialisation(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _dotted(node.func) in FORBIDDEN_CALLS:
            pytest.fail(f"{path.name}:{node.lineno} calls {_dotted(node.func)}")
        if isinstance(node, ast.Import):
            for a in node.names:
                assert a.name.split(".")[0] not in FORBIDDEN_IMPORTS, f"{path.name}:{node.lineno} imports {a.name}"
        if isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in FORBIDDEN_IMPORTS, f"{path.name}:{node.lineno} imports {node.module}"


SECRET_PATTERNS = [
    r"re_[A-Za-z0-9]{20,}",
    r"AIza[0-9A-Za-z_\-]{30,}",
    r"postgres(?:ql)?://[^\s'\"@]+:[^\s'\"@]{6,}@[a-z0-9.\-]+\.(?:neon\.tech|supabase\.co|amazonaws\.com)",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
]


def _tracked_text_files():
    skip = {".venv", "node_modules", "dist", ".git", ".build", "__pycache__", ".vercel"}
    for p in ROOT.rglob("*"):
        if (
            p.is_file()
            and not (skip & set(p.relative_to(ROOT).parts))
            and p.suffix
            in {
                ".py",
                ".ts",
                ".tsx",
                ".json",
                ".sql",
                ".yml",
                ".yaml",
                ".toml",
                ".ini",
                ".sh",
                ".ps1",
                ".html",
                ".css",
                ".txt",
                ".mako",
            }
        ):
            yield p


def test_no_credentials_in_source_files():
    for p in _tracked_text_files():
        text = p.read_text(encoding="utf-8", errors="ignore")
        for pattern in SECRET_PATTERNS:
            assert not re.search(pattern, text), f"possible secret in {p.relative_to(ROOT)}"


def _fields(module_path, cls):
    from importlib import import_module

    return set(getattr(import_module(module_path), cls).model_fields)


def test_each_service_only_knows_its_own_secrets():
    checker = _fields("checker_service.config", "CheckerSettings")
    notifier = _fields("notifier_service.config", "NotifierSettings")
    identity = _fields("identity_service.config", "IdentitySettings")
    monitors = _fields("monitors_service.config", "MonitorsSettings")
    # the service that fetches untrusted sites holds no mail key and knows no identity or monitors edge key
    assert not {"RESEND_API_KEY", "EDGE_KEY_IDENTITY_NOTIFIER", "EDGE_KEY_IDENTITY_MONITORS"} & checker
    # only the notifier can send mail; only the checker has reputation keys
    assert "RESEND_API_KEY" in notifier
    for other in (identity, monitors, checker):
        assert "RESEND_API_KEY" not in other
    for other in (identity, monitors, notifier):
        assert not {"SAFE_BROWSING_API_KEY", "VIRUSTOTAL_API_KEY", "URLHAUS_AUTH_KEY", "CRON_SECRET"} & other
    # the monitors service never gets the checker-notifier key
    assert "EDGE_KEY_CHECKER_NOTIFIER" not in monitors | identity


def test_checker_code_never_references_identity_data():
    for p in (ROOT / "services/checker/src").rglob("*.py"):
        text = p.read_text(encoding="utf-8")
        assert "identity_service" not in text and "email_norm" not in text and "RESEND" not in text, p.name
