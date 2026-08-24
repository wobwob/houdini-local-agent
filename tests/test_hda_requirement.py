import unittest
from unittest.mock import patch

from pydantic import ValidationError

from houdini_local_agent.models import AgentResponse, IntentReviewResponse, ModelingRequirements, validate_local_semantics
from houdini_local_agent.prompts import REVIEW_SYSTEM_PROMPT
from houdini_local_agent.service import GenerateRequest, RepairRequest, ReviewRequest, generate, repair, review


HDA_REQUIREMENTS = {
    "controller_null": False,
    "comments": False,
    "cleanup": False,
    "network_boxes": False,
    "object_merges": False,
    "create_hda": True,
}
HDA_ENVIRONMENT = {"default_file_extension": "hdanc"}


def hda_patch_result() -> AgentResponse:
    return AgentResponse.model_validate(
        {
            "message": "Created a procedural table asset.",
            "patch": [
                {
                    "action": "create_node",
                    "id": "asset",
                    "node_type_name": "subnet",
                    "name": "PROCEDURAL_TABLE",
                },
                {
                    "action": "create_hda",
                    "node": {"ref": "asset"},
                    "type_name": "procedural_table::1.0",
                    "label": "Procedural Table",
                    "file_path": "$HIP/hdas/procedural_table.hdanc",
                    "min_inputs": 0,
                    "max_inputs": 1,
                },
                {
                    "action": "install_hda_parameter_interface",
                    "node": {"ref": "asset"},
                    "mode": "replace",
                    "templates": [
                        {"type": "float", "name": "width", "label": "Width", "default": 1.0}
                    ],
                },
            ],
        }
    )


class HdaPatchSchemaTests(unittest.TestCase):
    def test_hda_actions_match_classic_bridge_fields_and_same_patch_ref(self):
        result = hda_patch_result()
        create_hda = result.patch[1].model_dump(mode="json")
        install_interface = result.patch[2].model_dump(mode="json")

        self.assertEqual(
            set(create_hda),
            {"action", "node", "type_name", "label", "file_path", "min_inputs", "max_inputs"},
        )
        self.assertEqual(create_hda["node"], {"ref": "asset"})
        self.assertEqual(
            set(install_interface), {"action", "node", "templates", "mode"}
        )
        self.assertEqual(install_interface["mode"], "replace")
        self.assertEqual(validate_local_semantics(result), [])

    def test_no_invented_hda_action_is_accepted(self):
        with self.assertRaises(ValidationError):
            AgentResponse.model_validate(
                {
                    "message": "No unsupported action.",
                    "patch": [{"action": "create_digital_asset", "node": {"path": "ASSET"}}],
                }
            )

    def test_hda_interface_rejects_non_classic_template_fields(self):
        with self.assertRaises(ValidationError):
            AgentResponse.model_validate(
                {
                    "message": "Bad template.",
                    "patch": [
                        {
                            "action": "install_hda_parameter_interface",
                            "node": {"path": "ASSET"},
                            "mode": "replace",
                            "templates": [
                                {
                                    "type": "float",
                                    "name": "width",
                                    "label": "Width",
                                    "default_value": 1.0,
                                }
                            ],
                        }
                    ],
                }
            )

    def test_hda_actions_reject_network_box_refs_as_node_targets(self):
        result = AgentResponse.model_validate(
            {
                "message": "Incorrectly target a box as an HDA.",
                "patch": [
                    {
                        "action": "create_network_box",
                        "id": "asset_box",
                        "name": "ASSET",
                    },
                    {
                        "action": "create_hda",
                        "node": {"ref": "asset_box"},
                        "type_name": "asset::1.0",
                        "label": "Asset",
                        "file_path": "$HIP/hdas/asset.hdanc",
                        "min_inputs": 0,
                        "max_inputs": 1,
                    },
                    {
                        "action": "install_hda_parameter_interface",
                        "node": {"ref": "asset_box"},
                        "mode": "replace",
                        "templates": [],
                    },
                ],
            }
        )

        self.assertEqual(
            validate_local_semantics(result),
            [
                "Operation 1: ref 'asset_box' is not a node",
                "Operation 2: ref 'asset_box' is not a node",
            ],
        )

    def test_bad_box_asset_fixture_and_subnet_replacement_preserve_ref_kinds(self):
        bad_result = AgentResponse.model_validate(
            {
                "message": "A Network Box was confused with an HDA node.",
                "patch": [
                    {"action": "create_node", "id": "table_gen", "node_type_name": "box"},
                    {"action": "create_network_box", "id": "box_table_logic"},
                    {
                        "action": "create_hda",
                        "node": {"ref": "box_table_logic"},
                        "type_name": "procedural_table::1.0",
                        "label": "Procedural Table",
                        "file_path": "$HIP/hdas/procedural_table.hdanc",
                        "min_inputs": 0,
                        "max_inputs": 1,
                    },
                ],
            }
        )
        repaired_result = AgentResponse.model_validate(
            {
                "message": "The asset is a subnet and the box is organizational only.",
                "patch": [
                    {
                        "action": "create_node",
                        "id": "asset",
                        "node_type_name": "subnet",
                    },
                    {
                        "action": "create_node",
                        "id": "table_gen",
                        "node_type_name": "box",
                        "parent": {"ref": "asset"},
                    },
                    {
                        "action": "create_network_box",
                        "id": "box_table_logic",
                        "parent": {"ref": "asset"},
                    },
                    {
                        "action": "add_nodes_to_network_box",
                        "box": {"ref": "box_table_logic"},
                        "nodes": [{"ref": "table_gen"}],
                        "fit": True,
                    },
                    {
                        "action": "create_hda",
                        "node": {"ref": "asset"},
                        "type_name": "procedural_table::1.0",
                        "label": "Procedural Table",
                        "file_path": "$HIP/hdas/procedural_table.hdanc",
                        "min_inputs": 0,
                        "max_inputs": 1,
                    },
                    {
                        "action": "install_hda_parameter_interface",
                        "node": {"ref": "asset"},
                        "mode": "replace",
                        "templates": [],
                    },
                ],
            }
        )

        self.assertEqual(
            validate_local_semantics(bad_result),
            ["Operation 2: ref 'box_table_logic' is not a node"],
        )
        self.assertEqual(validate_local_semantics(repaired_result), [])


