import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

from houdini_local_agent.bridge_check import GeneratedPatchContext
from houdini_local_agent.check_state import CheckLifecycle
from houdini_local_agent.models import AgentResponse, IntentReviewResponse, ModelingRequirements
from houdini_local_agent.requirements import HdaEnvironment, RequirementSelection
from houdini_local_agent.service import GenerateRequest, RepairRequest, ReviewRequest, generate, repair, review


REPOSITORY_ROOT = Path(__file__).parents[1]
PANEL_PATH = REPOSITORY_ROOT / "src" / "houdini_local_agent" / "panel.py"
README_PATH = REPOSITORY_ROOT / "README.md"
USER_GUIDE_PATH = REPOSITORY_ROOT / "docs" / "user-guide.md"
ARCHITECTURE_PATH = REPOSITORY_ROOT / "docs" / "architecture.md"

ALL_FALSE_REQUIREMENTS = {
    "controller_null": False,
    "comments": False,
    "cleanup": False,
    "network_boxes": False,
    "object_merges": False,
    "create_hda": False,
}

SELECTED_REQUIREMENTS = {
    "controller_null": True,
    "comments": False,
    "cleanup": False,
    "network_boxes": True,
    "object_merges": False,
    "create_hda": False,
}


def generated_result() -> AgentResponse:
    return AgentResponse.model_validate(
        {
            "message": "Set the requested parameter.",
            "patch": [
                {
                    "action": "set_parameter",
                    "node": {"path": "MOVE_BODY"},
                    "parameter": "ty",
                    "value": 2.5,
                }
            ],
        }
    )


class ModelingRequirementRequestTests(unittest.TestCase):
    def test_generate_request_serializes_each_selection_and_defaults_unselected_to_false(self):
        request = GenerateRequest(
            context="MOVE_BODY [Sop/xform]",
            request="Set ty.",
            requirements={"controller_null": True, "network_boxes": True},
        )

        self.assertEqual(request.requirements.model_dump(mode="json"), SELECTED_REQUIREMENTS)
        self.assertEqual(
            GenerateRequest(context="MOVE_BODY [Sop/xform]", request="Set ty.")
            .requirements.model_dump(mode="json"),
            ALL_FALSE_REQUIREMENTS,
        )

    def test_requirements_are_typed_and_reject_unknown_preference_keys(self):
        with self.assertRaises(ValidationError):
            GenerateRequest(
                context="MOVE_BODY [Sop/xform]",
                request="Set ty.",
                requirements={"controller_null": True, "arbitrary_preference": True},
            )

    def test_generate_sends_structured_requirements_and_semantics_to_qwen(self):
        request = GenerateRequest(
            context="MOVE_BODY [Sop/xform]",
            request="Set ty.",
            requirements=SELECTED_REQUIREMENTS,
        )

        with patch("houdini_local_agent.service.generate_patch", return_value=generated_result()) as mocked:
            generate(request)

        prompt = mocked.call_args.kwargs["user_prompt"]
        self.assertIn('"controller_null": true', prompt)
        self.assertIn('"network_boxes": true', prompt)
        self.assertIn('"object_merges": false', prompt)
        self.assertIn("parameter references or expressions", prompt)
        self.assertIn("SOP geometry chain", prompt)
        self.assertIn("focused black Network Boxes", prompt)

    def test_bridge_repair_preserves_requirements_in_the_qwen_prompt(self):
        request = RepairRequest(
            context="MOVE_BODY [Sop/xform]",
            request="Set ty.",
            requirements=SELECTED_REQUIREMENTS,
            patch=[],
            feedback={"source": "bridge_check", "check_error": "ty is unavailable"},
        )

        with patch(
            "houdini_local_agent.service.generate_structured_response",
            return_value=generated_result(),
        ) as mocked:
            repair(request)

        prompt = mocked.call_args.kwargs["user_prompt"]
        self.assertIn('"controller_null": true', prompt)
        self.assertIn('"network_boxes": true', prompt)
        self.assertIn("ty is unavailable", prompt)

    def test_intent_review_preserves_requirements_in_the_qwen_prompt(self):
        checked_review = IntentReviewResponse.model_validate(
            {"passed": True, "summary": "Complete.", "issues": []}
        )
        request = ReviewRequest(
            context="MOVE_BODY [Sop/xform]",
            request="Set ty.",
            requirements=SELECTED_REQUIREMENTS,
            patch=[],
            houdini_check_passed=True,
        )

        with patch(
            "houdini_local_agent.service.generate_structured_response",
            return_value=checked_review,
        ) as mocked:
            review(request)

        prompt = mocked.call_args.kwargs["user_prompt"]
        self.assertIn('"controller_null": true', prompt)
        self.assertIn('"network_boxes": true', prompt)
        self.assertIn("selected modeling requirement", mocked.call_args.kwargs["system_prompt"])

    def test_intent_repair_preserves_requirements_in_the_qwen_prompt(self):
        request = RepairRequest(
            context="MOVE_BODY [Sop/xform]",
            request="Set ty.",
            requirements=SELECTED_REQUIREMENTS,
            patch=[],
            feedback={
                "source": "intent_review",
                "houdini_check_passed": True,
                "intent_review": {
                    "passed": False,
                    "summary": "Controller architecture is missing.",
                    "issues": [
                        {
                            "category": "missing_requirement",
                            "message": "Use the selected controller requirement where applicable.",
                        }
                    ],
                },
            },
        )

        with patch("houdini_local_agent.service.generate_patch", return_value=generated_result()) as mocked:
            repair(request)

        prompt = mocked.call_args.kwargs["user_prompt"]
        self.assertIn('"controller_null": true', prompt)
        self.assertIn('"network_boxes": true', prompt)
        self.assertIn("Controller architecture is missing.", prompt)


