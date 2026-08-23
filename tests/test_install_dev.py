import importlib.util
import json
import tempfile
import unittest
import xml.etree.ElementTree as ElementTree
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).parents[1]
INSTALLER_PATH = REPOSITORY_ROOT / "scripts" / "install_dev.py"
PANEL_PATH = REPOSITORY_ROOT / "houdini" / "python_panels" / "houdini_local_agent.pypanel"


def load_installer():
    specification = importlib.util.spec_from_file_location("local_agent_install_dev", INSTALLER_PATH)
    if specification is None or specification.loader is None:
        raise RuntimeError("Could not load Local Agent development installer.")
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


class DevelopmentInstallTests(unittest.TestCase):
    def test_installer_writes_a_separate_package_file(self):
        installer = load_installer()
        with tempfile.TemporaryDirectory() as temporary_directory:
            preferences = Path(temporary_directory) / "houdini21.0"
            package_path = installer.install_development_package(preferences, REPOSITORY_ROOT)
            package = json.loads(package_path.read_text(encoding="utf-8"))
            removed_path = installer.uninstall_development_package(preferences)

        self.assertEqual(package_path.name, "houdini_local_agent_dev.json")
        self.assertEqual(removed_path, package_path)
        self.assertEqual(package["hpath"], "$HOUDINI_LOCAL_AGENT_ROOT/houdini")
        self.assertIn("PYTHONPATH", package["env"][1])
        self.assertEqual(package["env"][0]["HOUDINI_LOCAL_AGENT_ROOT"], REPOSITORY_ROOT.as_posix())

    def test_panel_definition_has_a_unique_read_only_create_hook(self):
        root = ElementTree.parse(PANEL_PATH).getroot()
        interface = root.find("interface")
        script = interface.findtext("script") if interface is not None else ""

        self.assertEqual(root.tag, "pythonPanelDocument")
        self.assertEqual(interface.get("name"), "houdini_local_agent_experimental")
        self.assertIn("Houdini Local Agent [EXPERIMENTAL]", interface.get("label"))
        self.assertIn("onCreateInterface", script)
        self.assertIn("panel.create_panel", script)
        self.assertNotIn("execute_operations", script)


if __name__ == "__main__":
    unittest.main()
