import unittest
from pathlib import Path


PANEL_PATH = Path(__file__).parents[1] / "src" / "houdini_local_agent" / "panel.py"
STATE_PATH = Path(__file__).parents[1] / "src" / "houdini_local_agent" / "check_state.py"
BRIDGE_CHECK_PATH = Path(__file__).parents[1] / "src" / "houdini_local_agent" / "bridge_check.py"
SERVICE_PATH = Path(__file__).parents[1] / "src" / "houdini_local_agent" / "service.py"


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
            "layoutChildren(",
        ):
            self.assertNotIn(mutation_call, source)

        self.assertEqual(bridge_source.count("dry_run=False"), 1)
        self.assertIn("def run_manual_execute(", bridge_source)
        self.assertIn("if preflight_result.get(\"success\") is not True:", bridge_source)
        self.assertNotIn('@app.post("/execute"', SERVICE_PATH.read_text(encoding="utf-8"))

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
        self.assertIn("self._review(", source)
        self.assertIn("MAX_AUTO_INTENT_REPAIR_ATTEMPTS", state_source)
        self.assertIn("MAX_AUTO_REPAIR_OPERATIONS_PER_GENERATION", state_source)
        self.assertIn("can_auto_intent_repair", state_source)
        self.assertIn("record_auto_intent_review_result", source)
        self.assertIn("mark_auto_preparation_ready", source)
        self.assertNotIn("self._schedule_execute()", source)

    def test_direct_check_has_a_second_local_semantic_gate_before_classic_bridge_import(self):
        source = PANEL_PATH.read_text(encoding="utf-8")
        check_flow = source.split("    def _run_check(", 1)[1].split(
            "    def _schedule_execute", 1
        )[0]

        self.assertIn("if self._check_lifecycle.local_semantic_errors:", check_flow)
        self.assertIn("Local Semantic Validation must pass before Bridge Check.", check_flow)
        self.assertLess(
            check_flow.index("if self._check_lifecycle.local_semantic_errors:"),
            check_flow.index("from houdini_chat_bridge.executor import execute_operations"),
        )

    def test_direct_bridge_repair_collects_read_only_grounding_without_staged_flow(self):
        source = PANEL_PATH.read_text(encoding="utf-8")
        repair_flow = source.split("    def _start_repair(", 1)[1].split(
            "    def _handle_repair_reply", 1
        )[0]

        self.assertIn("affected_planned_sop_type_names", repair_flow)
        self.assertIn("_affected_existing_sop_type_names", repair_flow)
        self.assertIn('"houdini_capabilities"', repair_flow)
        self.assertIn('if repair_feedback.source == "bridge_check":', repair_flow)
        self.assertLess(
            repair_flow.index('if repair_feedback.source == "bridge_check":'),
            repair_flow.index("affected_planned_sop_type_names"),
        )
        self.assertNotIn("_start_stage_bridge_repair(", repair_flow)

    def test_normal_ui_uses_collapsed_diagnostics_for_manual_controls(self):
        source = PANEL_PATH.read_text(encoding="utf-8")

        self.assertIn('QtWidgets.QGroupBox("Status")', source)
        self.assertIn('self.diagnostics_toggle.setText("Diagnostics")', source)
        self.assertIn("self.diagnostics_toggle.setChecked(False)", source)
        self.assertIn("self.diagnostics_content.setVisible(False)", source)
        self.assertIn("diagnostics_layout.addLayout(manual_controls)", source)
        self.assertIn("format_service_indicator", source)

    def test_panel_layout_uses_a_resizable_scroll_area_and_vertical_proposal_splitter(self):
        source = PANEL_PATH.read_text(encoding="utf-8")

        self.assertIn("self.panel_scroll_area = QtWidgets.QScrollArea()", source)
        self.assertIn("self.panel_scroll_area.setWidgetResizable(True)", source)
        self.assertIn("self.panel_scroll_area.setVerticalScrollBarPolicy(", source)
        self.assertIn("QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded", source)
        self.assertIn("self.panel_scroll_area.setWidget(self.panel_content)", source)
        self.assertIn("self.proposal_splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)", source)
        self.assertIn("self.proposal_splitter.addWidget(self.patch_group)", source)
        self.assertIn("self.proposal_splitter.addWidget(self.lower_section)", source)
        self.assertIn("self.proposal_splitter.setChildrenCollapsible(False)", source)
        self.assertIn("self.proposal_splitter.setCollapsible(0, False)", source)
        self.assertIn("self.proposal_splitter.setCollapsible(1, False)", source)
        self.assertIn("self.proposal_splitter.setStretchFactor(0, 3)", source)
        self.assertIn("self.proposal_splitter.setStretchFactor(1, 1)", source)
        self.assertIn("self.proposal_splitter.setSizes([360, 240])", source)
        self.assertIn("self.patch_output.setMinimumHeight(120)", source)
        self.assertIn("lower_layout.addWidget(self.diagnostics_content)", source)
        self.assertIn("self.generate_button.clicked.connect(self._generate)", source)
        self.assertIn("self.execute_button.clicked.connect(self._schedule_execute)", source)


if __name__ == "__main__":
    unittest.main()
