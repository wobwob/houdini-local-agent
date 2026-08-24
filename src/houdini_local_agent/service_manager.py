"""Session-scoped owner for the fixed Local Agent development service."""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Literal

from PySide6 import QtCore, QtNetwork

from .service_launcher import (
    LaunchConfigurationError,
    LocalAgentLaunchSpec,
    PORT_CONFLICT_MESSAGE,
    build_local_agent_launch_spec,
    startup_failure_message,
)


LOCAL_AGENT_HEALTH_URL = "http://127.0.0.1:8765/health"
STARTUP_POLL_INTERVAL_MS = 350
STARTUP_TIMEOUT_MS = 10_000
STOP_GRACE_PERIOD_MS = 2_000
APPLICATION_SHUTDOWN_TERMINATE_WAIT_MS = 350
APPLICATION_SHUTDOWN_KILL_WAIT_MS = 150
MAX_CAPTURED_STDERR_CHARACTERS = 8_000
ServiceState = Literal[
    "unknown", "unavailable", "conflict", "starting", "stopping", "stopped", "ready"
]


@dataclass(frozen=True)
class ServiceStatus:
    """The one shared service state exposed to every Local Agent panel."""

    state: ServiceState
    message: str
    diagnostics: str
    model: str | None
    owned_by_session: bool


