import unittest
from pathlib import Path


PANEL_PATH = Path(__file__).parents[1] / "src" / "houdini_local_agent" / "panel.py"
STATE_PATH = Path(__file__).parents[1] / "src" / "houdini_local_agent" / "check_state.py"
BRIDGE_CHECK_PATH = Path(__file__).parents[1] / "src" / "houdini_local_agent" / "bridge_check.py"


class PanelSafetyTests(unittest.TestCase):
    def test_panel_has_only_explicit_manual_execute_and_no_hom_mutation_calls(self):
        source = PANEL_PATH.read_text(encoding="utf-8")
        bridge_source = BRIDGE_CHECK_PATH.read_text(encoding="utf-8")

        self.assertIn('QPushButton("Execute")', source)
        self.assertIn('QPushButton("Repair")', source)
        self.assertIn('QPushButton("Review")', source)
        self.assertNotIn("dry_run=False", source)
        self.assertEqual(source.count("self.execute_button.clicked.connect(self._schedule_execute)"), 1)
        self.assertIn("run_manual_execute(", source)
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

        self.assertEqual(bridge_source.count("dry_run=False"), 1)
        self.assertIn("def run_manual_execute(", bridge_source)
        self.assertIn("if preflight_result.get(\"success\") is not True:", bridge_source)

    def test_execute_flow_does_not_make_a_local_agent_service_request(self):
        source = PANEL_PATH.read_text(encoding="utf-8")
        execute_flow = source.split("    def _run_execute", 1)[1].split(
            "    def _repair", 1
        )[0]

        self.assertIn("run_manual_execute(", execute_flow)
        self.assertNotIn("QNetwork", execute_flow)
        self.assertNotIn("LOCAL_AGENT_URL", execute_flow)
        self.assertNotIn("self._review(", execute_flow)
        self.assertNotIn("self._start_repair(", execute_flow)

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
