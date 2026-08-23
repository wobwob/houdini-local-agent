import unittest

from houdini_local_agent.context_export import export_selected_upstream_context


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

    def test_requires_a_selected_node(self):
        with self.assertRaisesRegex(RuntimeError, "Select a node"):
            export_selected_upstream_context(
                inspect_selected_nodes=lambda: {"selected_nodes": []},
                resolve_node=lambda _path: None,
                inspect_upstream_network=lambda _node: {},
                format_context=lambda _context: "",
            )


if __name__ == "__main__":
    unittest.main()