class LocalAgentServiceManager(QtCore.QObject):
    """Start and stop only this session's fixed Local Agent Uvicorn process."""

    status_changed = QtCore.Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self._network_manager = QtNetwork.QNetworkAccessManager(self)
        self._health_reply: QtNetwork.QNetworkReply | None = None
        self._start_after_health_check = False
        self._process: QtCore.QProcess | None = None
        self._owns_process = False
        self._shutdown_hook_connected = False
        self._shutdown_cleanup_started = False
        self._launch_spec: LocalAgentLaunchSpec | None = None
        self._stderr = ""
        self._startup_poll_timer = QtCore.QTimer(self)
        self._startup_poll_timer.setInterval(STARTUP_POLL_INTERVAL_MS)
        self._startup_poll_timer.timeout.connect(self._poll_startup_health)
        self._startup_timeout_timer = QtCore.QTimer(self)
        self._startup_timeout_timer.setSingleShot(True)
        self._startup_timeout_timer.timeout.connect(self._handle_startup_timeout)
        self._stop_kill_timer = QtCore.QTimer(self)
        self._stop_kill_timer.setSingleShot(True)
        self._stop_kill_timer.timeout.connect(self._handle_stop_grace_timeout)
        self._status = ServiceStatus(
            state="unknown",
            message="Checking Local Agent…",
            diagnostics="Endpoint: 127.0.0.1:8765\nService ownership: not yet determined.",
            model=None,
            owned_by_session=False,
        )
        self._connect_application_shutdown_hook()

    @property
    def status(self) -> ServiceStatus:
        return self._status

    def refresh_health(self) -> None:
        """Use the fixed localhost health endpoint without launching anything."""
        if self._health_reply is not None or self._status.state == "stopping":
            return
        request = QtNetwork.QNetworkRequest(QtCore.QUrl(LOCAL_AGENT_HEALTH_URL))
        reply = self._network_manager.get(request)
        self._health_reply = reply
        reply.finished.connect(lambda: self._handle_health_reply(reply))

    def start_service(self) -> bool:
        """Recognize a healthy service before launching this session's process."""
        if self._status.state in {"ready", "starting", "stopping"}:
            return False
        self._start_after_health_check = True
        self._publish(
            state="starting",
            message="Checking Local Agent…",
            diagnostics=(
                "Endpoint: 127.0.0.1:8765\n"
                "Checking GET /health before starting a Local Agent process."
            ),
            model=None,
        )
        self.refresh_health()
        return True

    def _connect_application_shutdown_hook(self) -> None:
        """Install one session hook; opening another panel reuses this manager."""
        if self._shutdown_hook_connected:
            return
        application = QtCore.QCoreApplication.instance()
        if application is None:
            return
        application.aboutToQuit.connect(self._shutdown_owned_process)
        self._shutdown_hook_connected = True

    def _shutdown_owned_process(self) -> None:
        """Bounded Houdini-exit cleanup for this manager's retained child only."""
        if self._shutdown_cleanup_started:
            return
        self._shutdown_cleanup_started = True
        process = self._process
        if (
            not self._owns_process
            or process is None
            or process.state() == QtCore.QProcess.ProcessState.NotRunning
        ):
            return
        self._cancel_pending_health_check()
        self._stop_startup_timers()
        self._stop_kill_timer.stop()
        process.terminate()
        if not process.waitForFinished(APPLICATION_SHUTDOWN_TERMINATE_WAIT_MS):
            process.kill()
            process.waitForFinished(APPLICATION_SHUTDOWN_KILL_WAIT_MS)
        self._release_owned_process(process)

    def _launch_service(self) -> bool:
        """Launch only after GET /health established that no healthy service exists."""
        if (
            self._process is not None
            and self._process.state() != QtCore.QProcess.ProcessState.NotRunning
        ):
            return False
        try:
            launch_spec = build_local_agent_launch_spec()
        except LaunchConfigurationError as error:
            self._publish_unavailable(
                message="Local Agent service could not be started.",
                diagnostics=str(error),
            )
            return False

        process = QtCore.QProcess(self)
        process.setProcessChannelMode(QtCore.QProcess.ProcessChannelMode.SeparateChannels)
        child_environment = QtCore.QProcessEnvironment.systemEnvironment()
        child_environment.remove("PYTHONHOME")
        child_environment.insert("PYTHONPATH", launch_spec.source_root.as_posix())
        process.setProcessEnvironment(child_environment)
        process.setProgram(launch_spec.executable.as_posix())
        process.setArguments(list(launch_spec.arguments))
        process.setWorkingDirectory(launch_spec.working_directory.as_posix())
        process.readyReadStandardError.connect(
            lambda: self._capture_standard_error(process)
        )
        process.errorOccurred.connect(
            lambda error: self._handle_process_error(process, error)
        )
        process.finished.connect(
            lambda exit_code, exit_status: self._handle_process_finished(
                process, exit_code, exit_status
            )
        )

        self._process = process
        self._owns_process = True
        self._launch_spec = launch_spec
        self._stderr = ""
        self._publish(
            state="starting",
            message="Starting Local Agent…",
            diagnostics=self._owned_diagnostics(
                "State: starting\nWaiting for GET /health at 127.0.0.1:8765."
            ),
            model=None,
        )
        self._startup_poll_timer.start()
        self._startup_timeout_timer.start(STARTUP_TIMEOUT_MS)
        process.start()
        self._poll_startup_health()
        return True

    def stop_service(self) -> bool:
        """Gracefully stop only the retained process owned by this Houdini session."""
        process = self._process
        if (
            not self._owns_process
            or process is None
            or self._status.state != "ready"
            or process.state() == QtCore.QProcess.ProcessState.NotRunning
        ):
            return False

        self._cancel_pending_health_check()
        self._stop_startup_timers()
        self._publish(
            state="stopping",
            message="Stopping Local Agent…",
            diagnostics=self._owned_diagnostics("State: stopping\nService stop requested by user."),
            model=None,
        )
        process.terminate()
        self._stop_kill_timer.start(STOP_GRACE_PERIOD_MS)
        return True

    def report_service_unavailable(self, diagnostics: str) -> None:
        """Share a failed normal service request with all current panel instances."""
        if self._status.state in {"starting", "stopping", "stopped", "conflict"}:
            return
        self._publish_unavailable(
            message="Local Agent unavailable",
            diagnostics=diagnostics,
        )

    def _poll_startup_health(self) -> None:
        if self._status.state == "starting":
            self.refresh_health()

    def _handle_health_reply(self, reply: QtNetwork.QNetworkReply) -> None:
        if self._health_reply is not reply:
            reply.deleteLater()
            return
        start_after_health_check = self._start_after_health_check
        self._start_after_health_check = False
        try:
            model = _health_model(reply)
        except (ValueError, json.JSONDecodeError) as error:
            if start_after_health_check:
                if (
                    self._process is not None
                    and self._process.state() != QtCore.QProcess.ProcessState.NotRunning
                ):
                    self._publish_unavailable(
                        message="Local Agent unavailable",
                        diagnostics=self._owned_diagnostics(
                            "Start Service health verification failed: %s" % error
                        ),
                    )
                else:
                    self._launch_service()
            elif self._status.state == "conflict":
                self._publish_unavailable(
                    message="Local Agent unavailable",
                    diagnostics="Fresh health check failed: %s" % error,
                )
            elif self._status.state not in {"starting", "stopping", "stopped", "unavailable"}:
                self._publish_unavailable(
                    message="Local Agent unavailable",
                    diagnostics="Health check failed: %s" % error,
                )
            return
        finally:
            if self._health_reply is reply:
                self._health_reply = None
            reply.deleteLater()

        if self._status.state == "stopping":
            return
        self._stop_startup_timers()
        if (
            self._owns_process
            and self._process is not None
            and self._process.state() == QtCore.QProcess.ProcessState.NotRunning
        ):
            # A queued finished signal may trail a fresh external health reply.
            # Do not misclassify that external responder as a process we own.
            self._release_owned_process(self._process)
        if self._owns_process:
            diagnostics = self._owned_diagnostics("State: ready\nGET /health verified readiness.")
        else:
            diagnostics = (
                "Service ownership: External\n"
                "Endpoint: 127.0.0.1:8765\n"
                "GET /health verified readiness."
            )
        self._publish(
            state="ready",
            message="Local Agent ready — %s%s"
            % (model, "" if self._owns_process else " (external)"),
            diagnostics=diagnostics,
            model=model,
        )

    def _capture_standard_error(self, process: QtCore.QProcess) -> None:
        if process is not self._process:
            return
        output = bytes(process.readAllStandardError()).decode("utf-8", "replace")
        if output:
            self._stderr = (self._stderr + output)[-MAX_CAPTURED_STDERR_CHARACTERS:]

    def _handle_process_error(
        self,
        process: QtCore.QProcess,
        error: QtCore.QProcess.ProcessError,
    ) -> None:
        if process is not self._process:
            return
        if error == QtCore.QProcess.ProcessError.FailedToStart:
            self._capture_standard_error(process)
            self._fail_started_process(
                startup_failure_message(stderr=self._stderr),
                extra_diagnostics=process.errorString(),
            )

    def _handle_process_finished(
        self,
        process: QtCore.QProcess,
        exit_code: int,
        exit_status: QtCore.QProcess.ExitStatus,
    ) -> None:
        if process is not self._process:
            return
        if self._shutdown_cleanup_started:
            self._release_owned_process(process)
            return
        self._capture_standard_error(process)
        exit_details = _exit_details(exit_code, exit_status, self._stderr)
        if self._status.state == "stopping" and self._owns_process:
            diagnostics = self._owned_diagnostics("Service stopped by user.\n\n%s" % exit_details)
            self._release_owned_process(process)
            self._publish(
                state="stopped",
                message="Local Agent stopped",
                diagnostics=diagnostics,
                model=None,
            )
        elif self._status.state == "starting":
            self._fail_started_process(
                startup_failure_message(stderr=self._stderr, exit_code=exit_code),
                extra_diagnostics=exit_details,
            )
        elif self._status.state == "ready" and self._owns_process:
            diagnostics = self._owned_diagnostics(
                "Service stopped unexpectedly.\n\n%s" % exit_details
            )
            self._release_owned_process(process)
            self._publish_unavailable(
                message="Local Agent service stopped unexpectedly",
                diagnostics=diagnostics,
            )

    def _handle_startup_timeout(self) -> None:
        if self._status.state != "starting":
            return
        self._fail_started_process(
            "Local Agent service did not become ready within 10 seconds.",
            extra_diagnostics="The process was still running, but GET /health did not succeed.",
        )

    def _handle_stop_grace_timeout(self) -> None:
        process = self._process
        if (
            self._status.state != "stopping"
            or not self._owns_process
            or process is None
            or process.state() == QtCore.QProcess.ProcessState.NotRunning
        ):
            return
        self._publish(
            state="stopping",
            message="Stopping Local Agent…",
            diagnostics=self._owned_diagnostics(
                "State: stopping\nGraceful stop timed out; terminating the owned process."
            ),
            model=None,
        )
        process.kill()

    def _fail_started_process(self, message: str, *, extra_diagnostics: str) -> None:
        process = self._process
        if process is not None:
            self._capture_standard_error(process)
        diagnostics = self._owned_diagnostics(extra_diagnostics)
        self._cancel_pending_health_check()
        self._release_owned_process(process)
        if message == PORT_CONFLICT_MESSAGE:
            self._publish(
                state="conflict",
                message=message,
                diagnostics=diagnostics,
                model=None,
            )
            return
        self._publish_unavailable(
            message=message,
            diagnostics=diagnostics,
        )

    def _release_owned_process(self, process: QtCore.QProcess | None) -> None:
        self._stop_startup_timers()
        self._stop_kill_timer.stop()
        if process is not None and process is self._process:
            self._process = None
            self._owns_process = False
            process.deleteLater()

    def _stop_startup_timers(self) -> None:
        self._startup_poll_timer.stop()
        self._startup_timeout_timer.stop()

    def _cancel_pending_health_check(self) -> None:
        self._start_after_health_check = False
        reply = self._health_reply
        self._health_reply = None
        if reply is not None:
            reply.abort()

    def _publish_unavailable(self, *, message: str, diagnostics: str) -> None:
        self._stop_startup_timers()
        self._publish(
            state="unavailable",
            message=message,
            diagnostics=diagnostics,
            model=None,
        )

    def _owned_diagnostics(self, extra: str) -> str:
        launch_spec = self._launch_spec
        lines = ["Service ownership: Owned by this Houdini session", "Endpoint: 127.0.0.1:8765"]
        if launch_spec is not None:
            lines.extend(
                [
                    "Executable: %s" % launch_spec.executable,
                    "Child Python environment: PYTHONHOME removed",
                    "Child PYTHONPATH: %s" % launch_spec.source_root,
                ]
            )
        if extra:
            lines.extend(["", extra])
        return "\n".join(lines)

    def _publish(
        self,
        *,
        state: ServiceState,
        message: str,
        diagnostics: str,
        model: str | None,
    ) -> None:
        self._status = ServiceStatus(
            state=state,
            message=message,
            diagnostics=diagnostics,
            model=model,
            owned_by_session=self._owns_process,
        )
        self.status_changed.emit(self._status)


