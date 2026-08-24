import unittest

from houdini_local_agent.context_export import (
    export_current_network_context,
    export_selected_upstream_context,
)


class SelectedUpstreamContextTests(unittest.TestCase):
    def test_uses_classic_bridge_read_only_export_chain(self):
        calls: list[tuple[str, object]] = []
        node = object()

        def inspect_selected_nodes():
            calls.append(("inspect_selected_nodes", None))
            return {"selected_nodes": [{"path": "/obj/geo1/OUT_BODY"}]}

        def resolve_node(path):
            calls.append(("resolve_node", path))
            return node

        def inspect_upstream_network(value):
            calls.append(("inspect_upstream_network", value))
            return {"nodes": [{"path": "/obj/geo1/BOX"}]}

        def format_context(value):
            calls.append(("format_context", value))
            return "Houdini network context"

        result = export_selected_upstream_context(
            inspect_selected_nodes=inspect_selected_nodes,
            resolve_node=resolve_node,
            inspect_upstream_network=inspect_upstream_network,
            format_context=format_context,
        )

        self.assertEqual(result, "Houdini network context")
        self.assertEqual(
            calls,
            [
                ("inspect_selected_nodes", None),
                ("resolve_node", "/obj/geo1/OUT_BODY"),
                ("inspect_upstream_network", node),
                ("format_context", {"nodes": [{"path": "/obj/geo1/BOX"}]}),
            ],
        )

    def test_requires_a_selected_node_and_suggests_current_network(self):
        with self.assertRaisesRegex(RuntimeError, "Current Network"):
            export_selected_upstream_context(
                inspect_selected_nodes=lambda: {"selected_nodes": []},
                resolve_node=lambda _path: None,
                inspect_upstream_network=lambda _node: {},
                format_context=lambda _context: "",
            )


class CurrentNetworkContextTests(unittest.TestCase):
    def test_empty_current_network_exports_without_selection_or_mutation(self):
        calls: list[tuple[str, object]] = []
        inspected_context = {
            "current_network": {"path": "/obj/LOCAL_AGENT"},
            "display_node": None,
            "render_node": None,
            "nodes": [],
        }

        def inspect_current_network():
            calls.append(("inspect_current_network", None))
            return inspected_context

        def format_context(value):
            calls.append(("format_context", value))
            return "Houdini network context\n\nCurrent network: /obj/LOCAL_AGENT"

        result = export_current_network_context(
            inspect_current_network=inspect_current_network,
            format_context=format_context,
        )

        self.assertEqual(
            calls,
            [
                ("inspect_current_network", None),
                ("format_context", inspected_context),
            ],
        )
        self.assertIn("Current SOP container: /obj/LOCAL_AGENT", result)
        self.assertIn("Network type: SOP", result)
        self.assertIn("Nodes: 0", result)
        self.assertIn("Display node: none", result)
        self.assertIn("Render node: none", result)
        self.assertIn("The current SOP network is empty.", result)

    def test_current_network_keeps_existing_children_in_classic_formatted_context(self):
        result = export_current_network_context(
            inspect_current_network=lambda: {
                "current_network": {"path": "/obj/LOCAL_AGENT"},
                "display_node": {"path": "/obj/LOCAL_AGENT/OUT"},
                "render_node": None,
                "nodes": [{"path": "/obj/LOCAL_AGENT/BOX"}],
            },
            format_context=lambda _context: "Classic formatted current network",
        )

        self.assertIn("Classic formatted current network", result)
        self.assertIn("Nodes: 1", result)
        self.assertNotIn("The current SOP network is empty.", result)
        self.assertIn("Render node: none", result)


if __name__ == "__main__":
    unittest.main()
