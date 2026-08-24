import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError

from houdini_local_agent.models import (
    BridgeCheckDiagnostic,
    FollowupResponse,
    GenerationPlan as ModelGenerationPlan,
    HdaEnvironment,
    ModelingRequirements,
    StagePatchResponse,
    StageSplitResponse,
)
from houdini_local_agent.ollama import (
    OllamaOutputTruncatedError,
    STAGE_PATCH_OUTPUT_TOKEN_LIMIT,
    STAGE_PATCH_RETRY_OUTPUT_TOKEN_LIMIT,
    STAGE_SPLIT_OUTPUT_TOKEN_LIMIT,
)
from houdini_local_agent.prompts import (
    PLAN_SYSTEM_PROMPT,
    STAGE_PATCH_SYSTEM_PROMPT,
    STAGE_SPLIT_SYSTEM_PROMPT,
    STAGE_SEMANTIC_REPAIR_SYSTEM_PROMPT,
    STAGE_BRIDGE_REPAIR_SYSTEM_PROMPT,
)
from houdini_local_agent.service import (
    FollowupRequest,
    PlanRequest,
    StageGenerateRequest,
    StageRepairRequest,
    StageBridgeRepairRequest,
    StageSplitRequest,
    followups,
    generate_stage,
    plan,
    repair_stage,
    repair_stage_bridge,
    split_stage,
)
from houdini_local_agent.staged_generation import (
    MAX_GENERATION_STAGES,
    MAX_STAGE_SPLIT_ATTEMPTS,
    MAX_STAGE_SPLIT_DEPTH,
    MAX_TOTAL_GENERATION_STAGES,
    GenerationStage,
    MAX_STAGE_SEMANTIC_REPAIR_ATTEMPTS,
    MAX_STAGE_BRIDGE_REPAIR_ATTEMPTS,
    MAX_PLAN_REPAIR_ATTEMPTS,
    GenerationPlan,
    StagedGenerationLifecycle,
    validate_hda_plan_stages,
    validate_hda_stage_operations,
)
from houdini_local_agent.bridge_check import extract_bridge_check_diagnostics


PANEL_PATH = Path(__file__).parents[1] / "src" / "houdini_local_agent" / "panel.py"


def plan_payload(*stages, complexity="moderate"):
    return {
        "summary": "Build the requested asset in bounded modules.",
        "complexity": complexity,
        "stages": [
            {"id": stage_id, "title": title, "goal": goal}
            for stage_id, title, goal in stages
        ],
    }


def hda_plan_payload(*roles):
    return {
        "summary": "Build one reusable procedural HDA in lifecycle order.",
        "complexity": "complex",
        "stages": [
            {
                "id": "%s_%d" % (role, index),
                "title": role.replace("_", " ").title(),
                "goal": "Perform the %s lifecycle work." % role,
                "role": role,
            }
            for index, role in enumerate(roles)
        ],
    }


class GenerationPlanSchemaTests(unittest.TestCase):
    def test_simple_plan_can_contain_one_stage_without_patch_operations(self):
        result = ModelGenerationPlan.model_validate(
            plan_payload(("edit_transform", "Edit Transform", "Set MOVE_BODY ty."), complexity="simple")
        )

        self.assertEqual(len(result.stages), 1)
        self.assertEqual(result.complexity, "simple")
        self.assertNotIn("patch", result.model_dump())

    def test_plan_rejects_zero_or_too_many_stages_and_duplicate_ids(self):
        with self.assertRaises(ValidationError):
            ModelGenerationPlan.model_validate(
                {"summary": "Nothing", "complexity": "simple", "stages": []}
            )
        with self.assertRaises(ValidationError):
            ModelGenerationPlan.model_validate(
                plan_payload(
                    *[
                        ("stage_%d" % index, "Stage", "Goal")
                        for index in range(MAX_GENERATION_STAGES + 1)
                    ]
                )
            )
        with self.assertRaises(ValidationError):
            ModelGenerationPlan.model_validate(
                plan_payload(
                    ("duplicate", "First", "First goal"),
                    ("duplicate", "Second", "Second goal"),
                )
            )


