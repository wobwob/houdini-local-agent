import unittest

from houdini_local_agent.bridge_check import (
    CHECK_LABEL,
    EXECUTE_LABEL,
    CONTEXT_CHANGED_MESSAGE,
    HoudiniContextChangedError,
    capture_generated_patch_context,
    resolve_guarded_execution_root,
    run_bridge_check,
    run_manual_execute,
)


class BridgeCheckTests(unittest.TestCase):
    def test_captures_and_guards_the_current_network(self):
        parent = object()
        context = {"current_network": {"path": "/obj/geo1", "type_category": "Sop"}}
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
        self.assertEqual(generated_context.network_category, "Sop")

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

    def test_manual_execute_runs_final_dry_run_then_one_real_execute_for_exact_patch(self):
        parents = [object(), object()]
        patch = [{"action": "set_parameter", "parameter": "ty", "value": 2.5}]
        calls = []

        def resolve_execution_root():
            return parents[len(calls)]

        def execute_operations(received_parent, received_patch, **kwargs):
            calls.append((received_parent, received_patch, kwargs))
            return {
                "success": True,
                "operations_requested": received_patch,
                "operations_completed": [{"action": "set_parameter"}],
                "errors": [],
            }

        result = run_manual_execute(
            patch=patch,
            resolve_execution_root=resolve_execution_root,
            execute_operations=execute_operations,
        )

        self.assertTrue(result.preflight_result["success"])
        self.assertTrue(result.execution_result["success"])
        self.assertEqual(len(calls), 2)
        self.assertIs(calls[0][0], parents[0])
        self.assertIs(calls[1][0], parents[1])
        self.assertIs(calls[0][1], patch)
        self.assertIs(calls[1][1], patch)
        self.assertEqual(calls[0][2], {"label": CHECK_LABEL, "dry_run": True})
        self.assertEqual(calls[1][2], {"label": EXECUTE_LABEL, "dry_run": False})

    def test_failed_final_dry_run_never_invokes_real_execute(self):
        patch = [{"action": "set_parameter", "parameter": "missing", "value": 2.5}]
        calls = []

        def execute_operations(received_parent, received_patch, **kwargs):
            calls.append((received_parent, received_patch, kwargs))
            return {
                "success": False,
                "operations_requested": received_patch,
                "operations_completed": [],
                "errors": [{"message": "missing parameter"}],
            }

        result = run_manual_execute(
            patch=patch,
            resolve_execution_root=object,
            execute_operations=execute_operations,
        )

        self.assertFalse(result.preflight_result["success"])
        self.assertIsNone(result.execution_result)
        self.assertEqual(len(calls), 1)
        self.assertIs(calls[0][1], patch)
        self.assertEqual(calls[0][2], {"label": CHECK_LABEL, "dry_run": True})

    def test_context_change_between_final_check_and_execute_blocks_mutation(self):
        patch = [{"action": "set_parameter", "parameter": "ty", "value": 2.5}]
        calls = []
        roots = [object()]

        def resolve_execution_root():
            if roots:
                return roots.pop()
            raise HoudiniContextChangedError("context changed")

        def execute_operations(received_parent, received_patch, **kwargs):
            calls.append((received_parent, received_patch, kwargs))
            return {"success": True, "operations_requested": received_patch, "errors": []}

        with self.assertRaisesRegex(HoudiniContextChangedError, "context changed"):
            run_manual_execute(
                patch=patch,
                resolve_execution_root=resolve_execution_root,
                execute_operations=execute_operations,
            )

        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][2], {"label": CHECK_LABEL, "dry_run": True})


if __name__ == "__main__":
    unittest.main()
