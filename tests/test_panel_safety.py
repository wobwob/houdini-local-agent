import unittest
from pathlib import Path


PANEL_PATH = Path(__file__).parents[1] / "src" / "houdini_local_agent" / "panel.py"
STATE_PATH = Path(__file__).parents[1] / "src" / "houdini_local_agent" / "check_state.py"


class PanelSafetyTests(unittest.TestCase):
    def test_panel_has_no_execute_button_or_hom_mutation_calls(self):
        source = PANEL_PATH.read_text(encoding="utf-8")

        self.assertNotIn('QPushButton("Execute")', source)
        self.assertIn('QPushButton("Repair")', source)
        self.assertIn('QPushButton("Review")', source)
        self.assertNotIn("dry_run=False", source)
        self.assertEqual(source.count("self.check_button.clicked.connect(self._schedule_check)"), 1)
        self.assertNotIn(".click()", source)
        self.assertEqual(source.count("self.review_button.clicked.connect(self._review)"), 1)
        self.assertIn('QtCore.QUrl("%s/review" % LOCAL_AGENT_URL)', source)
        self.assertIn('"source": "intent_review"', source)
        self.assertIn('"intent_review": repair_feedback.payload', source)
        for mutation_call in (
            "createNode(",
            "destroy(",
            "setInput(",
            "setDisplayFlag(",
            "setRenderFlag(",
            "setParmTemplateGroup(",
        ):
            self.assertNotIn(mutation_call, source)

    def test_panel_uses_explicit_auto_validation_and_generation_guards(self):
        source = PANEL_PATH.read_text(encoding="utf-8")
        state_source = STATE_PATH.read_text(encoding="utf-8")

        self.assertIn("MAX_AUTO_BRIDGE_REPAIR_ATTEMPTS = 2", state_source)
        self.assertIn("self._proposal_generation", source)
        self.assertIn("proposal_generation != self._proposal_generation", source)
        self.assertIn("self._start_repair(", source)
        self.assertIn("automatic=True", source)
        self.assertNotIn("self._review()", source)


if __name__ == "__main__":
    unittest.main()
