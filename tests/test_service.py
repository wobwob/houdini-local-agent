import unittest
from unittest.mock import patch

from pydantic import ValidationError

from houdini_local_agent.models import AgentResponse, IntentReviewResponse
from houdini_local_agent.ollama import (
    DIRECT_BRIDGE_REPAIR_OUTPUT_TOKEN_LIMIT,
    DIRECT_BRIDGE_REPAIR_RETRY_OUTPUT_TOKEN_LIMIT,
    OllamaOutputTruncatedError,
    OllamaTimeoutError,
)
from houdini_local_agent.prompts import (
    INTENT_REPAIR_SYSTEM_PROMPT,
    MODELING_REQUIREMENTS_PROMPT,
    REVIEW_SYSTEM_PROMPT,
    REPAIR_SYSTEM_PROMPT,
    SEMANTIC_REPAIR_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
)
from houdini_local_agent.service import (
    GenerateRequest,
    RepairRequest,
    ReviewRequest,
    generate,
    repair,
    review,
)


class RepairServiceTests(unittest.TestCase):
    def test_semantic_repair_prompt_requires_creation_before_use_and_real_box_refs(self):
        self.assertIn("Reorder\n  operations rather than repeating a forward ref", SEMANTIC_REPAIR_SYSTEM_PROMPT)
        self.assertIn("Do not reuse a node ref as the box", SEMANTIC_REPAIR_SYSTEM_PROMPT)

    def test_controller_requirement_prompt_uses_node_parameter_interface_and_expressions(self):
        self.assertIn("install_node_parameter_interface", MODELING_REQUIREMENTS_PROMPT)
        self.assertIn("set_expression", MODELING_REQUIREMENTS_PROMPT)

    def test_controller_expression_prompts_distinguish_patch_ids_from_houdini_names(self):
        for prompt in (
            SYSTEM_PROMPT,
            SEMANTIC_REPAIR_SYSTEM_PROMPT,
            REPAIR_SYSTEM_PROMPT,
            INTENT_REPAIR_SYSTEM_PROMPT,
        ):
            self.assertIn("not a Houdini node name", prompt)
            self.assertIn("create_node.name", prompt)
            self.assertIn("wire-free", prompt)
        self.assertIn("meaningful create_node.name", REVIEW_SYSTEM_PROMPT)
        self.assertIn("broken controller", REVIEW_SYSTEM_PROMPT)

    def test_direct_bridge_repair_prompt_is_compact_and_preserves_unrelated_work(self):
        self.assertIn("Preserve every operation unrelated", REPAIR_SYSTEM_PROMPT)
        self.assertIn("Change\n  only what is necessary", REPAIR_SYSTEM_PROMPT)
        self.assertIn("no explanation, repair narrative, or extra prose", REPAIR_SYSTEM_PROMPT)

    def test_new_network_layout_guidance_uses_dedicated_position_operations(self):
        self.assertIn("set_node_position", SYSTEM_PROMPT)
        self.assertIn("vertical", SYSTEM_PROMPT)
        self.assertIn("decreasing Y", SYSTEM_PROMPT)
        self.assertIn("side of the geometry chain", SYSTEM_PROMPT)
        self.assertIn("nodes first, then add them", MODELING_REQUIREMENTS_PROMPT)
        self.assertIn("new multi-node procedural network", REVIEW_SYSTEM_PROMPT)
        self.assertIn("Do not move unrelated existing nodes", INTENT_REPAIR_SYSTEM_PROMPT)

    def test_new_network_naming_guidance_covers_nodes_outputs_and_network_boxes(self):
        self.assertIn("every create_node MUST include", SYSTEM_PROMPT)
        self.assertIn("box1,\nnull1, or merge3", SYSTEM_PROMPT)
        self.assertIn("OUT_<MODULE>", SYSTEM_PROMPT)
        self.assertIn("BOX_GEOMETRY", SYSTEM_PROMPT)
        self.assertIn("[A-Za-z0-9_.-]+", SYSTEM_PROMPT)
        self.assertIn('comment="Geometry"', SYSTEM_PROMPT)
        self.assertIn("optional internal name", MODELING_REQUIREMENTS_PROMPT)
        self.assertIn("auto-generated box1/null1/merge3-style name", REVIEW_SYSTEM_PROMPT)
        self.assertIn("optional naming style\na blocker for a tiny modification", REVIEW_SYSTEM_PROMPT)

    def test_repair_sends_exact_context_request_patch_and_check_error_to_qwen(self):
        patch_to_repair = [
            {
                "action": "create_node",
                "id": "scale_body",
                "node_type_name": "xform",
                "name": "SCALE_BODY",
            },
            {
                "action": "set_parameter",
                "node": {"path": "SCALE_BODY"},
                "parameter": "scale",
                "value": 0.75,
            },
        ]
        check_error = "Operation 2 (set_parameter):\nExisting node does not exist: SCALE_BODY."
        repaired_result = AgentResponse.model_validate(
            {
                "message": "Repaired the symbolic node reference.",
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
        request = RepairRequest(
            context="BODY [Sop/box]\nMOVE_BODY [Sop/xform]",
            request="Insert SCALE_BODY.",
            patch=patch_to_repair,
            check_error=check_error,
            proposal_scope={
                "context_mode": "current_network",
                "root_path": "/obj/geo1",
                "root_category": "Sop",
            },
        )

        with patch(
            "houdini_local_agent.service.generate_structured_response",
            return_value=repaired_result,
        ) as generate_structured_response:
            response = repair(request)

        self.assertEqual(response.semantic_errors, [])
        self.assertEqual(response.result.patch[1].node.ref, "scale_body")
        self.assertEqual(generate_structured_response.call_count, 1)
        self.assertIsNone(response.bridge_repair_output_retry)
        arguments = generate_structured_response.call_args.kwargs
        self.assertEqual(arguments["system_prompt"], REPAIR_SYSTEM_PROMPT)
        self.assertFalse(arguments["think"])
        self.assertEqual(
            arguments["output_token_limit"], DIRECT_BRIDGE_REPAIR_OUTPUT_TOKEN_LIMIT
        )
        self.assertIn("BODY [Sop/box]", arguments["user_prompt"])
        self.assertIn("Insert SCALE_BODY.", arguments["user_prompt"])
        self.assertIn('"path": "SCALE_BODY"', arguments["user_prompt"])
        self.assertIn(check_error, arguments["user_prompt"])
        self.assertIn("TRUSTED FROZEN PROPOSAL SCOPE", arguments["user_prompt"])
        self.assertEqual(request.feedback.source, "bridge_check")

    def test_direct_bridge_repair_receives_only_trusted_affected_type_metadata(self):
        patch_to_repair = [
            {
                "action": "create_node",
                "id": "body",
                "node_type_name": "box",
            },
            {
                "action": "set_parameter",
                "node": {"ref": "body"},
                "parameter": "guessed_width",
                "value": 2.0,
            },
        ]
        repaired_result = AgentResponse.model_validate(
            {
                "message": "Use an installed Box parameter component.",
                "patch": patch_to_repair,
            }
        )
        request = RepairRequest(
            context="Empty SOP network",
            request="Create a Box.",
            patch=patch_to_repair,
            feedback={
                "source": "bridge_check",
                "check_error": "Operation 1: unknown parameter guessed_width",
            },
            houdini_capabilities={
                "node_types": [
                    {
                        "requested_type_name": "box",
                        "actual_type_name": "box",
                        "exists": True,
                        "category": "Sop",
                        "parameter_tuples": [
                            {
                                "tuple_name": "size",
                                "label": "Size",
                                "component_names": ["sizex", "sizey", "sizez"],
                                "parameter_type": "Float",
                            }
                        ],
                    }
                ]
            },
        )

        with patch(
            "houdini_local_agent.service.generate_structured_response",
            return_value=repaired_result,
        ) as mocked:
            repair(request)

        prompt = mocked.call_args.kwargs["user_prompt"]
        self.assertIn("TRUSTED INSTALLED HOUDINI GROUNDING", prompt)
        self.assertIn('"requested_type_name": "box"', prompt)
        self.assertIn('"sizex"', prompt)
        self.assertNotIn("GenerationPlan", prompt)

    def test_direct_bridge_repair_still_runs_without_capability_grounding(self):
        repaired_result = AgentResponse.model_validate(
            {"message": "Keep the patch valid.", "patch": []}
        )
        request = RepairRequest(
            context="Empty SOP network",
            request="Do a small edit.",
            patch=[],
            feedback={"source": "bridge_check", "check_error": "No metadata available."},
        )

        with patch(
            "houdini_local_agent.service.generate_structured_response",
            return_value=repaired_result,
        ) as mocked:
            response = repair(request)

        self.assertEqual(response.result, repaired_result)
        self.assertIn("No affected SOP metadata was available", mocked.call_args.kwargs["user_prompt"])

    def test_direct_bridge_repair_retries_once_with_expanded_budget_after_length_stop(self):
        repaired_result = AgentResponse.model_validate(
            {"message": "Corrected only the reported parameter names.", "patch": []}
        )
        request = RepairRequest(
            context="Empty SOP network",
            request="Repair the box.",
            patch=[],
            check_error="Operation 1: parameter does not exist.",
        )
        with patch(
            "houdini_local_agent.service.generate_structured_response",
            side_effect=[OllamaOutputTruncatedError("truncated"), repaired_result],
        ) as mocked:
            response = repair(request)

        self.assertEqual(response.result, repaired_result)
        self.assertIsNotNone(response.bridge_repair_output_retry)
        self.assertEqual(mocked.call_count, 2)
        self.assertEqual(
            mocked.call_args_list[0].kwargs["output_token_limit"],
            DIRECT_BRIDGE_REPAIR_OUTPUT_TOKEN_LIMIT,
        )
        self.assertEqual(
            mocked.call_args_list[1].kwargs["output_token_limit"],
            DIRECT_BRIDGE_REPAIR_RETRY_OUTPUT_TOKEN_LIMIT,
        )
        self.assertFalse(mocked.call_args_list[0].kwargs["think"])
        self.assertFalse(mocked.call_args_list[1].kwargs["think"])

    def test_second_direct_bridge_repair_length_stop_fails_after_one_retry(self):
        from fastapi import HTTPException

        request = RepairRequest(
            context="Empty SOP network",
            request="Repair the box.",
            patch=[],
            check_error="Operation 1: parameter does not exist.",
        )
        with patch(
            "houdini_local_agent.service.generate_structured_response",
            side_effect=[OllamaOutputTruncatedError("first"), OllamaOutputTruncatedError("second")],
        ) as mocked:
            with self.assertRaises(HTTPException) as raised:
                repair(request)

        self.assertEqual(mocked.call_count, 2)
        self.assertEqual(raised.exception.detail["error"], "ollama_output_truncated")
        self.assertIn(
            "Bridge Repair output truncated at %d. Retrying once with %d."
            % (
                DIRECT_BRIDGE_REPAIR_OUTPUT_TOKEN_LIMIT,
                DIRECT_BRIDGE_REPAIR_RETRY_OUTPUT_TOKEN_LIMIT,
            ),
            raised.exception.detail["message"],
        )
        self.assertIn(
            "truncated again at %d" % DIRECT_BRIDGE_REPAIR_RETRY_OUTPUT_TOKEN_LIMIT,
            raised.exception.detail["message"],
        )

    def test_non_truncation_bridge_repair_error_does_not_retry(self):
        from fastapi import HTTPException

        request = RepairRequest(
            context="Empty SOP network",
            request="Repair the box.",
            patch=[],
            check_error="Operation 1: parameter does not exist.",
        )
        with patch(
            "houdini_local_agent.service.generate_structured_response",
            side_effect=OllamaTimeoutError("timed out"),
        ) as mocked:
            with self.assertRaises(HTTPException) as raised:
                repair(request)

        self.assertEqual(mocked.call_count, 1)
        self.assertEqual(raised.exception.detail["error"], "ollama_timeout")

    def test_semantic_repair_sends_frozen_proposal_and_all_local_errors_to_qwen(self):
        patch_to_repair = [
            {"action": "create_network_box", "id": "asset_box", "name": "ASSET"},
            {
                "action": "create_hda",
                "node": {"ref": "asset_box"},
                "type_name": "asset::1.0",
                "label": "Asset",
                "file_path": "$HIP/hdas/asset.hdanc",
                "min_inputs": 0,
                "max_inputs": 1,
            },
        ]
        local_errors = [
            "Operation 1: ref 'asset_box' is not a node",
            "Operation 2: unknown or forward ref 'asset'",
        ]
        repaired_result = AgentResponse.model_validate(
            {
                "message": "Replaced the box target with a subnet target.",
                "patch": [
                    {
                        "action": "create_node",
                        "id": "asset",
                        "node_type_name": "subnet",
                        "name": "ASSET",
                    }
                ],
            }
        )
        request = RepairRequest(
            context="Empty SOP network",
            request="Create an Asset HDA.",
            patch=patch_to_repair,
            feedback={"source": "local_semantic_validation", "errors": local_errors},
            proposal_scope={
                "context_mode": "current_network",
                "root_path": "/obj/geo1",
                "root_category": "Sop",
            },
        )

        with patch("houdini_local_agent.service.generate_patch", return_value=repaired_result) as mocked:
            response = repair(request)

        self.assertEqual(response.result, repaired_result)
        self.assertEqual(request.feedback.source, "local_semantic_validation")
        arguments = mocked.call_args.kwargs
        self.assertEqual(arguments["system_prompt"], SEMANTIC_REPAIR_SYSTEM_PROMPT)
        self.assertIn("Empty SOP network", arguments["user_prompt"])
        self.assertIn("Create an Asset HDA.", arguments["user_prompt"])
        self.assertIn('"asset_box"', arguments["user_prompt"])
        for error in local_errors:
            self.assertIn(error, arguments["user_prompt"])
        self.assertIn("TRUSTED FROZEN PROPOSAL SCOPE", arguments["user_prompt"])

    def test_generate_endpoint_retains_structured_patch_behavior(self):
        generated_result = AgentResponse.model_validate(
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
        with patch(
            "houdini_local_agent.service.generate_patch", return_value=generated_result
        ) as generate_patch:
            response = generate(
                GenerateRequest(
                    context="MOVE_BODY [Sop/xform]",
                    request="Set MOVE_BODY ty to 2.5.",
                )
            )

        self.assertEqual(response.result, generated_result)
        self.assertEqual(response.semantic_errors, [])
        self.assertEqual(generate_patch.call_args.kwargs["system_prompt"], SYSTEM_PROMPT)

    def test_generate_scope_guard_rejects_object_geometry_before_bridge_check(self):
        generated_result = AgentResponse.model_validate(
            {
                "message": "Created a geometry container.",
                "patch": [
                    {"action": "create_node", "id": "geo", "node_type_name": "geo"}
                ],
            }
        )
        proposal_scope = {
            "context_mode": "current_network",
            "root_path": "/obj/geo1",
            "root_category": "Sop",
        }
        with patch(
            "houdini_local_agent.service.generate_patch", return_value=generated_result
        ) as generate_patch:
            response = generate(
                GenerateRequest(
                    context="Empty current SOP network",
                    request="Create a cube.",
                    proposal_scope=proposal_scope,
                )
            )

        self.assertEqual(len(response.semantic_errors), 1)
        self.assertIn("Object-category container 'geo'", response.semantic_errors[0])
        self.assertIn("TRUSTED FROZEN PROPOSAL SCOPE", generate_patch.call_args.kwargs["user_prompt"])
        self.assertIn('"root_path": "/obj/geo1"', generate_patch.call_args.kwargs["user_prompt"])

    def test_generate_rejects_qwen14b_style_controller_path_before_bridge_check(self):
        generated_result = AgentResponse.model_validate(
            {
                "message": "Build a controlled box.",
                "patch": [
                    {"action": "create_node", "id": "controller", "node_type_name": "null"},
                    {"action": "create_node", "id": "box", "node_type_name": "box"},
                    {
                        "action": "set_expression",
                        "node": {"ref": "box"},
                        "parameter": "sizex",
                        "expression": 'ch("../CONTROLLER/width")',
                        "language": "hscript",
                    },
                ],
            }
        )
        with patch(
            "houdini_local_agent.service.generate_patch", return_value=generated_result
        ):
            response = generate(
                GenerateRequest(
                    context="Empty current SOP network",
                    request="Create a controlled box.",
                )
            )

        self.assertIn(
            "has no explicit create_node.name", "\n".join(response.semantic_errors)
        )


class ReviewServiceTests(unittest.TestCase):
    def test_review_sends_exact_checked_proposal_to_qwen_and_returns_structured_result(self):
        checked_patch = [
            {
                "action": "set_parameter",
                "node": {"path": "MOVE_BODY"},
                "parameter": "ty",
                "value": 2.5,
            }
        ]
        result = IntentReviewResponse.model_validate(
            {
                "passed": True,
                "summary": "The requested parameter is changed without unrelated nodes.",
                "issues": [],
            }
        )
        request = ReviewRequest(
            context="MOVE_BODY [Sop/xform]",
            request="Set MOVE_BODY Translate Y parameter ty to 2.5.",
            patch=checked_patch,
            houdini_check_passed=True,
            proposal_scope={
                "context_mode": "current_network",
                "root_path": "/obj/geo1",
                "root_category": "Sop",
            },
        )

        with patch(
            "houdini_local_agent.service.generate_structured_response", return_value=result
        ) as generate_structured_response:
            response = review(request)

        self.assertEqual(response.result, result)
        arguments = generate_structured_response.call_args.kwargs
        self.assertEqual(arguments["system_prompt"], REVIEW_SYSTEM_PROMPT)
        self.assertEqual(arguments["response_model"], IntentReviewResponse)
        self.assertFalse(arguments["think"])
        self.assertIn("The current PATCH passed Houdini Bridge preflight.", arguments["user_prompt"])
        self.assertIn("MOVE_BODY [Sop/xform]", arguments["user_prompt"])
        self.assertIn("Set MOVE_BODY Translate Y parameter ty to 2.5.", arguments["user_prompt"])
        self.assertIn('"parameter": "ty"', arguments["user_prompt"])
        self.assertIn('"value": 2.5', arguments["user_prompt"])
        self.assertIn("TRUSTED FROZEN PROPOSAL SCOPE", arguments["user_prompt"])

    def test_review_request_refuses_a_patch_that_has_not_passed_check(self):
        with self.assertRaises(ValidationError):
            ReviewRequest(
                context="MOVE_BODY [Sop/xform]",
                request="Set MOVE_BODY ty to 2.5.",
                patch=[],
                houdini_check_passed=False,
            )


class IntentRepairServiceTests(unittest.TestCase):
    def test_intent_repair_sends_exact_structured_review_and_checked_patch_to_qwen(self):
        checked_patch = [
            {
                "action": "create_node",
                "id": "scale_body",
                "name": "SCALE_BODY",
                "node_type_name": "xform",
                "parent": None,
                "position": None,
            },
            {
                "action": "set_parameter",
                "node": {"ref": "scale_body"},
                "parameter": "sx",
                "value": 0.75,
            },
        ]
        review_result = {
            "passed": False,
            "summary": "The requested Network Editor placement is missing.",
            "issues": [
                {
                    "category": "missing_requirement",
                    "message": "SCALE_BODY has position null.",
                }
            ],
        }
        repaired_result = AgentResponse.model_validate(
            {
                "message": "Added the requested position.",
                "patch": [
                    {
                        "action": "create_node",
                        "id": "scale_body",
                        "name": "SCALE_BODY",
                        "node_type_name": "xform",
                        "position": [4.0, -3.0],
                    },
                    {
                        "action": "set_parameter",
                        "node": {"ref": "scale_body"},
                        "parameter": "sx",
                        "value": 0.75,
                    },
                ],
            }
        )
        request = RepairRequest(
            context="- MOVE_BODY [Sop/xform]\n  Position: 4.0, 0.0",
            request="Position SCALE_BODY below MOVE_BODY in the Network Editor.",
            patch=checked_patch,
            proposal_scope={
                "context_mode": "current_network",
                "root_path": "/obj/geo1",
                "root_category": "Sop",
            },
            feedback={
                "source": "intent_review",
                "houdini_check_passed": True,
                "intent_review": review_result,
            },
        )

        with patch(
            "houdini_local_agent.service.generate_patch", return_value=repaired_result
        ) as generate_patch:
            response = repair(request)

        self.assertEqual(response.result, repaired_result)
        self.assertEqual(response.semantic_errors, [])
        self.assertEqual(request.feedback.source, "intent_review")
        arguments = generate_patch.call_args.kwargs
        self.assertEqual(arguments["system_prompt"], INTENT_REPAIR_SYSTEM_PROMPT)
        self.assertIn("The current PATCH passed Houdini Bridge preflight.", arguments["user_prompt"])
        self.assertIn("Position: 4.0, 0.0", arguments["user_prompt"])
        self.assertIn('"position": null', arguments["user_prompt"])
        self.assertIn('"passed": false', arguments["user_prompt"])
        self.assertIn('"category": "missing_requirement"', arguments["user_prompt"])
        self.assertIn("SCALE_BODY has position null.", arguments["user_prompt"])
        self.assertIn("TRUSTED FROZEN PROPOSAL SCOPE", arguments["user_prompt"])

    def test_intent_repair_refuses_a_passing_review(self):
        with self.assertRaises(ValidationError):
            RepairRequest(
                context="MOVE_BODY [Sop/xform]",
                request="Set MOVE_BODY ty to 2.5.",
                patch=[],
                feedback={
                    "source": "intent_review",
                    "houdini_check_passed": True,
                    "intent_review": {
                        "passed": True,
                        "summary": "Complete.",
                        "issues": [],
                    },
                },
            )


if __name__ == "__main__":
    unittest.main()
