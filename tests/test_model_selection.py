import unittest
from pathlib import Path
from unittest.mock import patch

from houdini_local_agent.bridge_check import GeneratedPatchContext
from houdini_local_agent.check_state import CheckLifecycle
from houdini_local_agent.models import AgentResponse, IntentReviewResponse
from houdini_local_agent.ollama import (
    DIRECT_BRIDGE_REPAIR_OUTPUT_TOKEN_LIMIT,
    DIRECT_BRIDGE_REPAIR_RETRY_OUTPUT_TOKEN_LIMIT,
    OLLAMA_TAGS_URL,
    OllamaOutputTruncatedError,
    list_installed_models,
)
from houdini_local_agent.presentation import (
    build_local_models_display,
    choose_local_model,
)
from houdini_local_agent.service import (
    GenerateRequest,
    RepairRequest,
    ReviewRequest,
    generate,
    local_models,
    repair,
    review,
)


PANEL_PATH = Path(__file__).parents[1] / "src" / "houdini_local_agent" / "panel.py"
OLLAMA_PATH = Path(__file__).parents[1] / "src" / "houdini_local_agent" / "ollama.py"


class _TagsResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class LocalModelDiscoveryTests(unittest.TestCase):
    def test_parses_only_representative_local_api_tags_names(self):
        payload = {
            "models": [
                {"name": "qwen3.5:9b", "size": 1},
                {"name": "qwen3:14b", "size": 2},
                {"name": "qwen3.5:27b", "size": 3},
                {"name": "qwen3:14b"},
                {"digest": "missing-name"},
            ]
        }
        with patch(
            "houdini_local_agent.ollama.httpx.get", return_value=_TagsResponse(payload)
        ) as get:
            models = list_installed_models()

        self.assertEqual(models, ["qwen3.5:9b", "qwen3:14b", "qwen3.5:27b"])
        self.assertEqual(get.call_args.args[0], OLLAMA_TAGS_URL)

    def test_model_inventory_is_local_tags_only_not_a_hard_coded_catalog(self):
        with patch(
            "houdini_local_agent.ollama.httpx.get",
            return_value=_TagsResponse({"models": [{"name": "locally-added:1"}]}),
        ):
            self.assertEqual(list_installed_models(), ["locally-added:1"])

        source = OLLAMA_PATH.read_text(encoding="utf-8")
        discovery = source.split("def list_installed_models", 1)[1].split(
            "def generate_structured_response", 1
        )[0]
        self.assertIn("OLLAMA_TAGS_URL", discovery)
        self.assertNotIn("/api/pull", discovery)
        self.assertNotIn("ollama.com", discovery)

    def test_service_models_endpoint_returns_only_installed_names(self):
        with patch(
            "houdini_local_agent.service.list_installed_models",
            return_value=["locally-added:1"],
        ):
            response = local_models()

        self.assertEqual(response.models, ["locally-added:1"])


class ModelSelectionTests(unittest.TestCase):
    def test_persisted_installed_model_wins_over_default(self):
        self.assertEqual(
            choose_local_model(
                ["qwen3.5:9b", "qwen3:14b"],
                persisted_model="qwen3:14b",
                default_model="qwen3.5:9b",
            ),
            "qwen3:14b",
        )

    def test_missing_persisted_model_falls_back_to_default_then_first(self):
        self.assertEqual(
            choose_local_model(
                ["qwen3:14b", "qwen3.5:27b"],
                persisted_model="gone:1",
                default_model="qwen3.5:27b",
            ),
            "qwen3.5:27b",
        )
        self.assertEqual(
            choose_local_model(
                ["qwen3:14b"], persisted_model="gone:1", default_model="also-gone:1"
            ),
            "qwen3:14b",
        )
        self.assertIsNone(
            choose_local_model([], persisted_model="gone:1", default_model="also-gone:1")
        )

    def test_display_refuses_non_local_or_duplicate_model_names(self):
        with self.assertRaises(ValueError):
            build_local_models_display(
                {"models": ["local:1", "local:1"], "default_model": "local:1"}
            )

    def test_panel_selector_is_non_editable_and_generate_requires_a_local_model(self):
        source = PANEL_PATH.read_text(encoding="utf-8")
        self.assertIn("self.model_selector.setEditable(False)", source)
        self.assertIn("self.model_selector.addItems(self._installed_models)", source)
        self.assertIn("not busy and self._service_available and self._selected_model is not None", source)
        self.assertIn("No local Ollama models are installed", source)
        self.assertNotIn("/api/pull", source)

    def test_proposal_model_is_frozen_until_the_next_generate(self):
        lifecycle = CheckLifecycle()
        lifecycle.begin_generation()
        lifecycle.record_generated_patch(
            [],
            GeneratedPatchContext("/obj/geo1"),
            original_context="Empty SOP network",
            original_request="Create a Box.",
            original_model="qwen3:14b",
        )
        self.assertEqual(lifecycle.original_model, "qwen3:14b")

        lifecycle.record_repaired_patch([])
        self.assertEqual(lifecycle.original_model, "qwen3:14b")

        lifecycle.begin_generation()
        lifecycle.record_generated_patch(
            [],
            GeneratedPatchContext("/obj/geo1"),
            original_context="Empty SOP network",
            original_request="Create a Box.",
            original_model="qwen3.5:27b",
        )
        self.assertEqual(lifecycle.original_model, "qwen3.5:27b")


