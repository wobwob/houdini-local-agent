"""Regression tests for the embedded-Houdini versus service-venv import boundary."""

import os
from pathlib import Path
import subprocess
import sys
import textwrap
import unittest


REPOSITORY_ROOT = Path(__file__).parents[1]
SOURCE_ROOT = REPOSITORY_ROOT / "src"
REQUIREMENTS_PATH = SOURCE_ROOT / "houdini_local_agent" / "requirements.py"
CAPABILITIES_PATH = SOURCE_ROOT / "houdini_local_agent" / "houdini_capabilities.py"
CHECK_STATE_PATH = SOURCE_ROOT / "houdini_local_agent" / "check_state.py"
PANEL_PATH = SOURCE_ROOT / "houdini_local_agent" / "panel.py"


class HoudiniImportBoundaryTests(unittest.TestCase):
    def test_lightweight_requirement_module_uses_only_stdlib_imports(self):
        source = REQUIREMENTS_PATH.read_text(encoding="utf-8")

        self.assertNotIn("pydantic", source.lower())
        self.assertNotIn("PySide", source)
        self.assertNotIn("import hou", source)

    def test_panel_import_graph_loads_with_pydantic_explicitly_blocked(self):
        """Use one fresh interpreter so prior service imports cannot mask a dependency."""
        script = textwrap.dedent(
            """
            import builtins
            import sys
            import types

            real_import = builtins.__import__
            def blocked_import(name, globals=None, locals=None, fromlist=(), level=0):
                if name == "pydantic" or name.startswith("pydantic."):
                    raise ModuleNotFoundError("pydantic deliberately blocked for Houdini import test")
                return real_import(name, globals, locals, fromlist, level)

            builtins.__import__ = blocked_import
            sys.modules.pop("pydantic", None)

            class QObject:
                pass

            class QWidget:
                pass

            qt_core = types.ModuleType("PySide6.QtCore")
            qt_core.QObject = QObject
            qt_core.Signal = lambda *args, **kwargs: object()
            qt_gui = types.ModuleType("PySide6.QtGui")
            qt_network = types.ModuleType("PySide6.QtNetwork")
            qt_widgets = types.ModuleType("PySide6.QtWidgets")
            qt_widgets.QWidget = QWidget
            pyside = types.ModuleType("PySide6")
            pyside.QtCore = qt_core
            pyside.QtGui = qt_gui
            pyside.QtNetwork = qt_network
            pyside.QtWidgets = qt_widgets
            sys.modules.update({
                "hou": types.ModuleType("hou"),
                "PySide6": pyside,
                "PySide6.QtCore": qt_core,
                "PySide6.QtGui": qt_gui,
                "PySide6.QtNetwork": qt_network,
                "PySide6.QtWidgets": qt_widgets,
            })

            from houdini_local_agent.requirements import RequirementSelection
            from houdini_local_agent.check_state import CheckLifecycle
            import houdini_local_agent.panel

            assert RequirementSelection(controller_null=True).to_dict()["controller_null"] is True
            assert CheckLifecycle().original_requirements is None
            """
        )
        environment = os.environ.copy()
        existing_path = environment.get("PYTHONPATH")
        environment["PYTHONPATH"] = (
            str(SOURCE_ROOT)
            if not existing_path
            else str(SOURCE_ROOT) + os.pathsep + existing_path
        )

        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=REPOSITORY_ROOT,
            env=environment,
            text=True,
            capture_output=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_houdini_side_modules_do_not_import_the_service_model_module(self):
        for path in (CAPABILITIES_PATH, CHECK_STATE_PATH, PANEL_PATH):
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("from .models", source)
            self.assertNotIn("import pydantic", source)


if __name__ == "__main__":
    unittest.main()
