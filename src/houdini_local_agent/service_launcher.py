"""Fixed development launch details for the Local Agent Uvicorn service."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from collections.abc import Mapping


LOCAL_AGENT_HOST = "127.0.0.1"
LOCAL_AGENT_PORT = 8765
PORT_CONFLICT_MESSAGE = "Port 8765 is already in use, but Local Agent is not responding."


class LaunchConfigurationError(RuntimeError):
    """The installed development checkout cannot safely launch its service."""


@dataclass(frozen=True)
class LocalAgentLaunchSpec:
    """The one supported development-service process invocation."""

    executable: Path
    working_directory: Path
    source_root: Path
    arguments: tuple[str, ...]


def build_local_agent_launch_spec(module_file: str | Path = __file__) -> LocalAgentLaunchSpec:
    """Resolve and validate the checkout that owns the installed panel module.

    This deliberately supports the development layout only. Refusing an unknown
    install location is safer than guessing an interpreter or executing a command
    outside the Local Agent checkout.
    """
    module_path = Path(module_file).resolve()
    try:
        repository_root = module_path.parents[2]
    except IndexError as error:
        raise LaunchConfigurationError(
            "Could not determine the Local Agent development repository root."
        ) from error

    source_root = repository_root / "src"
    service_module = source_root / "houdini_local_agent" / "service.py"
    executable = repository_root / ".venv" / "bin" / "python"
    _require_directory(repository_root, "Local Agent repository root")
    _require_directory(source_root, "Local Agent source directory")
    _require_file(service_module, "Local Agent service module")
    _require_file(executable, "Local Agent development Python executable")
    if not os.access(executable, os.X_OK):
        raise LaunchConfigurationError(
            "Local Agent development Python executable is not executable: %s" % executable
        )

    return LocalAgentLaunchSpec(
        executable=executable,
        working_directory=repository_root,
        source_root=source_root,
        arguments=(
            "-m",
            "uvicorn",
            "houdini_local_agent.service:app",
            "--app-dir",
            "src",
            "--host",
            LOCAL_AGENT_HOST,
            "--port",
            str(LOCAL_AGENT_PORT),
        ),
    )


def build_child_environment_values(
    parent_environment: Mapping[str, str], launch_spec: LocalAgentLaunchSpec
) -> dict[str, str]:
    """Return the deterministic external-Python environment without mutating parent state."""
    child_environment = dict(parent_environment)
    child_environment.pop("PYTHONHOME", None)
    child_environment["PYTHONPATH"] = launch_spec.source_root.as_posix()
    return child_environment


def startup_failure_message(*, stderr: str, exit_code: int | None = None) -> str:
    """Return a concise, actionable message for a failed fixed service launch."""
    lowered = stderr.lower()
    if (
        "address already in use" in lowered
        or "errno 98" in lowered
        or "winerror 10048" in lowered
    ):
        return PORT_CONFLICT_MESSAGE
    if exit_code is None:
        return "Local Agent service failed to start."
    return "Local Agent service exited before becoming ready (exit code %d)." % exit_code


def _require_directory(path: Path, description: str) -> None:
    if not path.is_dir():
        raise LaunchConfigurationError("%s is missing: %s" % (description, path))


def _require_file(path: Path, description: str) -> None:
    if not path.is_file():
        raise LaunchConfigurationError("%s is missing: %s" % (description, path))