class ExplicitModelServiceTests(unittest.TestCase):
    def setUp(self):
        self.patch_result = AgentResponse.model_validate(
            {"message": "PATCH", "patch": []}
        )

    def test_generate_and_all_repair_paths_keep_the_requested_model(self):
        with patch(
            "houdini_local_agent.service.generate_patch", return_value=self.patch_result
        ) as generated:
            generate(
                GenerateRequest(
                    context="Empty SOP network", request="Create a Box.", model="qwen3:14b"
                )
            )
            repair(
                RepairRequest(
                    context="Empty SOP network",
                    request="Repair.",
                    patch=[],
                    model="qwen3:14b",
                    feedback={"source": "local_semantic_validation", "errors": ["bad ref"]},
                )
            )
            repair(
                RepairRequest(
                    context="Empty SOP network",
                    request="Repair.",
                    patch=[],
                    model="qwen3:14b",
                    feedback={
                        "source": "intent_review",
                        "houdini_check_passed": True,
                        "intent_review": {
                            "passed": False,
                            "summary": "Missing requirement.",
                            "issues": [{"category": "missing_requirement", "message": "Add it."}],
                        },
                    },
                )
            )

        self.assertEqual(generated.call_count, 3)
        self.assertEqual(
            [call.kwargs["model"] for call in generated.call_args_list],
            ["qwen3:14b", "qwen3:14b", "qwen3:14b"],
        )

    def test_bridge_repair_and_its_single_expanded_retry_keep_the_requested_model(self):
        with patch(
            "houdini_local_agent.service.generate_structured_response",
            side_effect=[OllamaOutputTruncatedError("truncated"), self.patch_result],
        ) as generated:
            response = repair(
                RepairRequest(
                    context="Empty SOP network",
                    request="Repair.",
                    patch=[],
                    model="qwen3:14b",
                    feedback={"source": "bridge_check", "check_error": "Parameter missing."},
                )
            )

        self.assertIsNotNone(response.bridge_repair_output_retry)
        self.assertEqual(generated.call_count, 2)
        self.assertEqual(
            [call.kwargs["model"] for call in generated.call_args_list],
            ["qwen3:14b", "qwen3:14b"],
        )
        self.assertEqual(
            [call.kwargs["output_token_limit"] for call in generated.call_args_list],
            [DIRECT_BRIDGE_REPAIR_OUTPUT_TOKEN_LIMIT, DIRECT_BRIDGE_REPAIR_RETRY_OUTPUT_TOKEN_LIMIT],
        )
        self.assertTrue(all(call.kwargs["think"] is False for call in generated.call_args_list))

    def test_review_keeps_the_requested_model_and_existing_review_budget(self):
        review_result = IntentReviewResponse.model_validate(
            {"passed": True, "summary": "Complete.", "issues": []}
        )
        with patch(
            "houdini_local_agent.service.generate_structured_response",
            return_value=review_result,
        ) as generated:
            review(
                ReviewRequest(
                    context="Empty SOP network",
                    request="Create a Box.",
                    patch=[],
                    houdini_check_passed=True,
                    model="qwen3:14b",
                )
            )

        self.assertEqual(generated.call_args.kwargs["model"], "qwen3:14b")
        self.assertEqual(generated.call_args.kwargs["output_token_limit"], 900)
        self.assertFalse(generated.call_args.kwargs["think"])


if __name__ == "__main__":
    unittest.main()