class RequirementLineageTests(unittest.TestCase):
    def test_generated_proposal_freezes_requirements_through_repair_and_review(self):
        lifecycle = CheckLifecycle()
        selected = RequirementSelection.from_mapping(SELECTED_REQUIREMENTS)
        lifecycle.record_generated_patch(
            [],
            GeneratedPatchContext("/obj/geo1"),
            original_context="Houdini network context",
            original_request="Create a procedural table.",
            original_requirements=selected,
        )

        later_checkbox_values = selected.to_dict()
        later_checkbox_values["controller_null"] = False
        later_checkbox_values["comments"] = True
        lifecycle.record_repaired_patch([])
        lifecycle.record_check_result("Passed", passed=True)

        self.assertEqual(lifecycle.original_requirements, selected)
        self.assertEqual(lifecycle.original_requirements.to_dict(), SELECTED_REQUIREMENTS)
        self.assertTrue(lifecycle.can_review)

    def test_new_generation_clears_requirement_lineage(self):
        lifecycle = CheckLifecycle()
        lifecycle.record_generated_patch(
            [],
            GeneratedPatchContext("/obj/geo1"),
            original_context="Houdini network context",
            original_request="Create a procedural table.",
            original_requirements=SELECTED_REQUIREMENTS,
        )

        lifecycle.begin_generation()

        self.assertIsNone(lifecycle.original_requirements)


class RequirementSelectionTests(unittest.TestCase):
    def test_lightweight_selection_serializes_all_six_boolean_values(self):
        selection = RequirementSelection(controller_null=True, cleanup=True, network_boxes=True)

        self.assertEqual(
            selection.to_dict(),
            {
                "controller_null": True,
                "comments": False,
                "cleanup": True,
                "network_boxes": True,
                "object_merges": False,
                "create_hda": False,
            },
        )

    def test_lightweight_selection_is_immutable_and_rejects_invalid_ui_values(self):
        selection = RequirementSelection.from_mapping(SELECTED_REQUIREMENTS)

        with self.assertRaises(AttributeError):
            selection.comments = True
        with self.assertRaises(ValueError):
            RequirementSelection.from_mapping({"unknown": True})
        with self.assertRaises(TypeError):
            RequirementSelection.from_mapping({"comments": "true"})
        with self.assertRaises(TypeError):
            RequirementSelection(create_hda="true")