class StagedGenerationLifecycleTests(unittest.TestCase):
    def _two_stage_plan(self):
        return GenerationPlan.from_payload(
            plan_payload(
                ("asset", "Asset Structure", "Create the subnet asset."),
                ("geometry", "Geometry", "Create geometry inside the asset."),
            )
        )

    def test_stages_are_accepted_in_order_and_later_stage_keeps_prior_refs(self):
        lifecycle = StagedGenerationLifecycle(plan=self._two_stage_plan())
        first = [{"action": "create_node", "id": "asset", "node_type_name": "subnet"}]
        second = [
            {
                "action": "create_node",
                "id": "body",
                "node_type_name": "box",
                "parent": {"ref": "asset"},
            }
        ]

        self.assertTrue(lifecycle.accept_fragment(stage_id="asset", operations=first, semantic_errors=[]))
        self.assertEqual(lifecycle.accepted_operations, first)
        self.assertEqual(lifecycle.stage_payload()["id"], "geometry")
        self.assertTrue(lifecycle.accept_fragment(stage_id="geometry", operations=second, semantic_errors=[]))

        self.assertTrue(lifecycle.complete)
        self.assertEqual(lifecycle.accepted_operations, first + second)
        self.assertIn("✓ Asset Structure", lifecycle.status_text())

    def test_invalid_current_fragment_is_not_appended_and_repairs_are_bounded(self):
        lifecycle = StagedGenerationLifecycle(plan=self._two_stage_plan())
        first = [{"action": "create_node", "id": "asset", "node_type_name": "subnet"}]
        lifecycle.accept_fragment(stage_id="asset", operations=first, semantic_errors=[])
        bad = [{"action": "create_node", "id": "asset", "node_type_name": "box"}]

        self.assertFalse(
            lifecycle.accept_fragment(
                stage_id="geometry",
                operations=bad,
                semantic_errors=["Operation 1: duplicate id 'asset'"],
            )
        )
        self.assertEqual(lifecycle.accepted_operations, first)
        for expected in range(1, MAX_STAGE_SEMANTIC_REPAIR_ATTEMPTS + 1):
            self.assertEqual(lifecycle.begin_stage_semantic_repair(), expected)
        with self.assertRaisesRegex(RuntimeError, "limit"):
            lifecycle.begin_stage_semantic_repair()

    def test_truncated_parent_is_replaced_by_children_without_changing_accepted_operations(self):
        lifecycle = StagedGenerationLifecycle(plan=self._two_stage_plan())
        asset = [{"action": "create_node", "id": "asset", "node_type_name": "subnet"}]
        lifecycle.accept_fragment(stage_id="asset", operations=asset, semantic_errors=[])

        lifecycle.begin_stage_split()
        lifecycle.replace_current_stage(
            parent_stage_id="geometry",
            stages=[
                GenerationStage("top", "Create Table Top", "Create the top in asset."),
                GenerationStage("supports", "Create Supports", "Create the supports in asset."),
                GenerationStage("assemble", "Assemble Geometry", "Connect the new parts."),
            ],
        )

        self.assertEqual(lifecycle.accepted_operations, asset)
        self.assertEqual([stage.id for stage in lifecycle.stages], ["asset", "top", "supports", "assemble"])
        self.assertEqual(lifecycle.stage_payload()["id"], "top")
        self.assertIn("stage divided into 3 smaller steps", "\n".join(lifecycle.events))

        top = [{"action": "create_node", "id": "top", "node_type_name": "box", "parent": {"ref": "asset"}}]
        supports = [{"action": "create_node", "id": "supports", "node_type_name": "tube", "parent": {"ref": "asset"}}]
        assemble = [{"action": "connect_nodes", "source": {"ref": "top"}, "target": {"ref": "supports"}, "replace_existing": False}]
        for stage_id, operations in (("top", top), ("supports", supports), ("assemble", assemble)):
            self.assertTrue(lifecycle.accept_fragment(stage_id=stage_id, operations=operations, semantic_errors=[]))

        self.assertTrue(lifecycle.complete)
        self.assertEqual(lifecycle.accepted_operations, asset + top + supports + assemble)
        self.assertNotIn("geometry", [stage.id for stage in lifecycle.stages])

    def test_split_depth_attempt_and_total_stage_limits_are_bounded(self):
        plan = GenerationPlan.from_payload(
            plan_payload(("broad", "Add Geometry", "Build all geometry."), complexity="complex")
        )
        lifecycle = StagedGenerationLifecycle(plan=plan)
        lifecycle.begin_stage_split()
        lifecycle.replace_current_stage(
            parent_stage_id="broad",
            stages=[
                GenerationStage("top", "Top", "Create top."),
                GenerationStage("legs", "Legs", "Create legs."),
            ],
        )
        self.assertEqual(lifecycle.current_stage_depth, 1)
        lifecycle.begin_stage_split()
        lifecycle.replace_current_stage(
            parent_stage_id="top",
            stages=[
                GenerationStage("top_base", "Top Base", "Create top base."),
                GenerationStage("top_finish", "Top Finish", "Finish top."),
            ],
        )
        self.assertEqual(lifecycle.current_stage_depth, MAX_STAGE_SPLIT_DEPTH)
        with self.assertRaisesRegex(RuntimeError, "depth"):
            lifecycle.begin_stage_split()

        full_plan = GenerationPlan.from_payload(
            plan_payload(
                *[("stage_%d" % index, "Stage", "Goal") for index in range(MAX_GENERATION_STAGES)],
                complexity="complex",
            )
        )
        full_lifecycle = StagedGenerationLifecycle(plan=full_plan)
        full_lifecycle.begin_stage_split()
        with self.assertRaisesRegex(RuntimeError, "generation limit"):
            full_lifecycle.replace_current_stage(
                parent_stage_id="stage_0",
                stages=[GenerationStage("child_%d" % index, "Child", "Goal") for index in range(6)],
            )
        self.assertEqual(full_lifecycle.stage_count, MAX_GENERATION_STAGES)
        self.assertEqual(MAX_STAGE_SPLIT_ATTEMPTS, 1)
        self.assertLess(MAX_GENERATION_STAGES, MAX_TOTAL_GENERATION_STAGES)

    def test_split_children_still_use_stage_local_semantic_repair_and_simple_stage_stays_unsplit(self):
        simple = StagedGenerationLifecycle(
            plan=GenerationPlan.from_payload(
                plan_payload(("edit", "Edit", "Set a parameter."), complexity="simple")
            )
        )
        self.assertTrue(simple.is_simple)
        self.assertTrue(simple.accept_fragment(stage_id="edit", operations=[], semantic_errors=[]))
        self.assertEqual(simple.stage_count, 1)

        lifecycle = StagedGenerationLifecycle(plan=self._two_stage_plan())
        lifecycle.accept_fragment(stage_id="asset", operations=[], semantic_errors=[])
        lifecycle.begin_stage_split()
        lifecycle.replace_current_stage(
            parent_stage_id="geometry",
            stages=[
                GenerationStage("part_a", "Part A", "Create first part."),
                GenerationStage("part_b", "Part B", "Create second part."),
            ],
        )
        self.assertFalse(
            lifecycle.accept_fragment(
                stage_id="part_a", operations=[{"bad": "fragment"}], semantic_errors=["bad ref"]
            )
        )
        self.assertEqual(lifecycle.begin_stage_semantic_repair(), 1)
        self.assertTrue(lifecycle.accept_fragment(stage_id="part_a", operations=[], semantic_errors=[]))

    def test_operation_provenance_maps_zero_based_bridge_indices_and_replaces_one_fragment(self):
        lifecycle = StagedGenerationLifecycle(
            plan=GenerationPlan.from_payload(
                plan_payload(
                    ("asset", "Asset Container", "Create the subnet."),
                    ("hda", "HDA Conversion", "Convert the completed asset."),
                    ("geometry", "Geometry", "Create table geometry."),
                    complexity="complex",
                )
            )
        )
        asset = [{"action": "create_node", "id": "asset", "node_type_name": "subnet"}]
        hda = [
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
        ]
        geometry = [
            {
                "action": "create_node",
                "id": "polygons_top",
                "node_type_name": "polygons",
                "parent": {"ref": "asset"},
            },
            {
                "action": "set_expression",
                "node": {"ref": "polygons_top"},
                "parameter": "h",
                "expression": "ch('../height')",
            },
        ]
        for stage_id, operations in (("asset", asset), ("hda", hda), ("geometry", geometry)):
            self.assertTrue(lifecycle.accept_fragment(stage_id=stage_id, operations=operations, semantic_errors=[]))

        self.assertTrue(lifecycle.complete)
        self.assertEqual(lifecycle.operation_stage_ids, ("asset", "hda", "hda", "geometry", "geometry"))
        self.assertEqual(lifecycle.stage_for_operation_index(3).id, "geometry")
        self.assertEqual(
            lifecycle.earliest_stage_for_operation_indices([4, 3]).id,
            "geometry",
        )

        repair_context = lifecycle.bridge_repair_context("geometry")
        self.assertEqual(repair_context.previous_operations, asset + hda)
        self.assertEqual(repair_context.exported_ids, ["polygons_top"])
        self.assertEqual(repair_context.later_consumed_refs, [])
        self.assertEqual(lifecycle.begin_stage_bridge_repair("geometry"), 1)
        repaired_geometry = [
            {
                "action": "create_node",
                "id": "polygons_top",
                "node_type_name": "box",
                "parent": {"ref": "asset"},
            }
        ]
        self.assertTrue(
            lifecycle.replace_accepted_fragment(
                stage_id="geometry", operations=repaired_geometry, semantic_errors=[]
            )
        )
        self.assertEqual(lifecycle.accepted_operations, asset + hda + repaired_geometry)
        self.assertEqual(lifecycle.bridge_repair_context("asset").stage_operations, asset)
        self.assertEqual(lifecycle.bridge_repair_context("hda").stage_operations, hda)

    def test_bridge_error_parser_uses_structured_zero_based_indices_then_one_based_fallback(self):
        structured = extract_bridge_check_diagnostics(
            {
                "errors": [
                    {"operation_index": 5, "action": "create_node", "message": "Invalid type."},
                    {"operation_index": 8, "action": "set_expression", "message": "Bad parm."},
                ]
            }
        )
        self.assertEqual([item.operation_index for item in structured], [5, 8])
        fallback = extract_bridge_check_diagnostics(
            {"errors": [{"message": "Operation 6 (create_node): invalid type"}]}
        )
        self.assertEqual(fallback[0].operation_index, 5)

    def test_stage_bridge_repair_attempts_are_per_fragment_and_bounded(self):
        lifecycle = StagedGenerationLifecycle(plan=self._two_stage_plan())
        lifecycle.accept_fragment(stage_id="asset", operations=[], semantic_errors=[])
        lifecycle.accept_fragment(stage_id="geometry", operations=[], semantic_errors=[])
        for expected in range(1, MAX_STAGE_BRIDGE_REPAIR_ATTEMPTS + 1):
            self.assertEqual(lifecycle.begin_stage_bridge_repair("geometry"), expected)
        self.assertFalse(lifecycle.can_repair_bridge_stage("geometry"))
        with self.assertRaisesRegex(RuntimeError, "limit"):
            lifecycle.begin_stage_bridge_repair("geometry")


