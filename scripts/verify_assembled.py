"""Prove an assembled deploy folder is self-contained: load every entry point with the repository (and any
editable install of it) hidden, and confirm all the code comes from the folder itself.

    python scripts/assemble.py main && python scripts/verify_assembled.py main
"""

import importlib.util
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENTRIES = {"main": ["identity", "monitors", "notifier"], "checker": ["index"]}
DUMMY_ENV = {
    "IDENTITY_DATABASE_URL": "postgresql://u:p@localhost/db",
    "MONITORS_DATABASE_URL": "postgresql://u:p@localhost/db",
    "NOTIFIER_DATABASE_URL": "postgresql://u:p@localhost/db",
    "CHECKER_DATABASE_URL": "postgresql://u:p@localhost/db",
    "SITE_URL": "https://pulsewatch.example",
    "INTERNAL_BASE_URL": "https://pulsewatch.example",
    "EDGE_KEY_IDENTITY_NOTIFIER": "a",
    "EDGE_KEY_IDENTITY_MONITORS": "b",
    "EDGE_KEY_CHECKER_NOTIFIER": "c",
    "CRON_SECRET": "s",
}


def main(project: str) -> int:
    folder = ROOT / ".build" / project
    if not folder.exists():
        raise SystemExit(f"run scripts/assemble.py {project} first")
    # hide the repository: path entries and editable-install import hooks
    sys.path[:] = [p for p in sys.path if str(ROOT / "libs") not in p and str(ROOT / "services") not in p]
    sys.meta_path[:] = [
        f for f in sys.meta_path if "editable" not in type(f).__module__.lower() and "editable" not in repr(f).lower()
    ]
    os.environ.update(DUMMY_ENV)
    sys.path.insert(0, str(folder))
    bad = []
    for entry in ENTRIES[project]:
        spec = importlib.util.spec_from_file_location(f"entry_{entry}", folder / "api" / f"{entry}.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        assert type(module.app).__name__ == "FastAPI"
    for name, mod in list(sys.modules.items()):
        f = getattr(mod, "__file__", None)
        if f and name.split(".")[0] in {
            "pulsewatch_common",
            "identity_service",
            "monitors_service",
            "notifier_service",
            "checker_service",
        }:
            if not Path(f).resolve().is_relative_to(folder.resolve()):
                bad.append(f"{name} -> {f}")
    print(
        f"{project}: {len(ENTRIES[project])} entry point(s) load; all PulseWatch code comes from {folder.relative_to(ROOT)}"
        if not bad
        else f"{project}: code loaded from OUTSIDE the folder: {bad[:3]}"
    )
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
