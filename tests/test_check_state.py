import unittest

from houdini_local_agent.bridge_check import GeneratedPatchContext
from houdini_local_agent.check_state import CheckLifecycle


class CheckLifecycleTests(unittest.TestCase):
    def test_check_is_disabled_until_a_patch_is_generated(self):
        lifecycle = CheckLifecycle()

        self.assertFalse(lifecycle.can_check)
        self.assertEqual(lifecycle.houdini_check_text, "Not run")

        lifecycle.record_generated_patch([], GeneratedPatchContext("/obj/geo1"))

        self.assertTrue(lifecycle.can_check)
        self.assertEqual(lifecycle.houdini_check_text, "Not run")

    def test_new_generation_clears_the_prior_check_result(self):
        lifecycle = CheckLifecycle()
        lifecycle.record_generated_patch([], GeneratedPatchContext("/obj/geo1"))
        lifecycle.record_check_result("✓ Preflight passed")

        lifecycle.begin_generation()

        self.assertFalse(lifecycle.can_check)
        self.assertEqual(lifecycle.houdini_check_text, "Not run")

    def test_context_change_requires_a_new_generation(self):
        lifecycle = CheckLifecycle()
        lifecycle.record_generated_patch([], GeneratedPatchContext("/obj/geo1"))

        lifecycle.invalidate_for_context_change("The Houdini context changed.")

        self.assertFalse(lifecycle.can_check)
        self.assertEqual(lifecycle.houdini_check_text, "The Houdini context changed.")


if __name__ == "__main__":
    unittest.main()
