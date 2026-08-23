import unittest

from houdini_local_agent.bridge_check import (
    CHECK_LABEL,
    CONTEXT_CHANGED_MESSAGE,
    HoudiniContextChangedError,
    capture_generated_patch_context,
    resolve_guarded_execution_root,
    run_bridge_check,
)


class BridgeCheckTests(unittest.TestCase):
    def test_captures_and_guards_the_current_network(self):
        parent = object()
        context = {"current_network": {"path": "/obj/geo1"}}
        generated_context = capture_generated_patch_context(
            inspect_current_context=lambda: context,
            resolve_node=lambda path: parent if path == "/obj/geo1" else None,
        )

        resolved = resolve_guarded_execution_root(
            generated_context,
            inspect_current_context=lambda: context,
            resolve_node=lambda path: parent if path == "/obj/geo1" else None,
        )

        self.assertIs(resolved, parent)

    def test_rejects_check_in_a_different_current_network(self):
        generated_context = capture_generated_patch_context(
            inspect_current_context=lambda: {"current_network": {"path": "/obj/geo1"}},
            resolve_node=lambda _path: object(),
        )

        with self.assertRaisesRegex(HoudiniContextChangedError, CONTEXT_CHANGED_MESSAGE):
            resolve_guarded_execution_root(
                generated_context,
                inspect_current_context=lambda: {"current_network": {"path": "/obj/geo2"}},
                resolve_node=lambda _path: object(),
            )

    def test_passes_the_exact_patch_to_classic_bridge_dry_run(self):
        parent = object()
        patch = [{"action": "set_parameter", "node": {"path": "MOVE_BODY"}, "parameter": "ty", "value": 2.5}]
        calls = []

        def execute_operations(received_parent, received_patch, **kwargs):
            calls.append((received_parent, received_patch, kwargs))
            return {"success": True, "operations_requested": received_patch, "errors": []}

        result = run_bridge_check(
            parent=parent,
            patch=patch,
            execute_operations=execute_operations,
        )

        self.assertTrue(result["success"])
        self.assertEqual(calls[0][0], parent)
        self.assertIs(calls[0][1], patch)
        self.assertEqual(calls[0][2], {"label": CHECK_LABEL, "dry_run": True})


if __name__ == "__main__":
    unittest.main()
