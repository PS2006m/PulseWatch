"""Assemble a self-contained deployable folder for one of the two Vercel projects.

    python scripts/assemble.py main      [--checker-url https://...]   ->  .build/main
    python scripts/assemble.py checker                                 ->  .build/checker

`main`    = the web app + identity, monitors and notifier as three isolated functions.
`checker` = the scheduler that fetches untrusted sites, alone, with its own secrets.

The result contains everything the functions import (no reaching outside the folder), so what is tested here is
exactly what Vercel runs. Nothing secret is ever copied.
"""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / ".build"
SERVICES = {"main": ["identity", "monitors", "notifier"], "checker": ["checker"]}
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "tests")


def build_web(dest: Path) -> None:
    web = ROOT / "apps" / "web"
    subprocess.run(["npm", "ci", "--no-audit", "--no-fund"], cwd=web, check=True, shell=sys.platform == "win32")
    subprocess.run(["npm", "run", "build"], cwd=web, check=True, shell=sys.platform == "win32")
    shutil.copytree(web / "dist", dest / "public")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("project", choices=SERVICES)
    ap.add_argument("--checker-url", default="")
    ap.add_argument("--skip-web", action="store_true", help="reuse apps/web/dist instead of rebuilding")
    args = ap.parse_args()

    out = BUILD / args.project
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(ROOT / "deploy" / args.project, out, ignore=IGNORE)
    shutil.copytree(ROOT / "libs" / "pulsewatch_common" / "src" / "pulsewatch_common", out / "pulsewatch_common", ignore=IGNORE)
    for svc in SERVICES[args.project]:
        shutil.copytree(ROOT / "services" / svc / "src" / f"{svc}_service", out / f"{svc}_service", ignore=IGNORE)

    if args.project == "main":
        if args.skip_web and (ROOT / "apps" / "web" / "dist").exists():
            shutil.copytree(ROOT / "apps" / "web" / "dist", out / "public")
        else:
            build_web(out)
        cfg = out / "vercel.json"
        text = cfg.read_text(encoding="utf-8")
        if args.checker_url:
            text = text.replace("__CHECKER_URL__", args.checker_url.rstrip("/"))
        elif "__CHECKER_URL__" in text:  # no checker address yet: drop the cron route instead of shipping a placeholder
            import json

            data = json.loads(text)
            data["rewrites"] = [r for r in data["rewrites"] if "__CHECKER_URL__" not in r["destination"]]
            text = json.dumps(data, indent=2) + "\n"
        cfg.write_text(text, encoding="utf-8")
    print(f"assembled {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
