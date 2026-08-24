import json
from pathlib import Path
import unittest

from houdini_local_agent.houdini_capabilities import (
    InstalledSopCapabilityDiscovery,
    affected_planned_sop_type_names,
    capability_summary,
)


MODULE_PATH = (
    Path(__file__).parents[1]
    / "src"
    / "houdini_local_agent"
    / "houdini_capabilities.py"
)


class _FakeEnum:
    def __init__(self, name):
        self._name = name

    def name(self):
        return self._name


class _FakeTemplate:
    def __init__(self, name, label, components, naming_scheme="Base1", template_type="Float"):
        self._name = name
        self._label = label
        self._components = components
        self._naming_scheme = naming_scheme
        self._template_type = template_type

    def name(self):
        return self._name

    def label(self):
        return self._label

    def numComponents(self):
        return self._components

    def namingScheme(self):
        return _FakeEnum(self._naming_scheme)

    def type(self):
        return _FakeEnum(self._template_type)


class _FakeTemplateGroup:
    def __init__(self, templates):
        self.templates = tuple(templates)
        self.inspection_count = 0

    def entriesWithoutFolders(self):
        self.inspection_count += 1
        return self.templates


class _FakeNodeType:
    def __init__(self, name, templates):
        self._name = name
        self.group = _FakeTemplateGroup(templates)

    def name(self):
        return self._name

    def description(self):
        return "Fixture Operator"

    def parmTemplateGroup(self):
        return self.group


class _FakeCategory:
    def __init__(self, node_types):
        self._node_types = node_types
        self.lookup_count = 0

    def nodeTypes(self):
        self.lookup_count += 1
        return self._node_types


class InstalledHoudiniCapabilityTests(unittest.TestCase):
    def setUp(self):
        self.node_type = _FakeNodeType(
            "fixture_shape",
            [
                _FakeTemplate("extent", "Extent", 3, "XYZW"),
                _FakeTemplate("segments", "Segments", 1, template_type="Int"),
            ],
        )
        self.category = _FakeCategory({"fixture_shape": self.node_type})
        self.discovery = InstalledSopCapabilityDiscovery(lambda: self.category)

    def test_exact_sop_lookup_returns_plain_serializable_tuple_metadata(self):
        result = self.discovery.discover("fixture_shape")

        self.assertTrue(result.exists)
        self.assertEqual(result.requested_type_name, "fixture_shape")
        self.assertEqual(result.actual_type_name, "fixture_shape")
        self.assertEqual(result.category, "Sop")
        self.assertEqual(
            result.parameter_tuples[0].component_names,
            ("extentx", "extenty", "extentz"),
        )
        payload = result.to_dict()
        self.assertEqual(json.loads(json.dumps(payload)), payload)
        self.assertEqual(
            capability_summary(result),
            "fixture_shape — 2 parameter tuples inspected",
        )

    def test_missing_exact_type_reports_exists_false_without_suggestions(self):
        result = self.discovery.discover("not_installed")

        self.assertFalse(result.exists)
        self.assertIsNone(result.actual_type_name)
        self.assertEqual(result.parameter_tuples, ())

    def test_session_cache_prevents_repeated_type_or_template_inspection(self):
        first = self.discovery.discover("fixture_shape")
        second = self.discovery.discover("fixture_shape")

        self.assertIs(first, second)
        self.assertEqual(self.category.lookup_count, 1)
        self.assertEqual(self.node_type.group.inspection_count, 1)

    def test_helper_source_has_no_houdini_mutation_or_persistence_surface(self):
        source = MODULE_PATH.read_text(encoding="utf-8")

        self.assertNotIn("import hou", source)
        self.assertNotIn("from pydantic", source.lower())
        self.assertNotIn("import pydantic", source.lower())
        self.assertNotIn("createNode(", source)
        self.assertNotIn("setParmTemplateGroup(", source)
        self.assertNotIn("QSettings", source)
        self.assertNotIn("Path(", source)
        self.assertNotIn("open(", source)

    def test_bridge_operation_maps_only_the_affected_planned_type(self):
        operations = [
            {
                "action": "create_node",
                "id": "affected",
                "node_type_name": "fixture_shape",
            },
            {
                "action": "create_node",
                "id": "unrelated",
                "node_type_name": "other_shape",
            },
            {
                "action": "set_parameter",
                "node": {"ref": "affected"},
                "parameter": "wrong_component",
                "value": 2.0,
            },
        ]

        self.assertEqual(
            affected_planned_sop_type_names(operations, [2]),
            ["fixture_shape"],
        )
        self.assertEqual(
            affected_planned_sop_type_names(operations, [1]),
            ["other_shape"],
        )


if __name__ == "__main__":
    unittest.main()
