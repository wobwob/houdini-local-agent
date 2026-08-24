import os
from pathlib import Path
import tempfile
import unittest

from houdini_local_agent.service_launcher import (
    LaunchConfigurationError,
    build_child_environment_values,
    build_local_agent_launch_spec,
    startup_failure_message,
)


REPOSITORY_ROOT = Path(__file__).parents[1]
LAUNCHER_PATH = REPOSITORY_ROOT / "src" / "houdini_local_agent" / "service_launcher.py"
MANAGER_PATH = REPOSITORY_ROOT / "src" / "houdini_local_agent" / "service_manager.py"
PANEL_PATH = REPOSITORY_ROOT / "src" / "houdini_local_agent" / "panel.py"
SERVICE_PATH = REPOSITORY_ROOT / "src" / "houdini_local_agent" / "service.py"


class ServiceLaunchSpecTests(unittest.TestCase):
    def test_fixed_development_launch_uses_the_checkout_venv_and_loopback_uvicorn(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            module_file = root / "src" / "houdini_local_agent" / "service_manager.py"
            service_file = root / "src" / "houdini_local_agent" / "service.py"
            python_executable = root / ".venv" / "bin" / "python"
            module_file.parent.mkdir(parents=True)
            python_executable.parent.mkdir(parents=True)
            module_file.touch()
            service_file.touch()
            python_executable.touch()
            os.chmod(python_executable, 0o755)

            spec = build_local_agent_launch_spec(module_file)

        self.assertEqual(spec.executable, python_executable)
        self.assertEqual(spec.working_directory, root)
        self.assertEqual(spec.source_root, root / "src")
        self.assertEqual(
            spec.arguments,
            (
                "-m",
                "uvicorn",
                "houdini_local_agent.service:app",
                "--app-dir",
                "src",
                "--host",
                "127.0.0.1",
                "--port",
                "8765",
            ),
        )

    def test_child_environment_removes_houdini_pythonhome_without_mutating_parent(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            module_file = root / "src" / "houdini_local_agent" / "service_manager.py"
            service_file = root / "src" / "houdini_local_agent" / "service.py"
            python_executable = root / ".venv" / "bin" / "python"
            module_file.parent.mkdir(parents=True)
            python_executable.parent.mkdir(parents=True)
            module_file.touch()
            service_file.touch()
            python_executable.touch()
            os.chmod(python_executable, 0o755)
            spec = build_local_agent_launch_spec(module_file)
            parent_environment = {
                "PYTHONHOME": "/opt/hfs21.0.729/python",
                "PYTHONPATH": "/opt/hfs21.0.729/python:/classic-bridge/src",
                "HOUDINI_VERSION": "21.0.729",
            }

            child_environment = build_child_environment_values(parent_environment, spec)

        self.assertEqual(parent_environment["PYTHONHOME"], "/opt/hfs21.0.729/python")
        self.assertEqual(
            parent_environment["PYTHONPATH"], "/opt/hfs21.0.729/python:/classic-bridge/src"
        )
        self.assertNotIn("PYTHONHOME", child_environment)
        self.assertEqual(child_environment["PYTHONPATH"], (root / "src").as_posix())
        self.assertEqual(child_environment["HOUDINI_VERSION"], "21.0.729")
        self.assertNotIn("os.environ", LAUNCHER_PATH.read_text(encoding="utf-8"))

    def test_launch_refuses_an_unvalidated_development_checkout(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            module_file = (
                Path(temporary_directory) / "src" / "houdini_local_agent" / "service_manager.py"
            )
            module_file.parent.mkdir(parents=True)
            module_file.touch()

            with self.assertRaisesRegex(LaunchConfigurationError, "service module is missing"):
                build_local_agent_launch_spec(module_file)

    def test_port_conflict_has_a_clear_non_destructive_error(self):
        message = startup_failure_message(
            stderr="ERROR: [Errno 98] error while attempting to bind on address",
            exit_code=1,
        )

        self.assertEqual(
            message,
            "Port 8765 is already in use, but Local Agent is not responding.",
        )


class ServiceManagerSafetyTests(unittest.TestCase):
    def test_manager_uses_one_fixed_qprocess_with_bounded_health_polling(self):
        source = MANAGER_PATH.read_text(encoding="utf-8")

        self.assertIn("class LocalAgentServiceManager(QtCore.QObject)", source)
        self.assertIn("self._process: QtCore.QProcess | None = None", source)
        self.assertIn("QtCore.QProcess(self)", source)
        self.assertIn("QtCore.QProcessEnvironment.systemEnvironment()", source)
        self.assertIn('child_environment.remove("PYTHONHOME")', source)
        self.assertIn(
            'child_environment.insert("PYTHONPATH", launch_spec.source_root.as_posix())',
            source,
        )
        self.assertIn("process.setProcessEnvironment(child_environment)", source)
        self.assertIn("process.setProgram(launch_spec.executable.as_posix())", source)
        self.assertIn("process.setArguments(list(launch_spec.arguments))", source)
        self.assertIn("process.setWorkingDirectory(launch_spec.working_directory.as_posix())", source)
        self.assertIn("process.start()", source)
        self.assertIn("STARTUP_POLL_INTERVAL_MS = 350", source)
        self.assertIn("STARTUP_TIMEOUT_MS = 10_000", source)
        self.assertIn("self._startup_timeout_timer.start(STARTUP_TIMEOUT_MS)", source)
        self.assertIn("LOCAL_AGENT_HEALTH_URL = \"http://127.0.0.1:8765/health\"", source)
        self.assertIn('state="starting"', source)
        self.assertIn('state="ready"', source)
        self.assertIn("def _handle_startup_timeout", source)
        self.assertIn("def _fail_started_process", source)
        self.assertIn("def stop_service", source)
        self.assertIn("STOP_GRACE_PERIOD_MS = 2_000", source)
        self.assertIn("def _handle_stop_grace_timeout", source)
        self.assertNotIn("shell=True", source)
        self.assertNotIn("os.system", source)
        self.assertNotIn("subprocess", source)

    def test_manager_prevents_duplicate_starts_and_targets_stop_only_at_the_owned_process(self):
        source = MANAGER_PATH.read_text(encoding="utf-8")

        self.assertIn('if self._status.state in {"ready", "starting", "stopping"}:', source)
        self.assertIn("self._start_after_health_check = True", source)
        self.assertIn("self.refresh_health()", source)
        self.assertIn("def _launch_service", source)
        self.assertIn("if start_after_health_check:", source)
        self.assertIn("self._process.state() != QtCore.QProcess.ProcessState.NotRunning", source)
        self.assertIn("self._owns_process = False", source)
        self.assertEqual(source.count("self._owns_process = True"), 1)
        self.assertIn("Service ownership: External", source)
        self.assertIn("def stop_service", source)
        self.assertIn("not self._owns_process", source)
        self.assertIn("process.terminate()", source)
        self.assertIn("process.kill()", source)
        self.assertIn("self._status.state != \"stopping\"", source)
        self.assertIn("or not self._owns_process", source)
        self.assertNotIn("fuser", source)
        self.assertNotIn("pkill", source)
        self.assertNotIn("lsof", source)
        self.assertIn("PORT_CONFLICT_MESSAGE", source)
        self.assertIn("Local Agent service stopped unexpectedly", source)
        self.assertIn('"NormalExit"', source)
        self.assertIn("get_local_agent_service_manager", source)

    def test_application_shutdown_targets_only_the_retained_owned_process_once(self):
        source = MANAGER_PATH.read_text(encoding="utf-8")

        self.assertIn("QtCore.QCoreApplication.instance()", source)
        self.assertEqual(source.count("application.aboutToQuit.connect"), 1)
        self.assertIn("if self._shutdown_hook_connected:", source)
        self.assertIn("def _shutdown_owned_process", source)
        self.assertIn("if self._shutdown_cleanup_started:", source)
        self.assertIn("not self._owns_process", source)
        self.assertIn("APPLICATION_SHUTDOWN_TERMINATE_WAIT_MS = 350", source)
        self.assertIn("APPLICATION_SHUTDOWN_KILL_WAIT_MS = 150", source)
        self.assertIn("process.terminate()", source)
        self.assertIn("process.waitForFinished(APPLICATION_SHUTDOWN_TERMINATE_WAIT_MS)", source)
        self.assertIn("process.kill()", source)
        self.assertIn("process.waitForFinished(APPLICATION_SHUTDOWN_KILL_WAIT_MS)", source)
        self.assertIn("_service_manager._connect_application_shutdown_hook()", source)
        self.assertNotIn("atexit", source)
        self.assertNotIn("fuser", source)
        self.assertNotIn("pkill", source)
        self.assertNotIn("lsof", source)

    def test_panel_exposes_start_only_for_unavailable_service_and_keeps_workflow_explicit(self):
        panel_source = PANEL_PATH.read_text(encoding="utf-8")
        service_source = SERVICE_PATH.read_text(encoding="utf-8")

        self.assertIn('QPushButton("Start Service")', panel_source)
        self.assertIn('QPushButton("Stop Service")', panel_source)
        self.assertIn("status.state in {\"unavailable\", \"stopped\"}", panel_source)
        self.assertIn('"Starting…" if status.state == "starting" else "Start Service"', panel_source)
        self.assertIn('self._set_service_indicator("busy", "Starting Local Agent…")', panel_source)
        self.assertIn('self._set_service_indicator("unknown", "Local Agent stopped")', panel_source)
        self.assertIn("self._service_available = status.state == \"ready\"", panel_source)
        self.assertIn("self.generate_button.setEnabled(not busy and self._service_available)", panel_source)
        self.assertIn("self._service_manager.start_service()", panel_source)
        self.assertIn("self._service_manager.stop_service()", panel_source)
        self.assertIn("status.state == \"ready\" and status.owned_by_session", panel_source)
        self.assertIn('" (external)"', panel_source)
        self.assertIn('" (external)"', MANAGER_PATH.read_text(encoding="utf-8"))
        self.assertIn("self.execute_button.clicked.connect(self._schedule_execute)", panel_source)
        self.assertIn("run_manual_execute(", panel_source)
        self.assertNotIn("QProcess", service_source)
        self.assertNotIn('@app.post("/start"', service_source)
        self.assertNotIn('@app.post("/stop"', service_source)
        self.assertNotIn('@app.post("/execute"', service_source)


if __name__ == "__main__":
    unittest.main()
