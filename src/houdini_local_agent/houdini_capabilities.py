"""Bounded read-only metadata discovery for installed Houdini SOP types.

This module deliberately has no ``hou`` or Pydantic dependency.  The panel
injects Houdini's SOP category provider, while tests can supply small stand-ins.
No nodes are instantiated: all metadata comes from node type definitions and
their parameter template groups.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from difflib import SequenceMatcher
import re
from typing import Any


MAX_DISCOVERED_NODE_TYPES = 8
MAX_PARAMETER_TUPLES_PER_TYPE = 256
MAX_COMPONENTS_PER_TUPLE = 16
MAX_OPERATOR_CANDIDATES = 5


# These are the generic component suffixes defined by hou.parmNamingScheme.
# They describe tuple naming, never operator-specific parameter aliases.
_NAMING_SCHEME_SUFFIXES: dict[str, tuple[str, ...] | None] = {
    "Base1": None,
    "XYZW": ("x", "y", "z", "w"),
    "XYWH": ("x", "y", "w", "h"),
    "UVW": ("u", "v", "w"),
    "RGBA": ("r", "g", "b", "a"),
    "MinMax": ("min", "max"),
    "MaxMin": ("max", "min"),
    "StartEnd": ("start", "end"),
    "BeginEnd": ("begin", "end"),
}


@dataclass(frozen=True)
class InstalledParameterTuple:
    """Plain JSON-compatible metadata for one installed parameter tuple."""

    tuple_name: str
    label: str
    component_names: tuple[str, ...]
    parameter_type: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "tuple_name": self.tuple_name,
            "label": self.label,
            "component_names": list(self.component_names),
            **(
                {"parameter_type": self.parameter_type}
                if self.parameter_type is not None
                else {}
            ),
        }


@dataclass(frozen=True)
class InstalledSopOperatorCandidate:
    """One likely installed SOP replacement for a missing requested type."""

    actual_type_name: str
    type_label: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "actual_type_name": self.actual_type_name,
            **({"type_label": self.type_label} if self.type_label is not None else {}),
        }


@dataclass(frozen=True)
class InstalledSopType:
    """Plain JSON-compatible metadata for one exact SOP type lookup."""

    requested_type_name: str
    actual_type_name: str | None
    exists: bool
    category: str = "Sop"
    type_label: str | None = None
    parameter_tuples: tuple[InstalledParameterTuple, ...] = ()
    operator_candidates: tuple[InstalledSopOperatorCandidate, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "requested_type_name": self.requested_type_name,
            "actual_type_name": self.actual_type_name,
            "exists": self.exists,
            "category": self.category,
            **({"type_label": self.type_label} if self.type_label is not None else {}),
            "parameter_tuples": [item.to_dict() for item in self.parameter_tuples],
            "operator_candidates": [item.to_dict() for item in self.operator_candidates],
        }


@dataclass
class InstalledSopCapabilityDiscovery:
    """Session-local exact SOP type inspector with a bounded in-memory cache."""

    sop_category_provider: Callable[[], Any]
    _cache: dict[tuple[str, str], InstalledSopType] = field(
        default_factory=dict, init=False, repr=False
    )

    def discover(self, requested_type_name: str) -> InstalledSopType:
        """Inspect one exact installed type without creating or mutating nodes."""
        requested = requested_type_name.strip()
        cache_key = ("Sop", requested)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        category = self.sop_category_provider()
        node_types = category.nodeTypes()
        node_type = node_types.get(requested)
        if node_type is None:
            result = InstalledSopType(
                requested_type_name=requested,
                actual_type_name=None,
                exists=False,
                operator_candidates=_find_operator_candidates(node_types, requested),
            )
        else:
            templates = node_type.parmTemplateGroup().entriesWithoutFolders()
            parameter_tuples: list[InstalledParameterTuple] = []
            for template in templates[:MAX_PARAMETER_TUPLES_PER_TYPE]:
                parameter_tuple = _inspect_parameter_template(template)
                if parameter_tuple is not None:
                    parameter_tuples.append(parameter_tuple)
            result = InstalledSopType(
                requested_type_name=requested,
                actual_type_name=str(node_type.name()),
                exists=True,
                type_label=_optional_text(node_type, "description"),
                parameter_tuples=tuple(parameter_tuples),
            )
        self._cache[cache_key] = result
        return result

    def discover_many(self, requested_type_names: Iterable[str]) -> list[InstalledSopType]:
        """Inspect at most the bounded set of unique requested exact type names."""
        results: list[InstalledSopType] = []
        seen: set[str] = set()
        for requested_type_name in requested_type_names:
            if not isinstance(requested_type_name, str):
                continue
            requested = requested_type_name.strip()
            if not requested or requested in seen:
                continue
            seen.add(requested)
            results.append(self.discover(requested))
            if len(results) >= MAX_DISCOVERED_NODE_TYPES:
                break
        return results


def affected_planned_sop_type_names(
    operations: list[Any], operation_indices: Iterable[int]
) -> list[str]:
    """Map exact Bridge operation indices to their affected planned SOP types."""
    payloads = [_operation_mapping(operation) for operation in operations]
    created_types: dict[str, str] = {}
    for payload in payloads:
        if payload is None or payload.get("action") != "create_node":
            continue
        identifier = payload.get("id")
        node_type_name = payload.get("node_type_name")
        if isinstance(identifier, str) and isinstance(node_type_name, str):
            created_types[identifier] = node_type_name

    affected: list[str] = []
    seen: set[str] = set()
    for operation_index in operation_indices:
        if not isinstance(operation_index, int) or not 0 <= operation_index < len(payloads):
            continue
        payload = payloads[operation_index]
        if payload is None:
            continue
        candidates: list[str] = []
        if payload.get("action") == "create_node":
            node_type_name = payload.get("node_type_name")
            if isinstance(node_type_name, str):
                candidates.append(node_type_name)
        else:
            node_ref = _symbolic_ref(payload.get("node"))
            if node_ref is not None and node_ref in created_types:
                candidates.append(created_types[node_ref])
        for candidate in candidates:
            if candidate and candidate not in seen:
                seen.add(candidate)
                affected.append(candidate)
    return affected[:MAX_DISCOVERED_NODE_TYPES]


def capability_summary(capability: InstalledSopType) -> str:
    """Return a concise UI diagnostic rather than dumping discovered metadata."""
    if not capability.exists:
        return "%s — type not found; %d installed candidates supplied" % (
            capability.requested_type_name,
            len(capability.operator_candidates),
        )
    return "%s — %d parameter tuples inspected" % (
        capability.actual_type_name or capability.requested_type_name,
        len(capability.parameter_tuples),
    )


def _inspect_parameter_template(template: Any) -> InstalledParameterTuple | None:
    tuple_name = str(template.name())
    component_count = int(template.numComponents())
    if not tuple_name or component_count < 1:
        return None
    component_count = min(component_count, MAX_COMPONENTS_PER_TUPLE)
    return InstalledParameterTuple(
        tuple_name=tuple_name,
        label=str(template.label()),
        component_names=_component_names(template, tuple_name, component_count),
        parameter_type=_enum_name(template.type()),
    )


def _component_names(
    template: Any, tuple_name: str, component_count: int
) -> tuple[str, ...]:
    if component_count == 1:
        return (tuple_name,)
    scheme_name = _enum_name(template.namingScheme())
    suffixes = _NAMING_SCHEME_SUFFIXES.get(scheme_name or "")
    if suffixes is None:
        return tuple("%s%d" % (tuple_name, index) for index in range(1, component_count + 1))
    return tuple(
        "%s%s" % (tuple_name, suffix)
        for suffix in suffixes[:component_count]
    )


def _enum_name(value: Any) -> str | None:
    name = getattr(value, "name", None)
    if callable(name):
        return str(name())
    if isinstance(name, str):
        return name
    text = str(value)
    return text.rsplit(".", 1)[-1] if text else None


def _optional_text(value: Any, method_name: str) -> str | None:
    method = getattr(value, method_name, None)
    if not callable(method):
        return None
    result = method()
    return str(result) if result is not None else None


def _find_operator_candidates(
    node_types: Mapping[str, Any], requested_type_name: str
) -> tuple[InstalledSopOperatorCandidate, ...]:
    """Find a few installed SOP names/labels similar to a missing name.

    The scoring is deliberately generic: it never encodes an operator alias or
    substitutes a type.  The model still chooses among only the actual
    installed NodeType facts carried in the repair request.
    """
    requested = _normalize_operator_text(requested_type_name)
    if not requested:
        return ()
    scored: list[tuple[int, float, str, InstalledSopOperatorCandidate]] = []
    for raw_name, node_type in node_types.items():
        actual_name = str(_optional_text(node_type, "name") or raw_name)
        label = _optional_text(node_type, "description")
        normalized_name = _normalize_operator_text(actual_name)
        normalized_label = _normalize_operator_text(label or "")
        name_ratio = SequenceMatcher(None, requested, normalized_name).ratio()
        label_ratio = SequenceMatcher(None, requested, normalized_label).ratio()
        ratio = max(name_ratio, label_ratio)
        exact = requested in {normalized_name, normalized_label}
        contains = (
            requested in normalized_name
            or requested in normalized_label
            or normalized_name in requested
            or normalized_label in requested
        )
        prefix = normalized_name.startswith(requested) or normalized_label.startswith(requested)
        if not (exact or contains or prefix or ratio >= 0.58):
            continue
        rank = 0 if exact else 1 if prefix else 2 if contains else 3
        scored.append(
            (
                rank,
                -ratio,
                actual_name.casefold(),
                InstalledSopOperatorCandidate(actual_name, label),
            )
        )
    scored.sort(key=lambda item: item[:3])
    return tuple(item[3] for item in scored[:MAX_OPERATOR_CANDIDATES])


def _normalize_operator_text(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.casefold())


def _operation_mapping(operation: Any) -> Mapping[str, Any] | None:
    if isinstance(operation, Mapping):
        return operation
    model_dump = getattr(operation, "model_dump", None)
    if callable(model_dump):
        payload = model_dump(exclude_none=True)
        return payload if isinstance(payload, Mapping) else None
    return None


def _symbolic_ref(value: Any) -> str | None:
    if not isinstance(value, Mapping):
        return None
    reference = value.get("ref")
    return reference if isinstance(reference, str) else None
