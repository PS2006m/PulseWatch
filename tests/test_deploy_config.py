"""The deploy script must work in CI, where there is no .deploy.env file and settings come from the environment."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_module():
    spec = importlib.util.spec_from_file_location("deploy_script", ROOT / "scripts" / "deploy.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_environment_only_no_file(tmp_path):
    cfg = load_module().load_config(tmp_path, {"VERCEL_ORG_ID": "org", "MAIN_PROJECT_ID": "m", "CHECKER_PROJECT_ID": "c"})
    assert cfg == {"VERCEL_ORG_ID": "org", "MAIN_PROJECT_ID": "m", "CHECKER_PROJECT_ID": "c"}


def test_file_only_for_local_use(tmp_path):
    (tmp_path / ".deploy.env").write_text(
        "# comment\nVERCEL_ORG_ID=o\nMAIN_PROJECT_ID=m\nCHECKER_PROJECT_ID=\n", encoding="utf-8"
    )
    cfg = load_module().load_config(tmp_path, {})
    assert cfg["VERCEL_ORG_ID"] == "o" and cfg["MAIN_PROJECT_ID"] == "m" and cfg["CHECKER_PROJECT_ID"] == ""


def test_environment_overrides_the_file(tmp_path):
    (tmp_path / ".deploy.env").write_text("MAIN_PROJECT_ID=from-file\nCHECKER_PROJECT_ID=\n", encoding="utf-8")
    cfg = load_module().load_config(tmp_path, {"MAIN_PROJECT_ID": "from-env", "CHECKER_PROJECT_ID": "c"})
    assert cfg["MAIN_PROJECT_ID"] == "from-env" and cfg["CHECKER_PROJECT_ID"] == "c"
