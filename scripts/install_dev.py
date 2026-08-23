"""Register or remove this checkout's experimental Houdini development package."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Sequence


PACKAGE_FILENAME = "houdini_local_agent_dev.json"
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


def package_definition(repository_root: Path) -> dict[str, object]:
    """Return package data that exposes only this project's source and panel."""
    root = repository_root.resolve().as_posix()
    return {
        "load_package_once": True,
        "env": [
            {"HOUDINI_LOCAL_AGENT_ROOT": root},
            {
                "PYTHONPATH": {
                    "value": "$HOUDINI_LOCAL_AGENT_ROOT/src",
                    "method": "prepend",
                }
            },
        ],
        "hpath": "$HOUDINI_LOCAL_AGENT_ROOT/houdini",
    }


def package_path(preferences_directory: Path) -> Path:
    """Return this project's uniquely named package-file destination."""
    return preferences_directory.expanduser().resolve() / "packages" / PACKAGE_FILENAME


def install_development_package(
    preferences_directory: Path, repository_root: Path = REPOSITORY_ROOT
) -> Path:
    """Write the independent Local Agent package file and return its path."""
    destination = package_path(preferences_directory)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(package_definition(repository_root), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return destination


def uninstall_development_package(preferences_directory: Path) -> Path:
    """Remove only this project's package file; Classic Bridge files are untouched."""
    destination = package_path(preferences_directory)
    if destination.exists():
        destination.unlink()
    return destination


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--prefs-dir",
        type=Path,
        default=os.environ.get("HOUDINI_USER_PREF_DIR"),
        help="Houdini user preference directory (defaults to $HOUDINI_USER_PREF_DIR).",
    )
    parser.add_argument(
        "--uninstall",
        action="store_true",
        help="Remove only houdini_local_agent_dev.json from the selected preferences directory.",
    )
    arguments = parser.parse_args(argv)
    if arguments.prefs_dir is None:
        parser.error("--prefs-dir is required when HOUDINI_USER_PREF_DIR is not set.")

    if arguments.uninstall:
        package_file = uninstall_development_package(arguments.prefs_dir)
        print("Removed Houdini Local Agent development package: %s" % package_file)
    else:
        package_file = install_development_package(arguments.prefs_dir)
        print("Registered Houdini Local Agent development package: %s" % package_file)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