class HdaTransportTests(unittest.TestCase):
    def test_service_rejects_conflicting_hda_controller_and_missing_environment(self):
        with self.assertRaises(ValidationError):
            ModelingRequirements(controller_null=True, create_hda=True)
        with self.assertRaises(ValidationError):
            GenerateRequest(
                context="Empty SOP network",
                request="Create an asset.",
                requirements=HDA_REQUIREMENTS,
            )

    def test_generate_serializes_hda_requirement_and_authoritative_extension(self):
        request = GenerateRequest(
            context="Empty SOP network",
            request="Create a procedural table HDA with a Width control.",
            requirements=HDA_REQUIREMENTS,
            hda_environment=HDA_ENVIRONMENT,
        )
        with patch("houdini_local_agent.service.generate_patch", return_value=hda_patch_result()) as mocked:
            response = generate(request)

        prompt = mocked.call_args.kwargs["user_prompt"]
        self.assertFalse(response.semantic_errors)
        self.assertIn('"create_hda": true', prompt)
        self.assertIn('"default_file_extension": "hdanc"', prompt)
        self.assertIn("install_hda_parameter_interface", prompt)
        self.assertIn("set_expression", prompt)
        self.assertIn("Network Boxes are optional organization only", prompt)
        self.assertIn("add_nodes_to_network_box.box", prompt)

    def test_all_repair_sources_keep_the_frozen_extension(self):
        for feedback in (
            {
                "source": "local_semantic_validation",
                "errors": ["Operation 2: ref 'asset_box' is not a node"],
            },
            {"source": "bridge_check", "check_error": "Library already exists."},
            {
                "source": "intent_review",
                "houdini_check_passed": True,
                "intent_review": {
                    "passed": False,
                    "summary": "Width is not exposed.",
                    "issues": [
                        {"category": "missing_requirement", "message": "Install Width."}
                    ],
                },
            },
        ):
            request = RepairRequest(
                context="Empty SOP network",
                request="Create a procedural table HDA with a Width control.",
                requirements=HDA_REQUIREMENTS,
                hda_environment=HDA_ENVIRONMENT,
                patch=[],
                feedback=feedback,
            )
            with patch(
                "houdini_local_agent.service.generate_patch",
                return_value=hda_patch_result(),
            ) as generated_patch, patch(
                "houdini_local_agent.service.generate_structured_response",
                return_value=hda_patch_result(),
            ) as generated_structured_response:
                repair(request)
            mocked = (
                generated_structured_response
                if feedback["source"] == "bridge_check"
                else generated_patch
            )
            prompt = mocked.call_args.kwargs["user_prompt"]
            self.assertIn('"create_hda": true', prompt)
            self.assertIn('"default_file_extension": "hdanc"', prompt)

    def test_review_keeps_the_frozen_extension_and_can_return_hda_issue(self):
        review_result = IntentReviewResponse.model_validate(
            {
                "passed": False,
                "summary": "The HDA conversion is missing.",
                "issues": [
                    {
                        "category": "missing_requirement",
                        "message": "Add create_hda and an exposed Width control.",
                    }
                ],
            }
        )
        request = ReviewRequest(
            context="Empty SOP network",
            request="Create a procedural table HDA with a Width control.",
            requirements=HDA_REQUIREMENTS,
            hda_environment=HDA_ENVIRONMENT,
            patch=[],
            houdini_check_passed=True,
        )
        with patch(
            "houdini_local_agent.service.generate_structured_response",
            return_value=review_result,
        ) as mocked:
            response = review(request)

        prompt = mocked.call_args.kwargs["user_prompt"]
        self.assertFalse(response.result.passed)
        self.assertIn('"default_file_extension": "hdanc"', prompt)
        self.assertIn("HDA architecture", REVIEW_SYSTEM_PROMPT)
        self.assertIn("parameter-only internal Controller", REVIEW_SYSTEM_PROMPT)
        self.assertIn("meaningful explicitly requested controls", REVIEW_SYSTEM_PROMPT)
        self.assertIn("not an\nexpression link", REVIEW_SYSTEM_PROMPT)
        self.assertIn("targets a Network Box", REVIEW_SYSTEM_PROMPT)
        self.assertIn("different nodes for conversion", REVIEW_SYSTEM_PROMPT)
        self.assertIn("geometry outside the asset", REVIEW_SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()
