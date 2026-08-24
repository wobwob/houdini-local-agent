import unittest
from pathlib import Path

from houdini_local_agent.bridge_check import GeneratedPatchContext
from houdini_local_agent.check_state import CheckLifecycle
from houdini_local_agent.requirements import HdaEnvironment, RequirementSelection
from houdini_local_agent.service import GenerateRequest


PANEL_PATH = Path(__file__).parents[1] / "src" / "houdini_local_agent" / "panel.py"
CONTEXT_EXPORT_PATH = Path(__file__).parents[1] / "src" / "houdini_local_agent" / "context_export.py"


EMPTY_CURRENT_NETWORK_CONTEXT = """Houdini network context

Current network: /obj/LOCAL_AGENT

Current Network Summary
Current SOP container: /obj/LOCAL_AGENT
Network type: SOP
Nodes: 0
Display node: none
Render node: none
The current SOP network is empty."""


class ContextModePanelSourceTests(unittest.TestCase):
    def test_compact_selector_keeps_both_explicit_modes_and_selected_default(self):
        source = PANEL_PATH.read_text(encoding="utf-8")

        self.assertIn('self.context_mode.addItem("Current Network"', source)
        self.assertIn('self.context_mode.addItem("Selected + Upstream"', source)
        self.assertIn("self.context_mode.setCurrentIndex(1)", source)
        self.assertIn("_CURRENT_NETWORK_TOOLTIP", source)
        self.assertIn("_SELECTED_UPSTREAM_TOOLTIP", source)

    def test_generation_dispatches_by_mode_without_creating_or_selecting_nodes(self):
        source = PANEL_PATH.read_text(encoding="utf-8")
        context_source = CONTEXT_EXPORT_PATH.read_text(encoding="utf-8")

        self.assertIn("context = self._capture_generation_context(context_mode)", source)
        self.assertIn('"proposal_scope": proposal_scope', source)
        self.assertIn('"root_category": generated_context.network_category', source)
        self.assertIn("return self._capture_current_network_context()", source)
        self.assertIn("inspect_current_network", source)
        self.assertNotIn("createNode(", context_source)
        self.assertNotIn("setSelected(", context_source)


class EmptyNetworkLineageTests(unittest.TestCase):
    def test_empty_current_network_context_is_frozen_for_hda_generation_and_repair(self):
        requirements = RequirementSelection(create_hda=True)
        environment = HdaEnvironment(default_file_extension="hdanc")
        request = GenerateRequest(
            context=EMPTY_CURRENT_NETWORK_CONTEXT,
            request="Create a procedural table HDA.",
            requirements=requirements.to_dict(),
            hda_environment=environment.to_dict(),
        )
        lifecycle = CheckLifecycle()
        lifecycle.record_generated_patch(
            [],
            GeneratedPatchContext("/obj/LOCAL_AGENT"),
            original_context=request.context,
            original_context_mode="current_network",
            original_proposal_scope={
                "context_mode": "current_network",
                "root_path": "/obj/LOCAL_AGENT",
                "root_category": "Sop",
            },
            original_request=request.request,
            original_requirements=requirements,
            original_hda_environment=environment,
        )

        lifecycle.record_repaired_patch([])

        self.assertEqual(lifecycle.generated_context.network_path, "/obj/LOCAL_AGENT")
        self.assertEqual(lifecycle.original_context, EMPTY_CURRENT_NETWORK_CONTEXT)
        self.assertEqual(lifecycle.original_context_mode, "current_network")
        self.assertEqual(
            lifecycle.original_proposal_scope,
            {
                "context_mode": "current_network",
                "root_path": "/obj/LOCAL_AGENT",
                "root_category": "Sop",
            },
        )
        self.assertTrue(lifecycle.original_requirements.create_hda)
        self.assertEqual(
            lifecycle.original_hda_environment.default_file_extension, "hdanc"
        )


if __name__ == "__main__":
    unittest.main()
