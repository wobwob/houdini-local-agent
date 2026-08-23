import unittest
from pathlib import Path


PANEL_PATH = Path(__file__).parents[1] / "src" / "houdini_local_agent" / "panel.py"


class PanelSafetyTests(unittest.TestCase):
    def test_panel_has_no_classic_bridge_execution_or_hom_mutation_calls(self):
        source = PANEL_PATH.read_text(encoding="utf-8")

        self.assertNotIn("houdini_chat_bridge.executor", source)
        self.assertNotIn("execute_operations", source)
        for mutation_call in (
            "createNode(",
            "destroy(",
            "setInput(",
            "setDisplayFlag(",
            "setRenderFlag(",
            "setParmTemplateGroup(",
        ):
            self.assertNotIn(mutation_call, source)


if __name__ == "__main__":
    unittest.main()
