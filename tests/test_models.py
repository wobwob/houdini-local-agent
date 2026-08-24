import unittest

from pydantic import ValidationError

from houdini_local_agent.models import (
    AgentResponse,
    IntentReviewResponse,
    ProposalScope,
    validate_local_semantics,
)
from houdini_local_agent.service import _operations_to_json


class ModelValidationTests(unittest.TestCase):
    CURRENT_SOP_SCOPE = ProposalScope(
        context_mode="current_network",
        root_path="/obj/geo1",
        root_category="Sop",
    )

    @staticmethod
    def _controller_expression_result(
        *,
        controller_name: str | None,
        expression_target: str,
        channel_function: str = "ch",
        install_before_expression: bool = True,
        connect_controller: bool = False,
    ) -> AgentResponse:
        controller = {
            "action": "create_node",
            "id": "controller",
            "node_type_name": "null",
        }
        if controller_name is not None:
            controller["name"] = controller_name
        install_controls = {
            "action": "install_node_parameter_interface",
            "node": {"ref": "controller"},
            "templates": [
                {"type": "float", "name": "width", "label": "Width", "default": 1.0}
            ],
        }
        patch = [controller]
        if install_before_expression:
            patch.append(install_controls)
        patch.extend(
            [
                {"action": "create_node", "id": "box", "node_type_name": "box"},
                {
                    "action": "set_expression",
                    "node": {"ref": "box"},
                    "parameter": "sizex",
                    "expression": '%s("../%s/width")'
                    % (channel_function, expression_target),
                },
            ]
        )
        if not install_before_expression:
            patch.append(install_controls)
        if connect_controller:
            patch.append(
                {
                    "action": "connect_nodes",
                    "source": {"ref": "controller"},
                    "target": {"ref": "box"},
                    "replace_existing": False,
                }
            )
        return AgentResponse.model_validate({"message": "Build a controlled box.", "patch": patch})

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

    def test_current_network_sop_scope_allows_direct_sop_box_creation(self):
        result = AgentResponse.model_validate(
            {
                "message": "Create the requested cube.",
                "patch": [
                    {"action": "create_node", "id": "cube", "node_type_name": "box"}
                ],
            }
        )

        self.assertEqual(
            validate_local_semantics(result, proposal_scope=self.CURRENT_SOP_SCOPE), []
        )

    def test_current_network_sop_scope_rejects_object_geometry_container(self):
        result = AgentResponse.model_validate(
            {
                "message": "Create geometry.",
                "patch": [
                    {"action": "create_node", "id": "geo", "node_type_name": "geo"}
                ],
            }
        )

        errors = validate_local_semantics(result, proposal_scope=self.CURRENT_SOP_SCOPE)

        self.assertEqual(len(errors), 1)
        self.assertIn("Object-category container 'geo'", errors[0])
        self.assertIn("/obj/geo1", errors[0])

    def test_current_network_sop_scope_rejects_parent_path_that_escapes_root(self):
        for parent_path in ("/obj/other_geometry", "../sibling_sop"):
            result = AgentResponse.model_validate(
                {
                    "message": "Create the requested cube.",
                    "patch": [
                        {
                            "action": "create_node",
                            "id": "cube",
                            "node_type_name": "box",
                            "parent": {"path": parent_path},
                        }
                    ],
                }
            )

            errors = validate_local_semantics(result, proposal_scope=self.CURRENT_SOP_SCOPE)

            self.assertEqual(len(errors), 1)
            self.assertIn("resolves outside frozen Current Network SOP scope", errors[0])
            self.assertIn(repr(parent_path), errors[0])

    def test_current_network_sop_scope_accepts_relative_parent_below_root(self):
        result = AgentResponse.model_validate(
            {
                "message": "Create a box in the existing subnet.",
                "patch": [
                    {
                        "action": "create_node",
                        "id": "cube",
                        "node_type_name": "box",
                        "parent": {"path": "existing_subnet"},
                    }
                ],
            }
        )

        self.assertEqual(
            validate_local_semantics(result, proposal_scope=self.CURRENT_SOP_SCOPE), []
        )

    def test_selected_upstream_scope_does_not_apply_current_network_sop_guard(self):
        result = AgentResponse.model_validate(
            {
                "message": "Edit the selected network.",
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
        selected_scope = ProposalScope(
            context_mode="selected_upstream",
            root_path="/obj/geo1",
            root_category="Sop",
        )

        self.assertEqual(validate_local_semantics(result, proposal_scope=selected_scope), [])

    def test_expression_language_matches_classic_bridge_contract(self):
        result = AgentResponse.model_validate(
            {
                "message": "Drive the box width.",
                "patch": [
                    {"action": "create_node", "id": "box", "node_type_name": "box"},
                    {
                        "action": "set_expression",
                        "node": {"ref": "box"},
                        "parameter": "sizex",
                        "expression": 'ch("../width")',
                    },
                    {
                        "action": "set_expression",
                        "node": {"ref": "box"},
                        "parameter": "sizey",
                        "expression": "1 + 1",
                        "language": "Hscript",
                    },
                    {
                        "action": "set_expression",
                        "node": {"ref": "box"},
                        "parameter": "sizez",
                        "expression": "2 + 2",
                        "language": "Python",
                    },
                ],
            }
        )

        self.assertIsNone(result.patch[1].language)
        self.assertEqual(result.patch[2].language, "hscript")
        self.assertEqual(result.patch[3].language, "python")
        self.assertEqual(validate_local_semantics(result), [])

        with self.assertRaises(ValidationError):
            AgentResponse.model_validate(
                {
                    "message": "Invalid expression language.",
                    "patch": [
                        {"action": "create_node", "id": "box", "node_type_name": "box"},
                        {
                            "action": "set_expression",
                            "node": {"ref": "box"},
                            "parameter": "sizex",
                            "expression": 'ch("../width")',
                            "language": "houdini_expressions",
                        },
                    ],
                }
            )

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
                    {
                        "action": "create_node",
                        "id": "body",
                        "name": "BODY",
                        "node_type_name": "box",
                    },
                    {
                        "action": "connect_nodes",
                        "source": {"ref": "body"},
                        "target": {"ref": "move_body"},
                        "replace_existing": False,
                    },
                    {
                        "action": "create_node",
                        "id": "move_body",
                        "name": "MOVE_BODY",
                        "node_type_name": "xform",
                    },
                ],
            }
        )
        valid = AgentResponse.model_validate(
            {
                "message": "Create a simple chain.",
                "patch": [
                    {
                        "action": "create_node",
                        "id": "body",
                        "name": "BODY",
                        "node_type_name": "box",
                    },
                    {
                        "action": "create_node",
                        "id": "move_body",
                        "name": "MOVE_BODY",
                        "node_type_name": "xform",
                    },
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

    def test_new_procedural_network_requires_meaningful_explicit_node_and_box_names(self):
        invalid = AgentResponse.model_validate(
            {
                "message": "Build a controlled box network.",
                "patch": [
                    {
                        "action": "create_node",
                        "id": "controller",
                        "name": "Controller",
                        "node_type_name": "null",
                    },
                    {
                        "action": "create_node",
                        "id": "box",
                        "name": "box1",
                        "node_type_name": "box",
                    },
                    {"action": "create_node", "id": "out", "node_type_name": "null"},
                    {
                        "action": "connect_nodes",
                        "source": {"ref": "box"},
                        "target": {"ref": "out"},
                        "replace_existing": False,
                    },
                    {"action": "create_network_box", "id": "geometry_box"},
                ],
            }
        )

        errors = "\n".join(validate_local_semantics(invalid))

        self.assertIn("name 'box1' resembles a Houdini auto-generated name", errors)
        self.assertIn("create_node 'out' must provide an explicit meaningful name", errors)

        valid = AgentResponse.model_validate(
            {
                "message": "Build a controlled box network.",
                "patch": [
                    {
                        "action": "create_node",
                        "id": "controller",
                        "name": "CONTROLS",
                        "node_type_name": "null",
                    },
                    {
                        "action": "create_node",
                        "id": "body",
                        "name": "BODY",
                        "node_type_name": "box",
                    },
                    {
                        "action": "create_node",
                        "id": "out_body",
                        "name": "OUT_BODY",
                        "node_type_name": "null",
                    },
                    {
                        "action": "connect_nodes",
                        "source": {"ref": "body"},
                        "target": {"ref": "out_body"},
                        "replace_existing": False,
                    },
                    {
                        "action": "create_network_box",
                        "id": "geometry_box",
                        "name": "BOX_GEOMETRY",
                        "color": [0.0, 0.0, 0.0],
                    },
                ],
            }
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
                    {
                        "action": "create_node",
                        "id": "controller",
                        "name": "CONTROLLER",
                        "node_type_name": "null",
                    },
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
                    {
                        "action": "create_node",
                        "id": "controller",
                        "name": "CONTROLLER",
                        "node_type_name": "null",
                    },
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
                    {
                        "action": "create_node",
                        "id": "controller",
                        "name": "CONTROLLER",
                        "node_type_name": "null",
                    },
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

    def test_planned_controller_expression_uses_its_explicit_actual_name(self):
        result = self._controller_expression_result(
            controller_name="CONTROLLER", expression_target="CONTROLLER"
        )

        self.assertEqual(validate_local_semantics(result), [])

    def test_controller_expression_rejects_missing_planned_name_before_bridge_check(self):
        result = self._controller_expression_result(
            controller_name=None, expression_target="CONTROLLER"
        )

        errors = "\n".join(validate_local_semantics(result))
        self.assertIn("has no explicit create_node.name", errors)
        self.assertIn("PATCH ids are not Houdini node names", errors)

    def test_controller_expression_rejects_a_different_planned_name(self):
        result = self._controller_expression_result(
            controller_name="CTRL", expression_target="CONTROLLER"
        )

        self.assertIn(
            "actual create_node.name is 'CTRL'", "\n".join(validate_local_semantics(result))
        )

    def test_controller_expression_accepts_a_consistent_nonliteral_name(self):
        result = self._controller_expression_result(
            controller_name="CTRL", expression_target="CTRL"
        )

        self.assertEqual(validate_local_semantics(result), [])

    def test_simple_chf_and_chi_controller_paths_follow_the_same_name_contract(self):
        for channel_function in ("chf", "chi"):
            result = self._controller_expression_result(
                controller_name="CTRL",
                expression_target="CTRL",
                channel_function=channel_function,
            )

            self.assertEqual(validate_local_semantics(result), [])

    def test_patch_id_is_not_accepted_as_the_houdini_expression_path(self):
        result = self._controller_expression_result(
            controller_name="BOX_CONTROLS", expression_target="controller"
        )

        self.assertIn(
            "actual create_node.name is 'BOX_CONTROLS'",
            "\n".join(validate_local_semantics(result)),
        )

    def test_relative_expression_to_an_existing_scene_node_is_not_rejected(self):
        result = self._controller_expression_result(
            controller_name="CTRL", expression_target="EXISTING_CONTROLS"
        )

        self.assertEqual(validate_local_semantics(result), [])

    def test_controller_null_is_wire_free_and_controls_precede_expression_use(self):
        valid = self._controller_expression_result(
            controller_name="CTRL", expression_target="CTRL"
        )
        wired = self._controller_expression_result(
            controller_name="CTRL", expression_target="CTRL", connect_controller=True
        )
        late_install = self._controller_expression_result(
            controller_name="CTRL",
            expression_target="CTRL",
            install_before_expression=False,
        )

        self.assertEqual(validate_local_semantics(valid), [])
        self.assertIn("must remain wire-free", "\n".join(validate_local_semantics(wired)))
        self.assertIn(
            "must be installed with install_node_parameter_interface before its channel expression is used",
            "\n".join(validate_local_semantics(late_install)),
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

    def test_network_box_name_matches_the_classic_bridge_contract(self):
        for invalid_name in ("", "   ", "Box Network", "BOX/GEOMETRY", "BOX@GEOMETRY"):
            with self.assertRaises(ValidationError):
                AgentResponse.model_validate(
                    {
                        "message": "Create a Network Box.",
                        "patch": [
                            {
                                "action": "create_network_box",
                                "id": "geometry_box",
                                "name": invalid_name,
                            }
                        ],
                    }
                )

        for valid_name in ("BOX_GEOMETRY", "Box_Network", "BOX.network-2"):
            result = AgentResponse.model_validate(
                {
                    "message": "Create a Network Box.",
                    "patch": [
                        {
                            "action": "create_network_box",
                            "id": "geometry_box",
                            "name": valid_name,
                            "comment": "Geometry",
                        }
                    ],
                }
            )
            self.assertEqual(result.patch[0].name, valid_name)
            self.assertEqual(result.patch[0].comment, "Geometry")

        unnamed = AgentResponse.model_validate(
            {
                "message": "Create a Network Box.",
                "patch": [{"action": "create_network_box", "id": "geometry_box"}],
            }
        )

        self.assertIsNone(unnamed.patch[0].name)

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
