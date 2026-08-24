import unittest

from pydantic import ValidationError

from houdini_local_agent.models import (
    AgentResponse,
    IntentReviewResponse,
    validate_local_semantics,
)
from houdini_local_agent.service import _operations_to_json


class ModelValidationTests(unittest.TestCase):
    def test_patch_models_forbid_unknown_fields(self):
        with self.assertRaises(ValidationError):
            AgentResponse.model_validate(
                {
                    "message": "Create a box.",
                    "patch": [
                        {
                            "action": "create_node",
                            "id": "box",
                            "node_type_name": "box",
                            "unexpected": True,
                        }
                    ],
                }
            )

    def test_created_node_references_can_follow_the_create_operation(self):
        result = AgentResponse.model_validate(
            {
                "message": "Insert a transform.",
                "patch": [
                    {
                        "action": "create_node",
                        "id": "scale_body",
                        "node_type_name": "xform",
                        "name": "SCALE_BODY",
                    },
                    {
                        "action": "set_parameter",
                        "node": {"ref": "scale_body"},
                        "parameter": "scale",
                        "value": 0.75,
                    },
                ],
            }
        )

        self.assertEqual(validate_local_semantics(result), [])

    def test_forward_created_node_reference_is_reported(self):
        result = AgentResponse.model_validate(
            {
                "message": "Create and configure a transform.",
                "patch": [
                    {
                        "action": "set_parameter",
                        "node": {"ref": "scale_body"},
                        "parameter": "scale",
                        "value": 0.75,
                    },
                    {
                        "action": "create_node",
                        "id": "scale_body",
                        "node_type_name": "xform",
                    },
                ],
            }
        )

        self.assertEqual(
            validate_local_semantics(result),
            ["Operation 0: unknown or forward ref 'scale_body'"],
        )

    def test_creation_precedes_every_symbolic_connection_use(self):
        invalid = AgentResponse.model_validate(
            {
                "message": "Create a simple chain.",
                "patch": [
                    {"action": "create_node", "id": "body", "node_type_name": "box"},
                    {
                        "action": "connect_nodes",
                        "source": {"ref": "body"},
                        "target": {"ref": "move_body"},
                        "replace_existing": False,
                    },
                    {"action": "create_node", "id": "move_body", "node_type_name": "xform"},
                ],
            }
        )
        valid = AgentResponse.model_validate(
            {
                "message": "Create a simple chain.",
                "patch": [
                    {"action": "create_node", "id": "body", "node_type_name": "box"},
                    {"action": "create_node", "id": "move_body", "node_type_name": "xform"},
                    {
                        "action": "connect_nodes",
                        "source": {"ref": "body"},
                        "target": {"ref": "move_body"},
                        "replace_existing": False,
                    },
                ],
            }
        )

        self.assertEqual(
            validate_local_semantics(invalid),
            ["Operation 1: unknown or forward ref 'move_body'"],
        )
        self.assertEqual(validate_local_semantics(valid), [])

    def test_network_editor_positions_match_classic_bridge_two_coordinate_contract(self):
        with self.assertRaises(ValidationError):
            AgentResponse.model_validate(
                {
                    "message": "Place the generated node.",
                    "patch": [
                        {"action": "create_node", "id": "body", "node_type_name": "box"},
                        {
                            "action": "set_node_position",
                            "node": {"ref": "body"},
                            "position": [0.0, -2.5, 0.0],
                        },
                    ],
                }
            )

        result = AgentResponse.model_validate(
            {
                "message": "Place the generated node.",
                "patch": [
                    {"action": "create_node", "id": "body", "node_type_name": "box"},
                    {
                        "action": "set_node_position",
                        "node": {"ref": "body"},
                        "position": [0.0, -2.5],
                    },
                ],
            }
        )
        self.assertEqual(validate_local_semantics(result), [])

    def test_controller_spare_parameters_require_interface_installation_before_use(self):
        before_install = AgentResponse.model_validate(
            {
                "message": "Build a controlled box.",
                "patch": [
                    {"action": "create_node", "id": "controller", "node_type_name": "null"},
                    {
                        "action": "set_parameter",
                        "node": {"ref": "controller"},
                        "parameter": "width",
                        "value": 2.0,
                    },
                    {
                        "action": "install_node_parameter_interface",
                        "node": {"ref": "controller"},
                        "templates": [
                            {"type": "float", "name": "width", "label": "Width", "default": 2.0}
                        ],
                    },
                ],
            }
        )
        after_install = AgentResponse.model_validate(
            {
                "message": "Build a controlled box.",
                "patch": [
                    {"action": "create_node", "id": "controller", "node_type_name": "null"},
                    {
                        "action": "install_node_parameter_interface",
                        "node": {"ref": "controller"},
                        "templates": [
                            {"type": "float", "name": "width", "label": "Width", "default": 2.0}
                        ],
                    },
                    {
                        "action": "set_parameter",
                        "node": {"ref": "controller"},
                        "parameter": "width",
                        "value": 2.0,
                    },
                ],
            }
        )

        self.assertIn(
            "must be installed with install_node_parameter_interface before use",
            "\n".join(validate_local_semantics(before_install)),
        )
        self.assertEqual(validate_local_semantics(after_install), [])

    def test_controller_channel_expression_string_requires_set_expression(self):
        result = AgentResponse.model_validate(
            {
                "message": "Build a controlled box.",
                "patch": [
                    {"action": "create_node", "id": "controller", "node_type_name": "null"},
                    {
                        "action": "install_node_parameter_interface",
                        "node": {"ref": "controller"},
                        "templates": [
                            {"type": "float", "name": "width", "label": "Width"}
                        ],
                    },
                    {"action": "create_node", "id": "box", "node_type_name": "box"},
                    {
                        "action": "set_parameter",
                        "node": {"ref": "box"},
                        "parameter": "size",
                        "value": "$ch('../CONTROLLER/width')",
                    },
                ],
            }
        )

        self.assertIn(
            "must use set_expression, not set_parameter",
            "\n".join(validate_local_semantics(result)),
        )

    def test_duplicate_create_ids_are_reported(self):
        result = AgentResponse.model_validate(
            {
                "message": "Create two nodes.",
                "patch": [
                    {
                        "action": "create_node",
                        "id": "duplicate",
                        "node_type_name": "box",
                    },
                    {
                        "action": "create_node",
                        "id": "duplicate",
                        "node_type_name": "null",
                    },
                ],
            }
        )

        self.assertEqual(
            validate_local_semantics(result),
            ["Operation 1: duplicate id 'duplicate'"],
        )

    def test_network_box_operations_match_the_current_classic_bridge_capability(self):
        result = AgentResponse.model_validate(
            {
                "message": "Group the generated structure.",
                "patch": [
                    {
                        "action": "create_node",
                        "id": "table_top",
                        "node_type_name": "box",
                        "name": "TABLE_TOP",
                    },
                    {
                        "action": "create_network_box",
                        "id": "structure_box",
                        "name": "STRUCTURE",
                    },
                    {
                        "action": "add_nodes_to_network_box",
                        "box": {"ref": "structure_box"},
                        "nodes": [{"ref": "table_top"}],
                        "fit": True,
                    },
                ],
            }
        )

        self.assertEqual(validate_local_semantics(result), [])

    def test_optional_bridge_fields_reject_null_and_serialize_by_omission(self):
        with self.assertRaises(ValidationError):
            AgentResponse.model_validate(
                {
                    "message": "Invalid nullable HDA field.",
                    "patch": [
                        {
                            "action": "install_hda_parameter_interface",
                            "node": {"path": "ASSET"},
                            "templates": [
                                {
                                    "type": "float",
                                    "name": "width",
                                    "label": "Width",
                                    "help": None,
                                }
                            ],
                        }
                    ],
                }
            )

        with self.assertRaises(ValidationError):
            AgentResponse.model_validate(
                {
                    "message": "Invalid nullable controller field.",
                    "patch": [
                        {
                            "action": "install_node_parameter_interface",
                            "node": {"path": "CONTROLLER"},
                            "templates": [
                                {
                                    "type": "float",
                                    "name": "width",
                                    "label": "Width",
                                    "min_strict": None,
                                }
                            ],
                        }
                    ],
                }
            )
        with self.assertRaises(ValidationError):
            AgentResponse.model_validate(
                {
                    "message": "Invalid nullable Network Box color.",
                    "patch": [{"action": "create_network_box", "color": None}],
                }
            )
        with self.assertRaises(ValidationError):
            AgentResponse.model_validate(
                {
                    "message": "Invalid non-numeric Network Box color.",
                    "patch": [
                        {
                            "action": "create_network_box",
                            "color": ["0.0", 0.0, 0.0],
                        }
                    ],
                }
            )

        result = AgentResponse.model_validate(
            {
                "message": "Create a black logical box.",
                "patch": [
                    {
                        "action": "create_network_box",
                        "id": "logic",
                        "name": "LOGIC",
                        "color": [0, 0, 0],
                    },
                    {
                        "action": "install_hda_parameter_interface",
                        "node": {"path": "ASSET"},
                        "templates": [
                            {"type": "float", "name": "width", "label": "Width"}
                        ],
                    },
                ],
            }
        )
        serialized = _operations_to_json(result.patch)
        self.assertEqual(serialized[0]["color"], [0.0, 0.0, 0.0])
        template = serialized[1]["templates"][0]
        self.assertNotIn("help", template)
        self.assertNotIn("hidden", template)
        self.assertNotIn("tags", template)

    def test_hda_target_and_construction_order_are_checked_from_planned_metadata(self):
        wrong_target = AgentResponse.model_validate(
            {
                "message": "Bad HDA target.",
                "patch": [
                    {"action": "create_node", "id": "body", "node_type_name": "box"},
                    {
                        "action": "create_hda",
                        "node": {"ref": "body"},
                        "type_name": "table::1.0",
                        "label": "Table",
                        "file_path": "$HIP/hdas/table.hda",
                    },
                ],
            }
        )
        self.assertIn("must be a planned subnet", "\n".join(validate_local_semantics(wrong_target)))

        converted_too_early = AgentResponse.model_validate(
            {
                "message": "Build after conversion.",
                "patch": [
                    {"action": "create_node", "id": "asset", "node_type_name": "subnet"},
                    {
                        "action": "create_hda",
                        "node": {"ref": "asset"},
                        "type_name": "table::1.0",
                        "label": "Table",
                        "file_path": "$HIP/hdas/table.hda",
                    },
                    {
                        "action": "create_node",
                        "id": "top",
                        "node_type_name": "box",
                        "parent": {"ref": "asset"},
                    },
                ],
            }
        )
        self.assertIn("converted before a child node was created", "\n".join(validate_local_semantics(converted_too_early)))

        correctly_ordered = AgentResponse.model_validate(
            {
                "message": "Build before conversion.",
                "patch": [
                    {"action": "create_node", "id": "asset", "node_type_name": "subnet"},
                    {
                        "action": "create_node",
                        "id": "top",
                        "node_type_name": "box",
                        "parent": {"ref": "asset"},
                    },
                    {
                        "action": "create_hda",
                        "node": {"ref": "asset"},
                        "type_name": "table::1.0",
                        "label": "Table",
                        "file_path": "$HIP/hdas/table.hda",
                    },
                    {
                        "action": "install_hda_parameter_interface",
                        "node": {"ref": "asset"},
                        "templates": [],
                    },
                ],
            }
        )
        self.assertEqual(validate_local_semantics(correctly_ordered), [])

    def test_hda_conversion_followed_by_an_internal_expression_is_rejected(self):
        result = AgentResponse.model_validate(
            {
                "message": "Invalid post-conversion expression.",
                "patch": [
                    {"action": "create_node", "id": "asset", "node_type_name": "subnet"},
                    {
                        "action": "create_node",
                        "id": "top",
                        "node_type_name": "box",
                        "parent": {"ref": "asset"},
                    },
                    {
                        "action": "create_hda",
                        "node": {"ref": "asset"},
                        "type_name": "table::1.0",
                        "label": "Table",
                        "file_path": "$HIP/hdas/table.hdanc",
                    },
                    {
                        "action": "set_expression",
                        "node": {"ref": "top"},
                        "parameter": "height",
                        "expression": "ch('../height')",
                    },
                ],
            }
        )
        self.assertIn(
            "converted before an internal node was modified",
            "\n".join(validate_local_semantics(result)),
        )

    def test_hda_interface_and_network_box_container_relationships_are_checked(self):
        bad_interface = AgentResponse.model_validate(
            {
                "message": "Interface before conversion.",
                "patch": [
                    {"action": "create_node", "id": "asset", "node_type_name": "subnet"},
                    {
                        "action": "install_hda_parameter_interface",
                        "node": {"ref": "asset"},
                        "templates": [],
                    },
                ],
            }
        )
        self.assertIn("must follow create_hda on that same asset", "\n".join(validate_local_semantics(bad_interface)))

        mismatched_interface = AgentResponse.model_validate(
            {
                "message": "Interface targets another generated subnet.",
                "patch": [
                    {"action": "create_node", "id": "asset_a", "node_type_name": "subnet"},
                    {"action": "create_node", "id": "asset_b", "node_type_name": "subnet"},
                    {
                        "action": "create_hda",
                        "node": {"ref": "asset_a"},
                        "type_name": "a::1.0",
                        "label": "A",
                        "file_path": "$HIP/hdas/a.hda",
                    },
                    {
                        "action": "install_hda_parameter_interface",
                        "node": {"ref": "asset_b"},
                        "templates": [],
                    },
                ],
            }
        )
        self.assertIn("asset_b", "\n".join(validate_local_semantics(mismatched_interface)))

        mismatched_box = AgentResponse.model_validate(
            {
                "message": "Outer box contains inner node.",
                "patch": [
                    {"action": "create_node", "id": "asset", "node_type_name": "subnet"},
                    {"action": "create_network_box", "id": "outer_box", "name": "OUTER"},
                    {
                        "action": "create_node",
                        "id": "internal_top",
                        "node_type_name": "box",
                        "parent": {"ref": "asset"},
                    },
                    {
                        "action": "add_nodes_to_network_box",
                        "box": {"ref": "outer_box"},
                        "nodes": [{"ref": "internal_top"}],
                    },
                ],
            }
        )
        self.assertIn("not Network Box 'outer_box' container", "\n".join(validate_local_semantics(mismatched_box)))

        valid_internal_box = AgentResponse.model_validate(
            {
                "message": "Internal box contains internal node.",
                "patch": [
                    {"action": "create_node", "id": "asset", "node_type_name": "subnet"},
                    {
                        "action": "create_node",
                        "id": "internal_top",
                        "node_type_name": "box",
                        "parent": {"ref": "asset"},
                    },
                    {
                        "action": "create_network_box",
                        "id": "internal_box",
                        "name": "INTERNAL",
                        "parent": {"ref": "asset"},
                        "color": [0.0, 0.0, 0.0],
                    },
                    {
                        "action": "add_nodes_to_network_box",
                        "box": {"ref": "internal_box"},
                        "nodes": [{"ref": "internal_top"}],
                    },
                ],
            }
        )
        self.assertEqual(validate_local_semantics(valid_internal_box), [])

    def test_intent_review_accepts_a_valid_pass(self):
        response = IntentReviewResponse.model_validate(
            {
                "passed": True,
                "summary": "The PATCH satisfies the explicit request.",
                "issues": [],
            }
        )

        self.assertTrue(response.passed)
        self.assertEqual(response.issues, [])

    def test_intent_review_accepts_concrete_issues(self):
        response = IntentReviewResponse.model_validate(
            {
                "passed": False,
                "summary": "The requested layout operation is missing.",
                "issues": [
                    {
                        "category": "missing_requirement",
                        "message": "SCALE_BODY has no Network Editor position.",
                    }
                ],
            }
        )

        self.assertFalse(response.passed)
        self.assertEqual(response.issues[0].category, "missing_requirement")

    def test_intent_review_rejects_inconsistent_or_malformed_responses(self):
        with self.assertRaises(ValidationError):
            IntentReviewResponse.model_validate(
                {
                    "passed": True,
                    "summary": "Looks good.",
                    "issues": [
                        {
                            "category": "missing_requirement",
                            "message": "This cannot accompany a pass.",
                        }
                    ],
                }
            )
        with self.assertRaises(ValidationError):
            IntentReviewResponse.model_validate(
                {
                    "passed": False,
                    "summary": "Problems found.",
                    "issues": [],
                }
            )
        with self.assertRaises(ValidationError):
            IntentReviewResponse.model_validate(
                {
                    "passed": False,
                    "summary": "Problems found.",
                    "issues": [{"category": "unsupported", "message": "Nope."}],
                }
            )


if __name__ == "__main__":
    unittest.main()
