import unittest
from unittest.mock import patch

from houdini_local_agent.models import AgentResponse
from houdini_local_agent.prompts import REPAIR_SYSTEM_PROMPT
from houdini_local_agent.service import RepairRequest, repair


class RepairServiceTests(unittest.TestCase):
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
        )

        with patch("houdini_local_agent.service.generate_patch", return_value=repaired_result) as generate_patch:
            response = repair(request)

        self.assertEqual(response.semantic_errors, [])
        self.assertEqual(response.result.patch[1].node.ref, "scale_body")
        arguments = generate_patch.call_args.kwargs
        self.assertEqual(arguments["system_prompt"], REPAIR_SYSTEM_PROMPT)
        self.assertIn("BODY [Sop/box]", arguments["user_prompt"])
        self.assertIn("Insert SCALE_BODY.", arguments["user_prompt"])
        self.assertIn('"path": "SCALE_BODY"', arguments["user_prompt"])
        self.assertIn(check_error, arguments["user_prompt"])


if __name__ == "__main__":
    unittest.main()
