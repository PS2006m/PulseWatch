"""Assemble, verify and deploy one of the two Vercel projects.

    python scripts/deploy.py checker
    python scripts/deploy.py main --checker-url https://<checker-project>.vercel.app

Reads VERCEL_ORG_ID, MAIN_PROJECT_ID and CHECKER_PROJECT_ID from the environment or from .deploy.env (git-ignored);
authentication uses VERCEL_TOKEN (CI) or your local `vercel login`. The folder that is
uploaded was produced by assemble.py and contains no secrets; runtime secrets live in each project's settings.
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_config(root: Path, environ) -> dict[str, str]:
    """Deploy settings: the environment wins (CI), the git-ignored .deploy.env file fills in locally."""
    cfg: dict[str, str] = {}
    env_file = root / ".deploy.env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.startswith("#"):
                key, value = line.split("=", 1)
                cfg[key] = value.strip()
    for key in ("VERCEL_ORG_ID", "MAIN_PROJECT_ID", "CHECKER_PROJECT_ID"):
        if environ.get(key):
            cfg[key] = environ[key]
    return cfg


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("project", choices=["main", "checker"])
    ap.add_argument("--checker-url", default="")
    ap.add_argument("--preview", action="store_true", help="deploy a preview instead of production")
    a = ap.parse_args()
    cfg = load_config(ROOT, os.environ)
    project_id = cfg.get(f"{a.project.upper()}_PROJECT_ID", "")
    if not cfg.get("VERCEL_ORG_ID") or not project_id:
        raise SystemExit(f"set VERCEL_ORG_ID and {a.project.upper()}_PROJECT_ID (environment or .deploy.env)")
    assemble = [sys.executable, "scripts/assemble.py", a.project]
    if a.checker_url:
        assemble += ["--checker-url", a.checker_url]
    subprocess.run(assemble, check=True, cwd=ROOT)
    subprocess.run([sys.executable, "scripts/verify_assembled.py", a.project], check=True, cwd=ROOT)
    cmd = ["vercel", "deploy", "--yes"] + ([] if a.preview else ["--prod"])
    subprocess.run(
        cmd,
        check=True,
        cwd=ROOT / ".build" / a.project,
        shell=sys.platform == "win32",
        env=dict(os.environ, VERCEL_ORG_ID=cfg["VERCEL_ORG_ID"], VERCEL_PROJECT_ID=project_id),
    )


if __name__ == "__main__":
    main()