class StagedServiceTests(unittest.TestCase):
    def test_stage_prompts_keep_network_box_references_out_of_node_parents(self):
        self.assertIn("not a SOP/container", PLAN_SYSTEM_PROMPT)
        self.assertIn("Include a distinct conversion stage", PLAN_SYSTEM_PROMPT)
        self.assertIn("Never use it for create_node\nparent", STAGE_PATCH_SYSTEM_PROMPT)
        self.assertIn("create_network_box.comment", STAGE_PATCH_SYSTEM_PROMPT)
        self.assertIn("Do not perform a later planned stage early", STAGE_PATCH_SYSTEM_PROMPT)
        self.assertIn("omit its\nparent entirely", STAGE_PATCH_SYSTEM_PROMPT)
        self.assertIn("Network Box refs may appear only", STAGE_SEMANTIC_REPAIR_SYSTEM_PROMPT)
        self.assertIn("output-truncated", STAGE_SPLIT_SYSTEM_PROMPT)
        self.assertIn("A parameter name absent", STAGE_BRIDGE_REPAIR_SYSTEM_PROMPT)
        self.assertIn("use set_parameter", STAGE_PATCH_SYSTEM_PROMPT)

    def test_plan_and_stage_transport_keep_frozen_context_and_prior_operations(self):
        plan_result = ModelGenerationPlan.model_validate(
            plan_payload(
                ("asset", "Asset Structure", "Create the asset."),
                ("geometry", "Geometry", "Create geometry."),
            )
        )
        plan_request = PlanRequest(context="Empty SOP", request="Create an asset.")
        with patch("houdini_local_agent.service.generate_structured_response", return_value=plan_result) as mocked:
            response = plan(plan_request)
        self.assertEqual(response.plan, plan_result)
        self.assertEqual(mocked.call_args.kwargs["output_token_limit"], 700)
        self.assertIn("Empty SOP", mocked.call_args.kwargs["user_prompt"])

        stage_result = StagePatchResponse.model_validate(
            {
                "stage_id": "geometry",
                "message": "Created the geometry inside the asset.",
                "operations": [
                    {
                        "action": "create_node",
                        "id": "body",
                        "node_type_name": "box",
                        "parent": {"ref": "asset"},
                    }
                ],
            }
        )
        request = StageGenerateRequest(
            context="Empty SOP",
            request="Create an asset.",
            plan=plan_result,
            stage=plan_result.stages[1],
            previous_operations=[
                {"action": "create_node", "id": "asset", "node_type_name": "subnet"}
            ],
        )
        with patch("houdini_local_agent.service.generate_structured_response", return_value=stage_result) as mocked:
            response = generate_stage(request)
        self.assertEqual(response.semantic_errors, [])
        self.assertIn('"ref": "asset"', mocked.call_args.kwargs["user_prompt"])
        self.assertEqual(
            mocked.call_args.kwargs["output_token_limit"], STAGE_PATCH_OUTPUT_TOKEN_LIMIT
        )

    def test_staged_hda_requests_require_the_frozen_environment_metadata(self):
        with self.assertRaises(ValidationError):
            PlanRequest(
                context="Empty SOP",
                request="Create an HDA.",
                requirements=ModelingRequirements(create_hda=True),
            )

        plan_result = ModelGenerationPlan.model_validate(
            plan_payload(("asset", "Asset", "Create the asset."))
        )
        with self.assertRaises(ValidationError):
            StageGenerateRequest(
                context="Empty SOP",
                request="Create an HDA.",
                requirements=ModelingRequirements(create_hda=True),
                plan=plan_result,
                stage=plan_result.stages[0],
            )

    def test_stage_repair_preserves_accepted_operations_and_exact_errors(self):
        plan_result = ModelGenerationPlan.model_validate(
            plan_payload(("geometry", "Geometry", "Create geometry."))
        )
        stage_result = StagePatchResponse.model_validate(
            {
                "stage_id": "geometry",
                "message": "Fixed the reference.",
                "operations": [
                    {
                        "action": "set_parameter",
                        "node": {"path": "MOVE_BODY"},
                        "parameter": "ty",
                        "value": 2.5,
                    }
                ],
            }
        )
        errors = ["Operation 1: duplicate id 'asset'"]
        request = StageRepairRequest(
            context="Frozen context",
            request="Create geometry.",
            plan=plan_result,
            stage=plan_result.stages[0],
            previous_operations=[
                {"action": "create_node", "id": "asset", "node_type_name": "subnet"}
            ],
            stage_operations=[
                {"action": "create_node", "id": "asset", "node_type_name": "box"}
            ],
            errors=errors,
        )
        with patch("houdini_local_agent.service.generate_structured_response", return_value=stage_result) as mocked:
            response = repair_stage(request)
        self.assertEqual(response.semantic_errors, [])
        prompt = mocked.call_args.kwargs["user_prompt"]
        self.assertIn("Frozen context", prompt)
        self.assertIn(errors[0], prompt)
        self.assertIn('"node_type_name": "subnet"', prompt)

    def test_stage_bridge_repair_receives_only_one_fragment_and_exact_bridge_diagnostics(self):
        plan_result = ModelGenerationPlan.model_validate(
            plan_payload(
                ("asset", "Asset", "Create asset."),
                ("geometry", "Geometry", "Create geometry."),
                ("interface", "Interface", "Expose controls."),
                complexity="complex",
            )
        )
        stage_result = StagePatchResponse.model_validate(
            {
                "stage_id": "geometry",
                "message": "Replaced the invalid generator.",
                "operations": [
                    {
                        "action": "create_node",
                        "id": "polygons_top",
                        "node_type_name": "box",
                        "parent": {"ref": "asset"},
                    }
                ],
            }
        )
        request = StageBridgeRepairRequest(
            context="Frozen SOP context",
            request="Create a table HDA.",
            plan=plan_result,
            stage=plan_result.stages[1],
            previous_operations=[
                {"action": "create_node", "id": "asset", "node_type_name": "subnet"}
            ],
            stage_operations=[
                {
                    "action": "create_node",
                    "id": "polygons_top",
                    "node_type_name": "polygons",
                    "parent": {"ref": "asset"},
                }
            ],
            later_operations=[
                {
                    "action": "set_expression",
                    "node": {"ref": "polygons_top"},
                    "parameter": "height",
                    "expression": "ch('../height')",
                }
            ],
            later_stages=[plan_result.stages[2]],
            exported_ids=["polygons_top"],
            later_consumed_refs=["polygons_top"],
            errors=[
                BridgeCheckDiagnostic(
                    operation_index=1,
                    action="create_node",
                    message="Node type 'polygons' does not exist.",
                )
            ],
            houdini_capabilities={
                "node_types": [
                    {
                        "requested_type_name": "polygons",
                        "actual_type_name": None,
                        "exists": False,
                        "category": "Sop",
                        "parameter_tuples": [],
                    }
                ]
            },
        )
        with patch("houdini_local_agent.service.generate_structured_response", return_value=stage_result) as mocked:
            response = repair_stage_bridge(request)
        self.assertEqual(response.semantic_errors, [])
        arguments = mocked.call_args.kwargs
        self.assertEqual(arguments["system_prompt"], STAGE_BRIDGE_REPAIR_SYSTEM_PROMPT)
        self.assertIn("Node type 'polygons' does not exist.", arguments["user_prompt"])
        self.assertIn('"polygons_top"', arguments["user_prompt"])
        self.assertIn("Frozen SOP context", arguments["user_prompt"])
        self.assertIn("CURRENT BAD STAGE FRAGMENT", arguments["user_prompt"])
        self.assertNotIn("CURRENT PROPOSED PATCH", arguments["user_prompt"])
        self.assertNotIn('"action": "set_expression"', arguments["user_prompt"])
        self.assertIn("INSTALLED HOUDINI CAPABILITIES", arguments["user_prompt"])
        self.assertIn('"requested_type_name": "polygons"', arguments["user_prompt"])
        self.assertIn('"exists": false', arguments["user_prompt"])

    def test_stage_bridge_parameter_repair_uses_only_affected_installed_components(self):
        plan_result = ModelGenerationPlan.model_validate(
            hda_plan_payload(
                "asset_structure",
                "internal_geometry",
                "internal_controls",
                "hda_conversion",
                "hda_interface",
            )
        )
        repaired_result = StagePatchResponse.model_validate(
            {
                "stage_id": "internal_controls_2",
                "message": "Use the installed parameter components.",
                "operations": [
                    {
                        "action": "set_expression",
                        "node": {"ref": "body"},
                        "parameter": "extent_alpha",
                        "expression": "ch('../width')",
                    },
                    {
                        "action": "set_expression",
                        "node": {"ref": "body"},
                        "parameter": "extent_beta",
                        "expression": "ch('../depth')",
                    },
                    {
                        "action": "set_expression",
                        "node": {"ref": "body"},
                        "parameter": "extent_gamma",
                        "expression": "ch('../height')",
                    },
                ],
            }
        )
        request = StageBridgeRepairRequest(
            context="Empty SOP network",
            request="Create a reusable fixture HDA.",
            requirements=ModelingRequirements(create_hda=True),
            hda_environment=HdaEnvironment(default_file_extension="hdanc"),
            plan=plan_result,
            stage=plan_result.stages[2],
            previous_operations=[
                {"action": "create_node", "id": "asset", "node_type_name": "subnet"},
                {
                    "action": "create_node",
                    "id": "body",
                    "node_type_name": "fixture_shape",
                    "parent": {"ref": "asset"},
                },
            ],
            hda_asset_ref="asset",
            stage_operations=[
                {
                    "action": "set_expression",
                    "node": {"ref": "body"},
                    "parameter": "w1",
                    "expression": "ch('../width')",
                },
                {
                    "action": "set_expression",
                    "node": {"ref": "body"},
                    "parameter": "d1",
                    "expression": "ch('../depth')",
                },
                {
                    "action": "set_expression",
                    "node": {"ref": "body"},
                    "parameter": "h1",
                    "expression": "ch('../height')",
                },
            ],
            later_operations=[
                {
                    "action": "create_hda",
                    "node": {"ref": "asset"},
                    "type_name": "fixture_asset::1.0",
                    "label": "Fixture Asset",
                    "file_path": "$HIP/hdas/fixture_asset.hdanc",
                }
            ],
            later_stages=[plan_result.stages[3], plan_result.stages[4]],
            exported_ids=[],
            later_consumed_refs=[],
            errors=[
                BridgeCheckDiagnostic(
                    operation_index=2,
                    action="set_expression",
                    message="Parameter 'w1' does not exist on node 'body'.",
                ),
                BridgeCheckDiagnostic(
                    operation_index=3,
                    action="set_expression",
                    message="Parameter 'd1' does not exist on node 'body'.",
                ),
                BridgeCheckDiagnostic(
                    operation_index=4,
                    action="set_expression",
                    message="Parameter 'h1' does not exist on node 'body'.",
                ),
            ],
            houdini_capabilities={
                "node_types": [
                    {
                        "requested_type_name": "fixture_shape",
                        "actual_type_name": "fixture_shape",
                        "exists": True,
                        "category": "Sop",
                        "parameter_tuples": [
                            {
                                "tuple_name": "extent",
                                "label": "Extent",
                                "component_names": [
                                    "extent_alpha",
                                    "extent_beta",
                                    "extent_gamma",
                                ],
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
            response = repair_stage_bridge(request)

        self.assertEqual(response.semantic_errors, [])
        prompt = mocked.call_args.kwargs["user_prompt"]
        self.assertIn("Parameter 'w1' does not exist", prompt)
        self.assertIn("Parameter 'd1' does not exist", prompt)
        self.assertIn("Parameter 'h1' does not exist", prompt)
        self.assertIn('"role": "internal_controls"', prompt)
        self.assertIn("<hda_asset_ref>\nasset\n</hda_asset_ref>", prompt)
        self.assertIn('"extent_alpha"', prompt)
        self.assertIn('"extent_beta"', prompt)
        self.assertIn('"extent_gamma"', prompt)
        self.assertNotIn("unrelated_shape", prompt)

    def test_length_stop_retries_one_stage_once_with_larger_budget(self):
        plan_result = ModelGenerationPlan.model_validate(
            plan_payload(("edit", "Edit", "Set the parameter."), complexity="simple")
        )
        request = StageGenerateRequest(
            context="context",
            request="Set MOVE_BODY ty.",
            plan=plan_result,
            stage=plan_result.stages[0],
        )
        result = StagePatchResponse.model_validate(
            {"stage_id": "edit", "message": "Done.", "operations": []}
        )
        with patch(
            "houdini_local_agent.service.generate_structured_response",
            side_effect=[OllamaOutputTruncatedError("truncated"), result],
        ) as mocked:
            response = generate_stage(request)
        self.assertEqual(response.result, result)
        self.assertTrue(response.length_retry_used)
        self.assertEqual(mocked.call_count, 2)
        self.assertEqual(
            mocked.call_args_list[1].kwargs["output_token_limit"],
            STAGE_PATCH_RETRY_OUTPUT_TOKEN_LIMIT,
        )

    def test_second_length_stop_is_not_validated_as_a_partial_stage(self):
        plan_result = ModelGenerationPlan.model_validate(
            plan_payload(("edit", "Edit", "Set the parameter."), complexity="simple")
        )
        request = StageGenerateRequest(
            context="context",
            request="Set MOVE_BODY ty.",
            plan=plan_result,
            stage=plan_result.stages[0],
        )
        with patch(
            "houdini_local_agent.service.generate_structured_response",
            side_effect=[OllamaOutputTruncatedError("truncated"), OllamaOutputTruncatedError("still truncated")],
        ) as mocked:
            with self.assertRaises(HTTPException) as raised:
                generate_stage(request)
        self.assertEqual(raised.exception.status_code, 502)
        self.assertEqual(raised.exception.detail["error"], "ollama_output_truncated")
        self.assertEqual(mocked.call_count, 2)

    def test_split_stage_receives_frozen_inputs_and_returns_child_stages_only(self):
        plan_result = ModelGenerationPlan.model_validate(
            plan_payload(
                ("asset", "Asset", "Create the asset."),
                ("geometry", "Add Geometry", "Create all table geometry."),
                complexity="moderate",
            )
        )
        request = StageSplitRequest(
            context="Frozen empty SOP",
            request="Create a procedural table HDA.",
            plan=plan_result,
            stage=plan_result.stages[1],
            previous_operations=[
                {"action": "create_node", "id": "asset", "node_type_name": "subnet"}
            ],
        )
        result = StageSplitResponse.model_validate(
            {
                "parent_stage_id": "geometry",
                "stages": [
                    {"id": "top", "title": "Create Top", "goal": "Create the table top."},
                    {"id": "legs", "title": "Create Legs", "goal": "Create table supports."},
                ],
            }
        )
        with patch("houdini_local_agent.service.generate_structured_response", return_value=result) as mocked:
            response = split_stage(request)
        self.assertEqual(response, result)
        self.assertEqual(mocked.call_args.kwargs["output_token_limit"], STAGE_SPLIT_OUTPUT_TOKEN_LIMIT)
        self.assertIn("Frozen empty SOP", mocked.call_args.kwargs["user_prompt"])
        self.assertIn('"id": "asset"', mocked.call_args.kwargs["user_prompt"])
        self.assertIn("exceeded both structured output budgets", mocked.call_args.kwargs["user_prompt"])

        with self.assertRaises(ValidationError):
            StageSplitResponse.model_validate(
                {
                    "parent_stage_id": "geometry",
                    "stages": [
                        {"id": "geometry", "title": "Reuse", "goal": "Not allowed."},
                        {"id": "other", "title": "Other", "goal": "Other."},
                    ],
                }
            )

    def test_followups_are_limited_and_use_executed_scene_inputs(self):
        result = FollowupResponse.model_validate(
            {
                "suggestions": [
                    {"title": "Add scale", "prompt": "Add a scale control."},
                    {"title": "Add comment", "prompt": "Document MOVE_BODY."},
                ]
            }
        )
        request = FollowupRequest(
            context="Refreshed post-execution context",
            request="Set MOVE_BODY ty to 2.5.",
            patch=[
                {
                    "action": "set_parameter",
                    "node": {"path": "MOVE_BODY"},
                    "parameter": "ty",
                    "value": 2.5,
                }
            ],
        )
        with patch("houdini_local_agent.service.generate_structured_response", return_value=result) as mocked:
            response = followups(request)
        self.assertEqual(response, result)
        self.assertIn("Refreshed post-execution context", mocked.call_args.kwargs["user_prompt"])
        with self.assertRaises(ValidationError):
            FollowupResponse.model_validate(
                {"suggestions": [{"title": str(index), "prompt": "Prompt"} for index in range(4)]}
            )


class HdaStageDependencyTests(unittest.TestCase):
    def _plan(self, *roles):
        return GenerationPlan.from_payload(hda_plan_payload(*roles))

    @staticmethod
    def _asset_operation(asset_ref="asset"):
        return {"action": "create_node", "id": asset_ref, "node_type_name": "subnet"}

    def test_general_non_hda_plan_remains_simple_and_valid(self):
        plan = GenerationPlan.from_payload(
            plan_payload(("edit", "Edit MOVE_BODY", "Set ty."), complexity="simple")
        )
        self.assertEqual(plan.stages[0].role, "general")
        self.assertEqual(validate_hda_plan_stages(plan.stages), [
            "Invalid HDA stage plan: exactly one asset_structure stage is required.",
            "Invalid HDA stage plan: exactly one hda_conversion stage is required.",
        ])

    def test_complete_hda_lifecycle_plan_is_valid_and_invalid_orders_are_rejected(self):
        valid = self._plan(
            "asset_structure",
            "internal_geometry",
            "internal_controls",
            "organization",
            "hda_conversion",
            "hda_interface",
        )
        self.assertEqual(validate_hda_plan_stages(valid.stages), [])

        cases = {
            "controls": ("asset_structure", "hda_conversion", "internal_controls", "hda_interface"),
            "geometry": ("asset_structure", "hda_conversion", "internal_geometry", "hda_interface"),
            "organization": ("asset_structure", "hda_conversion", "organization", "hda_interface"),
            "controls_after_organization": ("asset_structure", "internal_geometry", "organization", "internal_controls", "hda_conversion", "hda_interface"),
            "interface": ("asset_structure", "hda_interface", "hda_conversion"),
            "untyped_post_conversion": ("asset_structure", "hda_conversion", "general"),
            "first": ("hda_conversion", "hda_interface"),
        }
        for name, roles in cases.items():
            with self.subTest(name=name):
                self.assertTrue(validate_hda_plan_stages(self._plan(*roles).stages))

    def test_hda_plan_retry_is_once_and_surfaces_the_exact_lifecycle_error(self):
        invalid = ModelGenerationPlan.model_validate(
            hda_plan_payload(
                "asset_structure", "internal_geometry", "hda_conversion", "internal_controls", "hda_interface"
            )
        )
        valid = ModelGenerationPlan.model_validate(
            hda_plan_payload(
                "asset_structure", "internal_geometry", "internal_controls", "hda_conversion", "hda_interface"
            )
        )
        request = PlanRequest(
            context="Empty SOP",
            request="Build a reusable table HDA.",
            requirements=ModelingRequirements(create_hda=True),
            hda_environment=HdaEnvironment(default_file_extension="hdanc"),
        )
        with patch(
            "houdini_local_agent.service.generate_structured_response",
            side_effect=[invalid, valid],
        ) as mocked:
            response = plan(request)
        self.assertEqual(response.plan, valid)
        self.assertEqual(mocked.call_count, MAX_PLAN_REPAIR_ATTEMPTS + 1)
        self.assertIn(
            "internal_controls appears after hda_conversion",
            mocked.call_args_list[1].kwargs["user_prompt"],
        )

        with patch(
            "houdini_local_agent.service.generate_structured_response",
            side_effect=[invalid, invalid],
        ) as mocked:
            with self.assertRaises(HTTPException) as raised:
                plan(request)
        self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(raised.exception.detail["error"], "invalid_hda_stage_plan")
        self.assertEqual(mocked.call_count, MAX_PLAN_REPAIR_ATTEMPTS + 1)

    def test_asset_structure_captures_one_subnet_and_rejects_missing_or_ambiguous_assets(self):
        lifecycle = StagedGenerationLifecycle(
            plan=self._plan("asset_structure", "hda_conversion", "hda_interface"), requires_hda=True
        )
        self.assertTrue(
            lifecycle.accept_fragment(
                stage_id="asset_structure_0",
                operations=[self._asset_operation("procedural_table")],
                semantic_errors=[],
            )
        )
        self.assertEqual(lifecycle.hda_asset_ref, "procedural_table")

        for operations in ([], [self._asset_operation("first"), self._asset_operation("second")]):
            failed = StagedGenerationLifecycle(
                plan=self._plan("asset_structure", "hda_conversion", "hda_interface"), requires_hda=True
            )
            self.assertFalse(
                failed.accept_fragment(
                    stage_id="asset_structure_0", operations=operations, semantic_errors=[]
                )
            )
            self.assertIsNone(failed.hda_asset_ref)

    def test_asset_structure_allows_only_one_subnet_and_its_layout_or_comment(self):
        stage = GenerationStage(
            "asset", "Asset Structure", "Create the asset container.", "asset_structure"
        )
        asset = self._asset_operation("asset")
        self.assertEqual(
            validate_hda_stage_operations(
                stage=stage,
                operations=[asset],
                previous_operations=[],
                hda_asset_ref=None,
            ),
            [],
        )
        self.assertEqual(
            validate_hda_stage_operations(
                stage=stage,
                operations=[
                    asset,
                    {
                        "action": "set_node_position",
                        "node": {"ref": "asset"},
                        "position": [1.0, -2.0],
                    },
                    {
                        "action": "set_node_comment",
                        "node": {"ref": "asset"},
                        "comment": "Reusable asset container.",
                    },
                ],
                previous_operations=[],
                hda_asset_ref=None,
            ),
            [],
        )

        errors = validate_hda_stage_operations(
            stage=stage,
            operations=[
                asset,
                {
                    "action": "set_parameter",
                    "node": {"ref": "asset"},
                    "parameter": "invented_future_control",
                    "value": 2.0,
                },
            ],
            previous_operations=[],
            hda_asset_ref=None,
        )
        self.assertIn("must not use set_parameter", "\n".join(errors))
        self.assertIn("install_hda_parameter_interface after create_hda", "\n".join(errors))

    def test_internal_expressions_precede_conversion_and_interface_installs_controls(self):
        asset = self._asset_operation("asset")
        internal = {
            "action": "create_node",
            "id": "body",
            "node_type_name": "fixture_shape",
            "parent": {"ref": "asset"},
        }
        controls = GenerationStage(
            "controls", "Internal Controls", "Link future controls.", "internal_controls"
        )
        self.assertEqual(
            validate_hda_stage_operations(
                stage=controls,
                operations=[
                    {
                        "action": "set_expression",
                        "node": {"ref": "body"},
                        "parameter": "extentx",
                        "expression": "ch('../asset_extent')",
                    }
                ],
                previous_operations=[asset, internal],
                hda_asset_ref="asset",
            ),
            [],
        )

        conversion = {
            "action": "create_hda",
            "node": {"ref": "asset"},
            "type_name": "fixture_asset::1.0",
            "label": "Fixture Asset",
            "file_path": "$HIP/hdas/fixture_asset.hdanc",
        }
        interface = GenerationStage(
            "interface", "HDA Interface", "Install controls.", "hda_interface"
        )
        self.assertEqual(
            validate_hda_stage_operations(
                stage=interface,
                operations=[
                    {
                        "action": "install_hda_parameter_interface",
                        "node": {"ref": "asset"},
                        "mode": "replace",
                        "templates": [
                            {
                                "type": "float",
                                "name": "width",
                                "label": "Width",
                                "default": 1.0,
                            },
                            {
                                "type": "float",
                                "name": "depth",
                                "label": "Depth",
                                "default": 1.0,
                            },
                            {
                                "type": "float",
                                "name": "height",
                                "label": "Height",
                                "default": 1.0,
                            },
                            {
                                "type": "float",
                                "name": "top_thickness",
                                "label": "Top Thickness",
                                "default": 0.1,
                            },
                        ],
                    }
                ],
                previous_operations=[asset, internal, conversion],
                hda_asset_ref="asset",
            ),
            [],
        )

    def test_internal_parent_and_network_box_rules_use_the_frozen_asset_ref(self):
        previous = [self._asset_operation("asset")]
        geometry = GenerationStage("geometry", "Geometry", "Build inside asset.", "internal_geometry")
        self.assertEqual(
            validate_hda_stage_operations(
                stage=geometry,
                operations=[
                    {
                        "action": "create_node",
                        "id": "top",
                        "node_type_name": "box",
                        "parent": {"ref": "asset"},
                    }
                ],
                previous_operations=previous,
                hda_asset_ref="asset",
            ),
            [],
        )
        for parent in (None, {"ref": "other"}):
            operation = {"action": "create_node", "id": "top", "node_type_name": "box"}
            if parent is not None:
                operation["parent"] = parent
            with self.subTest(parent=parent):
                self.assertIn(
                    "without parent",
                    "\n".join(
                        validate_hda_stage_operations(
                            stage=geometry,
                            operations=[operation],
                            previous_operations=previous,
                            hda_asset_ref="asset",
                        )
                    ),
                )

        organization = GenerationStage("organization", "Organize", "Box internals.", "organization")
        valid_box = [
            {"action": "create_node", "id": "top", "node_type_name": "box", "parent": {"ref": "asset"}},
            {"action": "create_network_box", "id": "box", "parent": {"ref": "asset"}},
            {"action": "add_nodes_to_network_box", "box": {"ref": "box"}, "nodes": [{"ref": "top"}]},
        ]
        self.assertEqual(
            validate_hda_stage_operations(
                stage=organization,
                operations=valid_box,
                previous_operations=previous,
                hda_asset_ref="asset",
            ),
            [],
        )
        outer_box = [
            {"action": "create_network_box", "id": "box"},
            {"action": "add_nodes_to_network_box", "box": {"ref": "box"}, "nodes": [{"ref": "top"}]},
        ]
        self.assertIn(
            "not inside asset",
            "\n".join(
                validate_hda_stage_operations(
                    stage=organization,
                    operations=outer_box,
                    previous_operations=[*previous, valid_box[0]],
                    hda_asset_ref="asset",
                )
            ),
        )

    def test_conversion_interface_and_post_conversion_controls_are_role_constrained(self):
        previous = [self._asset_operation("asset")]
        conversion = GenerationStage("convert", "Convert", "Convert asset.", "hda_conversion")
        create_hda = {
            "action": "create_hda",
            "node": {"ref": "asset"},
            "type_name": "table::1.0",
            "label": "Table",
            "file_path": "$HIP/hdas/table.hdanc",
        }
        self.assertEqual(
            validate_hda_stage_operations(
                stage=conversion,
                operations=[create_hda],
                previous_operations=previous,
                hda_asset_ref="asset",
            ),
            [],
        )
        self.assertIn(
            "must not create or modify internal architecture",
            "\n".join(
                validate_hda_stage_operations(
                    stage=conversion,
                    operations=[create_hda, {"action": "create_node", "id": "top", "node_type_name": "box", "parent": {"ref": "asset"}}],
                    previous_operations=previous,
                    hda_asset_ref="asset",
                )
            ),
        )

        interface = GenerationStage("interface", "Interface", "Expose controls.", "hda_interface")
        self.assertEqual(
            validate_hda_stage_operations(
                stage=interface,
                operations=[{"action": "install_hda_parameter_interface", "node": {"ref": "asset"}, "templates": []}],
                previous_operations=[*previous, create_hda],
                hda_asset_ref="asset",
            ),
            [],
        )
        self.assertIn(
            "targets an interface other than asset",
            "\n".join(
                validate_hda_stage_operations(
                    stage=interface,
                    operations=[{"action": "install_hda_parameter_interface", "node": {"ref": "other"}, "templates": []}],
                    previous_operations=[*previous, create_hda],
                    hda_asset_ref="asset",
                )
            ),
        )

        controls = GenerationStage("controls", "Controls", "Link internals.", "internal_controls")
        errors = validate_hda_stage_operations(
            stage=controls,
            operations=[{"action": "set_expression", "node": {"ref": "top"}, "parameter": "width", "expression": "ch('../width')"}],
            previous_operations=[*previous, {"action": "create_node", "id": "top", "node_type_name": "box", "parent": {"ref": "asset"}}, create_hda],
            hda_asset_ref="asset",
        )
        self.assertTrue(errors[0].startswith("Plan lifecycle error:"), errors)

    def test_later_hda_stage_and_semantic_repair_receive_the_frozen_asset_ref(self):
        plan_result = ModelGenerationPlan.model_validate(
            hda_plan_payload("asset_structure", "internal_geometry", "hda_conversion", "hda_interface")
        )
        result = StagePatchResponse.model_validate(
            {
                "stage_id": "internal_geometry_1",
                "message": "Create the top inside the asset.",
                "operations": [
                    {
                        "action": "create_node",
                        "id": "top",
                        "node_type_name": "box",
                        "parent": {"ref": "procedural_table"},
                    }
                ],
            }
        )
        base = dict(
            context="Empty SOP",
            request="Create a table HDA.",
            requirements=ModelingRequirements(create_hda=True),
            hda_environment=HdaEnvironment(default_file_extension="hdanc"),
            plan=plan_result,
            stage=plan_result.stages[1],
            previous_operations=[self._asset_operation("procedural_table")],
            hda_asset_ref="procedural_table",
        )
        with patch("houdini_local_agent.service.generate_structured_response", return_value=result) as mocked:
            response = generate_stage(StageGenerateRequest(**base))
        self.assertEqual(response.semantic_errors, [])
        self.assertIn("procedural_table", mocked.call_args.kwargs["user_prompt"])
        self.assertIn("LOCAL HDA ASSET REFERENCE", mocked.call_args.kwargs["user_prompt"])

        bad_repair = StagePatchResponse.model_validate(
            {
                "stage_id": "internal_geometry_1",
                "message": "Incorrect conversion.",
                "operations": [
                    {
                        "action": "create_hda",
                        "node": {"ref": "procedural_table"},
                        "type_name": "table::1.0",
                        "label": "Table",
                        "file_path": "$HIP/hdas/table.hdanc",
                    }
                ],
            }
        )
        with patch("houdini_local_agent.service.generate_structured_response", return_value=bad_repair) as mocked:
            repaired = repair_stage(
                StageRepairRequest(
                    **base,
                    stage_operations=result.operations,
                    errors=["Stage role requires an internal parent."],
                )
            )
        self.assertIn("must not perform HDA conversion", "\n".join(repaired.semantic_errors))
        self.assertIn('"role": "internal_geometry"', mocked.call_args.kwargs["user_prompt"])

    def test_split_and_repairs_retain_roles_and_cannot_escape_role_constraints(self):
        lifecycle = StagedGenerationLifecycle(
            plan=self._plan("asset_structure", "internal_geometry", "hda_conversion", "hda_interface"),
            requires_hda=True,
        )
        lifecycle.accept_fragment(
            stage_id="asset_structure_0", operations=[self._asset_operation("asset")], semantic_errors=[]
        )
        lifecycle.begin_stage_split()
        lifecycle.replace_current_stage(
            parent_stage_id="internal_geometry_1",
            stages=[
                GenerationStage("top", "Top", "Create top."),
                GenerationStage("legs", "Legs", "Create legs.", "general"),
            ],
        )
        self.assertEqual([stage.role for stage in lifecycle.stages[1:3]], ["internal_geometry", "internal_geometry"])
        self.assertTrue(
            lifecycle.accept_fragment(
                stage_id="top",
                operations=[{"action": "create_node", "id": "top", "node_type_name": "box", "parent": {"ref": "asset"}}],
                semantic_errors=[],
            )
        )
        self.assertEqual(lifecycle.current_stage.role, "internal_geometry")

        plan_result = ModelGenerationPlan.model_validate(
            hda_plan_payload("asset_structure", "internal_geometry", "hda_conversion", "hda_interface")
        )
        invalid_repair = StagePatchResponse.model_validate(
            {"stage_id": "internal_geometry_1", "message": "Bad repair.", "operations": [{
                "action": "create_hda", "node": {"ref": "asset"}, "type_name": "table::1.0", "label": "Table", "file_path": "$HIP/hdas/table.hdanc"
            }]}
        )
        request = StageBridgeRepairRequest(
            context="Empty SOP",
            request="Create a table HDA.",
            requirements=ModelingRequirements(create_hda=True),
            hda_environment=HdaEnvironment(default_file_extension="hdanc"),
            plan=plan_result,
            stage=plan_result.stages[1],
            previous_operations=[self._asset_operation("asset")],
            hda_asset_ref="asset",
            stage_operations=[{"action": "create_node", "id": "top", "node_type_name": "polygons", "parent": {"ref": "asset"}}],
            errors=[BridgeCheckDiagnostic(operation_index=1, message="Bad type")],
        )
        with patch("houdini_local_agent.service.generate_structured_response", return_value=invalid_repair):
            response = repair_stage_bridge(request)
        self.assertIn("must not perform HDA conversion", "\n".join(response.semantic_errors))

    def test_service_normalizes_split_children_to_the_parent_role(self):
        plan_result = ModelGenerationPlan.model_validate(
            hda_plan_payload("asset_structure", "internal_geometry", "hda_conversion", "hda_interface")
        )
        split_result = StageSplitResponse.model_validate(
            {
                "parent_stage_id": "internal_geometry_1",
                "stages": [
                    {"id": "top", "title": "Top", "goal": "Create the top.", "role": "internal_geometry"},
                    {"id": "top_controls", "title": "Top controls", "goal": "Set top controls.", "role": "internal_controls"},
                ],
            }
        )
        request = StageSplitRequest(
            context="Empty SOP",
            request="Create a table HDA.",
            requirements=ModelingRequirements(create_hda=True),
            hda_environment=HdaEnvironment(default_file_extension="hdanc"),
            plan=plan_result,
            stage=plan_result.stages[1],
            previous_operations=[self._asset_operation("asset")],
            hda_asset_ref="asset",
        )
        with patch("houdini_local_agent.service.generate_structured_response", return_value=split_result):
            response = split_stage(request)
        self.assertEqual([child.role for child in response.stages], ["internal_geometry", "internal_geometry"])


class StagedPanelSourceTests(unittest.TestCase):
    def test_staged_implementation_is_parked_outside_normal_generate_without_auto_execution(self):
        source = PANEL_PATH.read_text(encoding="utf-8")
        generate_method = source.split("    def _generate", 1)[1].split(
            "    def _capture_generated_patch_context", 1
        )[0]

        self.assertIn('QtCore.QUrl("%s/generate" % LOCAL_AGENT_URL)', generate_method)
        self.assertNotIn('QtCore.QUrl("%s/plan" % LOCAL_AGENT_URL)', generate_method)
        self.assertNotIn("_handle_plan_reply(", generate_method)
        self.assertIn('endpoint="generate-stage"', source)
        self.assertIn('endpoint="repair-stage"', source)
        self.assertIn('"%s/repair-stage-bridge" % LOCAL_AGENT_URL', source)
        self.assertIn('"%s/split-stage" % LOCAL_AGENT_URL', source)
        self.assertIn("_is_output_truncated_error", source)
        self.assertIn("_start_stage_split", source)
        self.assertIn("_handle_stage_split_reply", source)
        self.assertIn("_start_stage_bridge_repair", source)
        self.assertIn("extract_bridge_check_diagnostics", source)
        self.assertIn("affected_planned_sop_type_names", source)
        self.assertIn("discover_many", source)
        self.assertIn('"houdini_capabilities"', source)
        self.assertIn("Create-HDA proposal needs attention.", source)
        self.assertIn("_is_invalid_hda_stage_plan_error", source)
        self.assertIn("_finalize_staged_generation", source)
        self.assertIn('QtWidgets.QGroupBox("Next ideas")', source)
        self.assertIn("_populate_followup_request", source)
        self.assertIn("self.request_editor.setPlainText(prompt)", source)
        self.assertNotIn("self._schedule_execute()", source)
        self.assertNotIn('QPushButton("Next")', source)


if __name__ == "__main__":
    unittest.main()
