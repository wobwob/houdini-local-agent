import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from houdini_local_agent.models import AgentResponse, IntentReviewResponse
from houdini_local_agent.ollama import (
    OLLAMA_INFERENCE_KEEP_ALIVE,
    OllamaOutputTruncatedError,
    StructuredOutputInvalidError,
    generate_patch,
    generate_structured_response,
)
from houdini_local_agent.service import GenerateRequest, RepairRequest, ReviewRequest, generate, repair, review


REPOSITORY_ROOT = Path(__file__).parents[1]
PANEL_PATH = REPOSITORY_ROOT / "src" / "houdini_local_agent" / "panel.py"
MANAGER_PATH = REPOSITORY_ROOT / "src" / "houdini_local_agent" / "service_manager.py"


class _Response:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class OllamaStructuredOutputTests(unittest.TestCase):
    def test_every_structured_inference_request_uses_named_request_level_keep_alive(self):
        with patch(
            "houdini_local_agent.ollama.httpx.post",
            return_value=_Response(
                {"message": {"content": '{"message": "Done.", "patch": []}'}}
            ),
        ) as post:
            generate_structured_response(
                system_prompt="system",
                user_prompt="user",
                response_model=AgentResponse,
            )

        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["keep_alive"], OLLAMA_INFERENCE_KEEP_ALIVE)
        self.assertEqual(payload["keep_alive"], "60s")

    def test_done_reason_length_is_classified_before_partial_json_validation(self):
        with patch(
            "houdini_local_agent.ollama.httpx.post",
            return_value=_Response(
                {
                    "done_reason": "length",
                    "message": {"content": '{"message": "partial"'},
                }
            ),
        ):
            with self.assertRaises(OllamaOutputTruncatedError) as raised:
                generate_structured_response(
                    system_prompt="system",
                    user_prompt="user",
                    response_model=AgentResponse,
                    output_token_limit=123,
                )

        self.assertEqual(raised.exception.error_code, "ollama_output_truncated")

    def test_truncated_json_is_reported_as_structured_output_invalid_without_model_text(self):
        with patch(
            "houdini_local_agent.ollama.httpx.post",
            return_value=_Response({"message": {"content": '{"message": "partial"'}}),
        ):
            with self.assertRaises(StructuredOutputInvalidError) as raised:
                generate_structured_response(
                    system_prompt="system",
                    user_prompt="user",
                    response_model=AgentResponse,
                )

        self.assertEqual(raised.exception.error_code, "structured_output_invalid")
        self.assertIn("Invalid JSON", str(raised.exception))
        self.assertNotIn("partial", raised.exception.log_detail)

    def test_patch_generation_disables_qwen_thinking_for_schema_only_output(self):
        expected = AgentResponse.model_validate({"message": "Done.", "patch": []})
        with patch(
            "houdini_local_agent.ollama.generate_structured_response",
            return_value=expected,
        ) as call:
            result = generate_patch(system_prompt="system", user_prompt="user")

        self.assertEqual(result, expected)
        self.assertFalse(call.call_args.kwargs["think"])


class EndpointErrorModelTests(unittest.TestCase):
    def _assert_known_model_failure(self, endpoint, request, dependency):
        failure = StructuredOutputInvalidError(
            "Ollama returned structured output that did not match the required schema: Invalid JSON."
        )
        with patch(dependency, side_effect=failure):
            with self.assertLogs("houdini_local_agent.service", level="WARNING") as logs:
                with self.assertRaises(HTTPException) as raised:
                    endpoint(request)

        self.assertEqual(raised.exception.status_code, 502)
        self.assertEqual(
            raised.exception.detail,
            {
                "error": "structured_output_invalid",
                "message": str(failure),
            },
        )
        self.assertIn("failure_category=structured_output_invalid", "\n".join(logs.output))

    def test_generate_repair_and_review_return_a_safe_502_category(self):
        self._assert_known_model_failure(
            generate,
            GenerateRequest(context="context", request="request"),
            "houdini_local_agent.service.generate_patch",
        )
        self._assert_known_model_failure(
            repair,
            RepairRequest(
                context="context",
                request="request",
                patch=[],
                check_error="Bridge Check failed.",
            ),
            "houdini_local_agent.service.generate_structured_response",
        )
        self._assert_known_model_failure(
            review,
            ReviewRequest(
                context="context",
                request="request",
                patch=[],
                houdini_check_passed=True,
            ),
            "houdini_local_agent.service.generate_structured_response",
        )

    def test_unexpected_endpoint_error_is_logged_and_returns_a_safe_500(self):
        with patch(
            "houdini_local_agent.service.generate_patch", side_effect=RuntimeError("unexpected")
        ):
            with self.assertLogs("houdini_local_agent.service", level="ERROR") as logs:
                with self.assertRaises(HTTPException) as raised:
                    generate(GenerateRequest(context="context", request="request"))

        self.assertEqual(raised.exception.status_code, 500)
        self.assertEqual(raised.exception.detail["error"], "internal_service_error")
        self.assertIn("failure_category=internal_service_error", "\n".join(logs.output))


class PanelServiceHealthBoundaryTests(unittest.TestCase):
    def test_http_operation_failures_remain_operation_failures(self):
        source = PANEL_PATH.read_text(encoding="utf-8")

        for handler in (
            "_handle_generate_reply",
            "_handle_repair_reply",
            "_handle_review_reply",
        ):
            body = source.split("    def %s" % handler, 1)[1].split("\n    def ", 1)[0]
            self.assertIn("status = _http_status(reply)", body)
            self.assertIn("if status is None:", body)
            self.assertIn("self._set_service_unavailable()", body)
            self.assertLess(body.index("if status is None:"), body.index("self._set_service_unavailable()"))

        self.assertIn("def _operation_error_message", source)
        self.assertIn("if status is not None:", source.split("def _operation_error_message", 1)[1])

    def test_start_service_rechecks_health_before_process_launch_and_preserves_external_ownership(self):
        source = MANAGER_PATH.read_text(encoding="utf-8")
        start_body = source.split("    def start_service", 1)[1].split("\n    def _launch_service", 1)[0]

        self.assertIn("self._start_after_health_check = True", start_body)
        self.assertIn("self.refresh_health()", start_body)
        self.assertNotIn("QtCore.QProcess(", start_body)
        self.assertIn("if start_after_health_check:", source)
        self.assertIn("Service ownership: External", source)
        self.assertIn("state=\"ready\"", source)
        self.assertNotIn("fuser", source)
        self.assertNotIn("pkill", source)


if __name__ == "__main__":
    unittest.main()
