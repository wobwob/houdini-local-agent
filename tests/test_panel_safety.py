import unittest
from pathlib import Path


PANEL_PATH = Path(__file__).parents[1] / "src" / "houdini_local_agent" / "panel.py"


class PanelSafetyTests(unittest.TestCase):
    def test_panel_has_no_execute_button_or_hom_mutation_calls(self):
        source = PANEL_PATH.read_text(encoding="utf-8")

        self.assertNotIn('QPushButton("Execute")', source)
        self.assertIn('QPushButton("Repair")', source)
        self.assertIn('QPushButton("Review")', source)
        self.assertNotIn("dry_run=False", source)
        self.assertEqual(source.count("self._schedule_check"), 1)
        self.assertEqual(source.count("self.review_button.clicked.connect(self._review)"), 1)
        self.assertIn('QtCore.QUrl("%s/review" % LOCAL_AGENT_URL)', source)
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