def _health_model(reply: QtNetwork.QNetworkReply) -> str:
    if reply.error() != QtNetwork.QNetworkReply.NetworkError.NoError:
        raise ValueError(reply.errorString())
    status = reply.attribute(QtNetwork.QNetworkRequest.Attribute.HttpStatusCodeAttribute)
    if status != 200:
        raise ValueError("HTTP %s" % status)
    payload = json.loads(bytes(reply.readAll()).decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Health response must be a JSON object.")
    if payload.get("status") != "ok" or not isinstance(payload.get("model"), str):
        raise ValueError("Health response did not report an available Local Agent model.")
    return payload["model"]


def _exit_details(exit_code: int, exit_status: QtCore.QProcess.ExitStatus, stderr: str) -> str:
    status_text = (
        "NormalExit"
        if exit_status == QtCore.QProcess.ExitStatus.NormalExit
        else "CrashExit"
    )
    lines = ["Last exit code: %d" % exit_code, "Last exit status: %s" % status_text]
    if stderr.strip():
        lines.extend(["", "Last stderr:", stderr.strip()])
    return "\n".join(lines)


_service_manager: LocalAgentServiceManager | None = None


def get_local_agent_service_manager() -> LocalAgentServiceManager:
    """Return the Local Agent session singleton, retained across panel reopenings."""
    global _service_manager
    if _service_manager is None:
        _service_manager = LocalAgentServiceManager()
    else:
        _service_manager._connect_application_shutdown_hook()
    return _service_manager