class RequirementsPanelSourceTests(unittest.TestCase):
    def test_normal_panel_contains_compact_visible_requirement_controls_and_qsettings(self):
        source = PANEL_PATH.read_text(encoding="utf-8")
        normal_ui = source.split("self.diagnostics_content = QtWidgets.QWidget()", 1)[0]

        self.assertIn('QtWidgets.QGroupBox("Requirements")', normal_ui)
        for label in (
            'QCheckBox("Controller NULL")',
            'QCheckBox("Comments")',
            'QCheckBox("Cleanup")',
            'QCheckBox("Network Boxes")',
            'QCheckBox("Object Merges")',
        ):
            self.assertIn(label, normal_ui)
        self.assertNotIn('QCheckBox("Create HDA")', normal_ui)
        self.assertIn("QtWidgets.QGridLayout(self.requirements_group)", normal_ui)
        self.assertIn("QtCore.QSettings(", source)
        self.assertIn('_REQUIREMENT_SETTINGS_PREFIX = "modeling_requirements"', source)
        self.assertIn("self._load_requirement_setting(key)", source)
        self.assertIn("self._save_requirement_setting(", source)
        for key in (
            "controller_null",
            "comments",
            "cleanup",
            "network_boxes",
            "object_merges",
        ):
            self.assertIn('("%s", self.' % key, normal_ui)

    def test_panel_snapshots_requirements_for_generate_and_reuses_lineage_for_repair_review(self):
        source = PANEL_PATH.read_text(encoding="utf-8")

        self.assertIn("requirements = self._current_modeling_requirements()", source)
        self.assertIn('"requirements": requirements.to_dict()', source)
        self.assertIn("original_requirements=original_requirements", source)
        self.assertGreaterEqual(
            source.count('"requirements": original_requirements.to_dict()'), 2
        )
        self.assertIn("_post_stage_request", source)

    def test_primary_and_requirement_controls_have_distinct_tooltips(self):
        source = PANEL_PATH.read_text(encoding="utf-8")

        for control in (
            "start_service_button",
            "stop_service_button",
            "context_mode",
            "request_editor",
            "generate_button",
            "patch_group",
            "status_group",
            "execute_button",
            "diagnostics_toggle",
            "check_button",
            "repair_button",
            "review_button",
            "controller_null_requirement",
            "comments_requirement",
            "cleanup_requirement",
            "network_boxes_requirement",
            "object_merges_requirement",
        ):
            self.assertIn("%s.setToolTip(" % control, source)

    def test_normal_generate_uses_one_direct_patch_and_never_enters_staging(self):
        source = PANEL_PATH.read_text(encoding="utf-8")
        generate_method = source.split("    def _generate", 1)[1].split(
            "    def _capture_generated_patch_context", 1
        )[0]

        self.assertIn('QtCore.QUrl("%s/generate" % LOCAL_AGENT_URL)', generate_method)
        self.assertIn("self._handle_generate_reply(", generate_method)
        self.assertNotIn('QtCore.QUrl("%s/plan" % LOCAL_AGENT_URL)', generate_method)
        self.assertNotIn("_handle_plan_reply(", generate_method)
        self.assertNotIn("_capture_hda_environment", generate_method)
        self.assertNotIn("hou.eval", source)

    def test_direct_generation_explains_the_simple_patch_size_boundary(self):
        source = PANEL_PATH.read_text(encoding="utf-8")

        self.assertIn("Generation exceeded the simple PATCH output budget.", source)
        self.assertIn("Break the request into smaller modeling requests", source)


class RequirementsDocumentationTests(unittest.TestCase):
    def test_documentation_exists_and_does_not_claim_image_input_is_available(self):
        for path in (README_PATH, USER_GUIDE_PATH, ARCHITECTURE_PATH):
            self.assertTrue(path.is_file(), path)
            text = path.read_text(encoding="utf-8").lower()
            self.assertIn("reference image input is planned but not implemented", text)
            self.assertNotIn("image input is available", text)

    def test_docs_center_the_direct_simple_workflow_and_park_hda(self):
        for path in (README_PATH, USER_GUIDE_PATH, ARCHITECTURE_PATH):
            text = path.read_text(encoding="utf-8")
            self.assertIn("Intent Review", text)
            self.assertIn("wip/hda-experiments-2026-08-24", text)
        self.assertIn("POST /generate", README_PATH.read_text(encoding="utf-8"))
        self.assertIn("there is no **Create HDA**", README_PATH.read_text(encoding="utf-8"))


class ControllerNullPrecedenceTests(unittest.TestCase):
    def test_explicit_no_new_nodes_overrides_the_controller_preference_in_generate_and_review(self):
        from houdini_local_agent.prompts import REVIEW_SYSTEM_PROMPT, SYSTEM_PROMPT

        self.assertIn("user says not to create nodes", SYSTEM_PROMPT)
        self.assertIn("add a Controller Null", SYSTEM_PROMPT)
        self.assertIn("request to change one existing", REVIEW_SYSTEM_PROMPT)
        self.assertIn("without creating a Controller Null", REVIEW_SYSTEM_PROMPT)


class HdaRequirementLineageTests(unittest.TestCase):
    def test_hda_requirement_normalizes_controller_null_and_defaults_false(self):
        defaults = RequirementSelection()
        normalized = RequirementSelection(controller_null=True, create_hda=True)

        self.assertFalse(defaults.create_hda)
        self.assertTrue(normalized.create_hda)
        self.assertFalse(normalized.controller_null)

    def test_hda_environment_is_frozen_for_repaired_proposal(self):
        lifecycle = CheckLifecycle()
        requirements = RequirementSelection(create_hda=True)
        environment = HdaEnvironment(default_file_extension="hdanc")
        lifecycle.record_generated_patch(
            [],
            GeneratedPatchContext("/obj/geo1"),
            original_context="Houdini network context",
            original_request="Create a procedural table HDA.",
            original_requirements=requirements,
            original_hda_environment=environment,
        )

        lifecycle.record_repaired_patch([])

        self.assertEqual(lifecycle.original_requirements, requirements)
        self.assertEqual(lifecycle.original_hda_environment, environment)

    def test_hda_lineage_requires_extension_metadata(self):
        lifecycle = CheckLifecycle()

        with self.assertRaisesRegex(ValueError, "extension metadata"):
            lifecycle.record_generated_patch(
                [],
                GeneratedPatchContext("/obj/geo1"),
                original_context="Houdini network context",
                original_request="Create a procedural table HDA.",
                original_requirements=RequirementSelection(create_hda=True),
            )


if __name__ == "__main__":
    unittest.main()
