"""Pure-Python staged proposal state shared by the Houdini panel tests and UI."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal


MAX_GENERATION_STAGES = 8
MAX_TOTAL_GENERATION_STAGES = 12
MAX_STAGE_SPLIT_DEPTH = 2
MAX_STAGE_SPLIT_ATTEMPTS = 1
MAX_STAGE_SEMANTIC_REPAIR_ATTEMPTS = 2
MAX_STAGE_BRIDGE_REPAIR_ATTEMPTS = 2
MAX_PLAN_REPAIR_ATTEMPTS = 1


StageRole = Literal[
    "general",
    "asset_structure",
    "internal_geometry",
    "internal_controls",
    "organization",
    "hda_conversion",
    "hda_interface",
]

HDA_INTERNAL_STAGE_ROLES = frozenset(
    {"asset_structure", "internal_geometry", "internal_controls", "organization"}
)
HDA_ROLE_CONSTRAINED_STAGES = frozenset(
    {*HDA_INTERNAL_STAGE_ROLES, "hda_conversion", "hda_interface"}
)
HDA_LIFECYCLE_ROLE_ORDER = {
    "asset_structure": 0,
    "internal_geometry": 1,
    "internal_controls": 2,
    "organization": 3,
    "hda_conversion": 4,
    "hda_interface": 5,
}
PLAN_LIFECYCLE_ERROR_PREFIX = "Plan lifecycle error:"


@dataclass(frozen=True)
class GenerationStage:
    """One concise, non-reasoning outline item returned by the planner."""

    id: str
    title: str
    goal: str
    role: StageRole = "general"


@dataclass(frozen=True)
class GenerationPlan:
    """The frozen bounded outline for one user-triggered proposal generation."""

    summary: str
    complexity: Literal["simple", "moderate", "complex"]
    stages: tuple[GenerationStage, ...]

    @classmethod
    def from_payload(cls, payload: object) -> "GenerationPlan":
        if not isinstance(payload, Mapping):
            raise ValueError("Plan response must be a JSON object.")
        summary = payload.get("summary")
        complexity = payload.get("complexity")
        stages_payload = payload.get("stages")
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError("Plan response is missing its summary.")
        if complexity not in {"simple", "moderate", "complex"}:
            raise ValueError("Plan response has an invalid complexity.")
        if not isinstance(stages_payload, list):
            raise ValueError("Plan response is missing its stages.")
        if not 1 <= len(stages_payload) <= MAX_GENERATION_STAGES:
            raise ValueError(
                "Plan response must contain 1 to %d stages." % MAX_GENERATION_STAGES
            )
        stages: list[GenerationStage] = []
        seen_ids: set[str] = set()
        for item in stages_payload:
            if not isinstance(item, Mapping):
                raise ValueError("Plan stages must be objects.")
            stage_id = item.get("id")
            title = item.get("title")
            goal = item.get("goal")
            if not all(
                isinstance(value, str) and value.strip()
                for value in (stage_id, title, goal)
            ):
                raise ValueError("Plan stages require non-empty id, title, and goal.")
            if stage_id in seen_ids:
                raise ValueError("Plan stage ids must be unique.")
            seen_ids.add(stage_id)
            role = item.get("role", "general")
            if role not in {
                "general",
                "asset_structure",
                "internal_geometry",
                "internal_controls",
                "organization",
                "hda_conversion",
                "hda_interface",
            }:
                raise ValueError("Plan stages require a valid structured role.")
            stages.append(
                GenerationStage(id=stage_id, title=title, goal=goal, role=role)
            )
        return cls(summary=summary, complexity=complexity, stages=tuple(stages))

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": self.summary,
            "complexity": self.complexity,
            "stages": [
                {
                    "id": stage.id,
                    "title": stage.title,
                    "goal": stage.goal,
                    "role": stage.role,
                }
                for stage in self.stages
            ],
        }


@dataclass
class _QueuedGenerationStage:
    """Private queue metadata; original ``GenerationPlan`` remains immutable."""

    stage: GenerationStage
    depth: int = 0
    split_attempts: int = 0


@dataclass
class _AcceptedStageFragment:
    """One accepted fragment retained with its Local Agent-only provenance."""

    stage: GenerationStage
    operations: list[Any]
    bridge_repair_attempts: int = 0


@dataclass(frozen=True)
class StageBridgeRepairContext:
    """The exact stage-local data needed to repair one Bridge failure.

    This metadata is intentionally kept outside the assembled Classic Bridge
    PATCH.  ``operations`` remain ordinary Bridge operations at every boundary.
    """

    stage: GenerationStage
    previous_operations: list[Any]
    stage_operations: list[Any]
    later_operations: list[Any]
    later_stages: list[GenerationStage]
    exported_ids: list[str]
    later_consumed_refs: list[str]


@dataclass
class StagedGenerationLifecycle:
    """Accumulate valid fragments and replace only output-truncated queue entries."""

    plan: GenerationPlan
    requires_hda: bool = False
    accepted_operations: list[Any] = field(default_factory=list)
    current_stage_index: int = 0
    stage_semantic_repair_attempts: int = 0
    events: list[str] = field(default_factory=list)
    _queued_stages: list[_QueuedGenerationStage] = field(init=False, repr=False)
    _seen_stage_ids: set[str] = field(init=False, repr=False)
    _accepted_fragments: list[_AcceptedStageFragment] = field(
        init=False, repr=False, default_factory=list
    )
    _hda_asset_ref: str | None = field(init=False, repr=False, default=None)

    def __post_init__(self) -> None:
        if self.requires_hda:
            errors = validate_hda_plan_stages(self.plan.stages)
            if errors:
                raise ValueError(" ".join(errors))
        self._queued_stages = [_QueuedGenerationStage(stage) for stage in self.plan.stages]
        self._seen_stage_ids = {stage.id for stage in self.plan.stages}

    @property
    def stages(self) -> tuple[GenerationStage, ...]:
        """The current queue, including replacement children and completed stages."""
        return tuple(entry.stage for entry in self._queued_stages)

    @property
    def stage_count(self) -> int:
        return len(self._queued_stages)

    @property
    def accepted_stage_ids(self) -> tuple[str, ...]:
        """Stage ids in canonical PATCH order, for diagnostics only."""
        return tuple(fragment.stage.id for fragment in self._accepted_fragments)

    @property
    def operation_stage_ids(self) -> tuple[str, ...]:
        """One Local Agent stage id for every zero-based assembled operation."""
        return tuple(
            fragment.stage.id
            for fragment in self._accepted_fragments
            for _operation in fragment.operations
        )

    @property
    def current_stage(self) -> GenerationStage | None:
        entry = self._current_entry
        return entry.stage if entry is not None else None

    @property
    def current_stage_depth(self) -> int | None:
        entry = self._current_entry
        return entry.depth if entry is not None else None

    @property
    def hda_asset_ref(self) -> str | None:
        """Frozen symbolic ref for the single generated HDA asset subnet."""
        return self._hda_asset_ref

    @property
    def _current_entry(self) -> _QueuedGenerationStage | None:
        if self.current_stage_index >= len(self._queued_stages):
            return None
        return self._queued_stages[self.current_stage_index]

    @property
    def complete(self) -> bool:
        return self.current_stage is None

    @property
    def is_simple(self) -> bool:
        return self.plan.complexity == "simple" and self.stage_count == 1

    @property
    def can_split_current_stage(self) -> bool:
        entry = self._current_entry
        return (
            entry is not None
            and entry.split_attempts < MAX_STAGE_SPLIT_ATTEMPTS
            and entry.depth < MAX_STAGE_SPLIT_DEPTH
        )

    def stage_payload(self) -> dict[str, Any]:
        stage = self.current_stage
        if stage is None:
            raise RuntimeError("All generation stages are already complete.")
        return {
            "id": stage.id,
            "title": stage.title,
            "goal": stage.goal,
            "role": stage.role,
        }

    def accept_fragment(
        self,
        *,
        stage_id: str,
        operations: list[Any],
        semantic_errors: list[str],
    ) -> bool:
        """Accept a fragment only after cumulative semantic validation passes."""
        stage = self.current_stage
        if stage is None or stage.id != stage_id:
            raise RuntimeError("Stage response does not match the active generation stage.")
        if semantic_errors:
            self.events.append("✗ %s semantic validation failed" % stage.title)
            self.events.extend("  - %s" % error for error in semantic_errors)
            return False
        fragment_operations = list(operations)
        if self.requires_hda and stage.role == "asset_structure":
            asset_refs = hda_asset_subnet_refs(fragment_operations)
            if len(asset_refs) != 1:
                message = (
                    "Asset Structure must create exactly one subnet for the generated HDA; "
                    "found %d." % len(asset_refs)
                )
                self.events.append("✗ %s semantic validation failed" % stage.title)
                self.events.append("  - %s" % message)
                return False
            self._hda_asset_ref = asset_refs[0]
        self._accepted_fragments.append(
            _AcceptedStageFragment(stage=stage, operations=fragment_operations)
        )
        self.accepted_operations.extend(fragment_operations)
        self.events.append("✓ %s — %d operation(s)" % (stage.title, len(operations)))
        self.current_stage_index += 1
        self.stage_semantic_repair_attempts = 0
        return True

    def begin_stage_semantic_repair(self) -> int:
        stage = self.current_stage
        if stage is None:
            raise RuntimeError("All generation stages are already complete.")
        if self.stage_semantic_repair_attempts >= MAX_STAGE_SEMANTIC_REPAIR_ATTEMPTS:
            raise RuntimeError("Stage semantic repair limit reached.")
        self.stage_semantic_repair_attempts += 1
        self.events.append(
            "Running %s semantic repair %d/%d…"
            % (
                stage.title,
                self.stage_semantic_repair_attempts,
                MAX_STAGE_SEMANTIC_REPAIR_ATTEMPTS,
            )
        )
        return self.stage_semantic_repair_attempts

    def begin_stage_split(self) -> None:
        """Record a single safe split attempt after both stage budgets truncate."""
        entry = self._current_entry
        if entry is None:
            raise RuntimeError("All generation stages are already complete.")
        if entry.split_attempts >= MAX_STAGE_SPLIT_ATTEMPTS:
            raise RuntimeError("Stage split attempt limit reached.")
        if entry.depth >= MAX_STAGE_SPLIT_DEPTH:
            raise RuntimeError("Stage split depth limit reached.")
        entry.split_attempts += 1
        self.events.extend(
            [
                "%s → normal output truncated" % entry.stage.title,
                "%s → larger retry truncated" % entry.stage.title,
                "Dividing %s into smaller steps…" % entry.stage.title,
            ]
        )

    def replace_current_stage(
        self,
        *,
        parent_stage_id: str,
        stages: list[GenerationStage],
    ) -> None:
        """Replace the failed active stage without touching accepted operations."""
        entry = self._current_entry
        if entry is None or entry.stage.id != parent_stage_id:
            raise RuntimeError("Stage split does not match the active generation stage.")
        if entry.split_attempts < 1:
            raise RuntimeError("Stage split was not requested for the active stage.")
        if len(stages) < 2:
            raise ValueError("A stage split must contain at least two child stages.")
        if self.stage_count - 1 + len(stages) > MAX_TOTAL_GENERATION_STAGES:
            raise RuntimeError(
                "Stage split would exceed the %d-stage generation limit."
                % MAX_TOTAL_GENERATION_STAGES
            )
        child_ids = [stage.id for stage in stages]
        if any(not stage_id.strip() for stage_id in child_ids):
            raise ValueError("Split child stages require non-empty ids.")
        if len(child_ids) != len(set(child_ids)):
            raise ValueError("Split child stage ids must be unique.")
        if any(stage_id in self._seen_stage_ids for stage_id in child_ids):
            raise ValueError("Split child stage ids must be new across the generation.")

        # Role is lifecycle metadata owned by the frozen parent plan.  A split
        # may narrow work, never move it across the HDA conversion boundary.
        children = [
            _QueuedGenerationStage(
                stage=GenerationStage(
                    id=stage.id,
                    title=stage.title,
                    goal=stage.goal,
                    role=entry.stage.role,
                ),
                depth=entry.depth + 1,
            )
            for stage in stages
        ]
        self._queued_stages[self.current_stage_index : self.current_stage_index + 1] = children
        self._seen_stage_ids.update(child_ids)
        self.stage_semantic_repair_attempts = 0
        self.events.append(
            "↳ %s stage divided into %d smaller steps"
            % (entry.stage.title, len(children))
        )

    def stage_for_operation_index(self, operation_index: int) -> GenerationStage | None:
        """Resolve Classic Bridge's zero-based operation index to its owner stage."""
        if not isinstance(operation_index, int) or operation_index < 0:
            return None
        offset = 0
        for fragment in self._accepted_fragments:
            next_offset = offset + len(fragment.operations)
            if operation_index < next_offset:
                return fragment.stage
            offset = next_offset
        return None

    def earliest_stage_for_operation_indices(
        self, operation_indices: list[int]
    ) -> GenerationStage | None:
        """Choose the first creator/root stage and let cascade errors disappear."""
        mapped = [
            (index, self.stage_for_operation_index(index))
            for index in operation_indices
            if isinstance(index, int) and index >= 0
        ]
        mapped = [(index, stage) for index, stage in mapped if stage is not None]
        if not mapped:
            return None
        return min(mapped, key=lambda item: item[0])[1]

    def bridge_repair_context(self, stage_id: str) -> StageBridgeRepairContext:
        """Return one completed fragment plus immutable before/after context."""
        fragment_index = self._accepted_fragment_index(stage_id)
        fragment = self._accepted_fragments[fragment_index]
        previous_fragments = self._accepted_fragments[:fragment_index]
        later_fragments = self._accepted_fragments[fragment_index + 1 :]
        previous_operations = _flatten_fragment_operations(previous_fragments)
        later_operations = _flatten_fragment_operations(later_fragments)
        exported_ids = _created_ids(fragment.operations)
        later_consumed_refs = sorted(
            set(_symbolic_refs(later_operations)).intersection(exported_ids)
        )
        return StageBridgeRepairContext(
            stage=fragment.stage,
            previous_operations=previous_operations,
            stage_operations=list(fragment.operations),
            later_operations=later_operations,
            later_stages=[item.stage for item in later_fragments],
            exported_ids=sorted(exported_ids),
            later_consumed_refs=later_consumed_refs,
        )

    def record_houdini_capability_grounding(self, summaries: list[str]) -> None:
        """Record concise inspection facts without retaining the metadata catalog."""
        if summaries:
            self.events.append("Installed Houdini grounding: %s" % "; ".join(summaries))

    def can_repair_bridge_stage(self, stage_id: str) -> bool:
        """Return whether this fragment has a bounded repair attempt remaining."""
        try:
            fragment = self._accepted_fragments[self._accepted_fragment_index(stage_id)]
        except ValueError:
            return False
        return fragment.bridge_repair_attempts < MAX_STAGE_BRIDGE_REPAIR_ATTEMPTS

    def begin_stage_bridge_repair(self, stage_id: str) -> int:
        """Count one repair for one accepted stage, never for the whole PATCH."""
        fragment = self._accepted_fragments[self._accepted_fragment_index(stage_id)]
        if fragment.bridge_repair_attempts >= MAX_STAGE_BRIDGE_REPAIR_ATTEMPTS:
            raise RuntimeError("Stage Bridge Repair limit reached.")
        fragment.bridge_repair_attempts += 1
        self.events.append(
            "Repairing %s — %d/%d"
            % (
                fragment.stage.title,
                fragment.bridge_repair_attempts,
                MAX_STAGE_BRIDGE_REPAIR_ATTEMPTS,
            )
        )
        return fragment.bridge_repair_attempts

    def replace_accepted_fragment(
        self,
        *,
        stage_id: str,
        operations: list[Any],
        semantic_errors: list[str],
    ) -> bool:
        """Replace only one completed stage after cumulative validation.

        Earlier and later fragments stay byte-for-byte as previously accepted;
        the returned boolean makes callers keep the old canonical PATCH if the
        candidate would break local semantic validation.
        """
        fragment = self._accepted_fragments[self._accepted_fragment_index(stage_id)]
        if semantic_errors:
            self.events.append("✗ %s replacement failed semantic validation" % fragment.stage.title)
            self.events.extend("  - %s" % error for error in semantic_errors)
            return False
        fragment.operations = list(operations)
        self._rebuild_accepted_operations()
        self.events.append(
            "✓ %s stage replacement — %d operation(s)"
            % (fragment.stage.title, len(fragment.operations))
        )
        return True

    def _accepted_fragment_index(self, stage_id: str) -> int:
        for index, fragment in enumerate(self._accepted_fragments):
            if fragment.stage.id == stage_id:
                return index
        raise ValueError("No accepted stage fragment exists for %s." % stage_id)

    def _rebuild_accepted_operations(self) -> None:
        self.accepted_operations[:] = _flatten_fragment_operations(self._accepted_fragments)

    def status_text(self) -> str:
        lines = ["✓ Planning"]
        for index, entry in enumerate(self._queued_stages):
            if index < self.current_stage_index:
                marker = "✓"
            elif index == self.current_stage_index:
                marker = "●"
            else:
                marker = "○"
            lines.append("%s %s" % (marker, entry.stage.title))
        return "\n".join(lines)


def _flatten_fragment_operations(fragments: list[_AcceptedStageFragment]) -> list[Any]:
    return [operation for fragment in fragments for operation in fragment.operations]


def _operation_mapping(operation: Any) -> Mapping[str, Any] | None:
    if isinstance(operation, Mapping):
        return operation
    model_dump = getattr(operation, "model_dump", None)
    if callable(model_dump):
        payload = model_dump(mode="json", exclude_none=True)
        return payload if isinstance(payload, Mapping) else None
    return None


def _created_ids(operations: list[Any]) -> set[str]:
    identifiers: set[str] = set()
    for operation in operations:
        payload = _operation_mapping(operation)
        if (
            payload is not None
            and payload.get("action") in {"create_node", "create_network_box"}
            and isinstance(payload.get("id"), str)
            and payload["id"]
        ):
            identifiers.add(payload["id"])
    return identifiers


def _symbolic_refs(value: Any) -> set[str]:
    refs: set[str] = set()
    if isinstance(value, Mapping):
        ref = value.get("ref")
        if isinstance(ref, str):
            refs.add(ref)
        for item in value.values():
            refs.update(_symbolic_refs(item))
    elif isinstance(value, list) or isinstance(value, tuple):
        for item in value:
            refs.update(_symbolic_refs(item))
    else:
        payload = _operation_mapping(value)
        if payload is not None:
            refs.update(_symbolic_refs(payload))
    return refs


def validate_hda_plan_stages(stages: tuple[GenerationStage, ...] | list[GenerationStage]) -> list[str]:
    """Validate only the small, machine-readable Create-HDA lifecycle.

    Titles and goals are deliberately not inspected: they are model-facing text,
    while ``role`` is the Local Agent's dependency contract.
    """
    stage_list = list(stages)
    errors: list[str] = []
    conversion_indices = [
        index for index, stage in enumerate(stage_list) if stage.role == "hda_conversion"
    ]
    structure_indices = [
        index for index, stage in enumerate(stage_list) if stage.role == "asset_structure"
    ]
    interface_indices = [
        index for index, stage in enumerate(stage_list) if stage.role == "hda_interface"
    ]
    if len(structure_indices) != 1:
        errors.append(
            "Invalid HDA stage plan: exactly one asset_structure stage is required."
        )
    if len(conversion_indices) != 1:
        errors.append(
            "Invalid HDA stage plan: exactly one hda_conversion stage is required."
        )
        return errors
    if len(interface_indices) != 1:
        errors.append(
            "Invalid HDA stage plan: exactly one hda_interface stage is required."
        )

    conversion_index = conversion_indices[0]
    if conversion_index == 0:
        errors.append("Invalid HDA stage plan: hda_conversion cannot be the first stage.")

    highest_role_order = -1
    for index, stage in enumerate(stage_list):
        role_order = HDA_LIFECYCLE_ROLE_ORDER.get(stage.role)
        if role_order is not None:
            if role_order < highest_role_order:
                errors.append(
                    "Invalid HDA stage order: %s appears after a later lifecycle role."
                    % stage.role
                )
            highest_role_order = max(highest_role_order, role_order)
        if stage.role in HDA_INTERNAL_STAGE_ROLES and index > conversion_index:
            errors.append(
                "Invalid HDA stage order: %s appears after hda_conversion."
                % stage.role
            )
        if stage.role == "hda_interface" and index < conversion_index:
            errors.append(
                "Invalid HDA stage order: hda_interface appears before hda_conversion."
            )
        if index > conversion_index and stage.role != "hda_interface":
            errors.append(
                "Invalid HDA stage order: only hda_interface may appear after hda_conversion."
            )
    return errors


def is_plan_lifecycle_error(errors: list[str]) -> bool:
    """Whether retrying this stage fragment cannot repair the frozen plan."""
    return any(error.startswith(PLAN_LIFECYCLE_ERROR_PREFIX) for error in errors)


def hda_asset_subnet_refs(operations: list[Any]) -> list[str]:
    """Return explicit subnet ids created by an asset-structure fragment."""
    return [
        payload["id"]
        for operation in operations
        if (payload := _operation_mapping(operation)) is not None
        and payload.get("action") == "create_node"
        and payload.get("node_type_name") == "subnet"
        and isinstance(payload.get("id"), str)
        and payload["id"]
    ]


def validate_hda_stage_operations(
    *,
    stage: GenerationStage,
    operations: list[Any],
    previous_operations: list[Any],
    hda_asset_ref: str | None,
    is_split_stage: bool = False,
) -> list[str]:
    """Check explicit role/container facts without simulating Houdini.

    This intentionally follows only symbolic ids and declared ``parent`` refs.
    Houdini operator and parameter validity remains the Classic Bridge's job.
    """
    if stage.role == "general":
        return []

    errors: list[str] = []
    current = [payload for item in operations if (payload := _operation_mapping(item))]
    previous = [payload for item in previous_operations if (payload := _operation_mapping(item))]
    all_operations = [*previous, *current]
    node_parents, node_types = _planned_node_metadata(all_operations)
    network_box_parents = _planned_network_box_parents(all_operations)

    def error(operation_index: int, message: str) -> None:
        errors.append("Stage role '%s': operation %d %s" % (stage.role, operation_index, message))

    def require_asset_ref() -> str | None:
        if hda_asset_ref:
            return hda_asset_ref
        errors.append(
            "Stage role '%s': generated HDA asset ref is unavailable; "
            "asset_structure must be accepted first." % stage.role
        )
        return None

    if stage.role == "asset_structure":
        asset_refs = hda_asset_subnet_refs(operations)
        stage_asset_ref = asset_refs[0] if len(asset_refs) == 1 else hda_asset_ref
        if len(asset_refs) != 1:
            errors.append(
                "Stage role 'asset_structure': must create exactly one subnet HDA asset; found %d."
                % len(asset_refs)
            )
        elif hda_asset_ref is not None and asset_refs[0] != hda_asset_ref:
            errors.append(
                "Stage role 'asset_structure': repaired asset subnet ref '%s' must preserve '%s'."
                % (asset_refs[0], hda_asset_ref)
            )
        for index, payload in enumerate(current):
            action = payload.get("action")
            if action == "set_parameter":
                error(
                    index,
                    "must not use set_parameter on the normal pre-HDA subnet; "
                    "future controls belong to install_hda_parameter_interface after create_hda.",
                )
            elif action == "create_node":
                if (
                    payload.get("node_type_name") != "subnet"
                    or payload.get("id") != stage_asset_ref
                ):
                    error(index, "may create only the single normal subnet HDA asset.")
            elif action in {"set_node_position", "set_node_comment"}:
                if _reference_id(payload.get("node")) != stage_asset_ref:
                    error(index, "may position or comment only the generated asset subnet.")
            else:
                error(
                    index,
                    "uses action '%s'; only subnet creation, positioning, and comments are allowed."
                    % action,
                )
        return errors

    asset_ref = require_asset_ref()
    if asset_ref is None:
        return errors

    if node_types.get(asset_ref) not in {None, "subnet"}:
        errors.append(
            "Stage role '%s': asset ref '%s' is not a planned subnet."
            % (stage.role, asset_ref)
        )

    prior_conversion = _has_hda_conversion(previous, asset_ref)
    if stage.role in {"internal_geometry", "internal_controls", "organization"} and prior_conversion:
        errors.append(
            "%s stage role '%s' cannot run after hda_conversion for asset '%s'."
            % (PLAN_LIFECYCLE_ERROR_PREFIX, stage.role, asset_ref)
        )
        return errors
    if stage.role == "hda_interface" and not prior_conversion:
        errors.append(
            "%s hda_interface for asset '%s' requires an accepted hda_conversion stage first."
            % (PLAN_LIFECYCLE_ERROR_PREFIX, asset_ref)
        )
        return errors

    if stage.role in {"internal_geometry", "internal_controls", "organization"}:
        _validate_internal_role_operations(
            errors=errors,
            stage=stage,
            operations=current,
            asset_ref=asset_ref,
            node_parents=node_parents,
            network_box_parents=network_box_parents,
        )
    elif stage.role == "hda_conversion":
        _validate_conversion_operations(
            errors,
            current,
            asset_ref,
            require_conversion=not is_split_stage,
        )
    elif stage.role == "hda_interface":
        _validate_interface_operations(errors, current, asset_ref)
    return errors


def _reference_id(value: Any) -> str | None:
    if isinstance(value, Mapping):
        ref = value.get("ref")
        return ref if isinstance(ref, str) else None
    return None


def _planned_node_metadata(operations: list[Mapping[str, Any]]) -> tuple[dict[str, str | None], dict[str, str]]:
    parents: dict[str, str | None] = {}
    types: dict[str, str] = {}
    for payload in operations:
        if payload.get("action") != "create_node":
            continue
        identifier = payload.get("id")
        if isinstance(identifier, str) and identifier:
            parents[identifier] = _reference_id(payload.get("parent"))
            node_type = payload.get("node_type_name")
            if isinstance(node_type, str):
                types[identifier] = node_type
    return parents, types


def _planned_network_box_parents(operations: list[Mapping[str, Any]]) -> dict[str, str | None]:
    parents: dict[str, str | None] = {}
    for payload in operations:
        if payload.get("action") != "create_network_box":
            continue
        identifier = payload.get("id")
        if isinstance(identifier, str) and identifier:
            parents[identifier] = _reference_id(payload.get("parent"))
    return parents


def _has_hda_conversion(operations: list[Mapping[str, Any]], asset_ref: str) -> bool:
    return any(
        payload.get("action") == "create_hda"
        and _reference_id(payload.get("node")) == asset_ref
        for payload in operations
    )


def _validate_internal_role_operations(
    *,
    errors: list[str],
    stage: GenerationStage,
    operations: list[Mapping[str, Any]],
    asset_ref: str,
    node_parents: dict[str, str | None],
    network_box_parents: dict[str, str | None],
) -> None:
    def add(index: int, message: str) -> None:
        errors.append("Stage role '%s': operation %d %s" % (stage.role, index, message))

    for index, payload in enumerate(operations):
        action = payload.get("action")
        if action in {"create_hda", "install_hda_parameter_interface"}:
            add(index, "must not perform HDA conversion or interface installation.")
        if action == "create_node" and _reference_id(payload.get("parent")) != asset_ref:
            add(
                index,
                "creates an HDA-internal node without parent={\"ref\": \"%s\"}."
                % asset_ref,
            )
        if action == "create_network_box":
            if _reference_id(payload.get("parent")) != asset_ref:
                add(
                    index,
                    "creates an internal Network Box outside parent={\"ref\": \"%s\"}."
                    % asset_ref,
                )
        if action == "add_nodes_to_network_box":
            box_ref = _reference_id(payload.get("box"))
            if box_ref is not None and network_box_parents.get(box_ref) != asset_ref:
                add(index, "uses a Network Box that is not inside asset '%s'." % asset_ref)
            for node in payload.get("nodes", []):
                node_ref = _reference_id(node)
                if node_ref is not None and node_ref != asset_ref and node_parents.get(node_ref) != asset_ref:
                    add(index, "adds node '%s' that is not inside asset '%s'." % (node_ref, asset_ref))
        if stage.role == "internal_controls":
            for target_ref in _operation_node_target_refs(payload):
                if target_ref != asset_ref and node_parents.get(target_ref) != asset_ref:
                    add(index, "targets node '%s' outside asset '%s'." % (target_ref, asset_ref))


def _operation_node_target_refs(payload: Mapping[str, Any]) -> set[str]:
    refs: set[str] = set()
    for key in ("node", "source", "target"):
        ref = _reference_id(payload.get(key))
        if ref is not None:
            refs.add(ref)
    return refs


def _validate_conversion_operations(
    errors: list[str],
    operations: list[Mapping[str, Any]],
    asset_ref: str,
    *,
    require_conversion: bool,
) -> None:
    conversions = [
        payload
        for payload in operations
        if payload.get("action") == "create_hda"
        and _reference_id(payload.get("node")) == asset_ref
    ]
    if (require_conversion and len(conversions) != 1) or (
        not require_conversion and len(conversions) > 1
    ):
        errors.append(
            "Stage role 'hda_conversion': must create %s HDA targeting asset ref '%s'."
            % ("exactly one" if require_conversion else "at most one", asset_ref)
        )
    for index, payload in enumerate(operations):
        action = payload.get("action")
        if action == "create_hda" and _reference_id(payload.get("node")) != asset_ref:
            errors.append(
                "Stage role 'hda_conversion': operation %d targets an HDA other than asset '%s'."
                % (index, asset_ref)
            )
        if action in {"create_node", "create_network_box", "add_nodes_to_network_box", "set_expression"}:
            errors.append(
                "Stage role 'hda_conversion': operation %d must not create or modify internal architecture."
                % index
            )
        if action == "install_hda_parameter_interface":
            errors.append(
                "Stage role 'hda_conversion': operation %d must not install the HDA interface."
                % index
            )


def _validate_interface_operations(
    errors: list[str], operations: list[Mapping[str, Any]], asset_ref: str
) -> None:
    interfaces = [
        payload
        for payload in operations
        if payload.get("action") == "install_hda_parameter_interface"
        and _reference_id(payload.get("node")) == asset_ref
    ]
    if len(interfaces) != 1:
        errors.append(
            "Stage role 'hda_interface': must install exactly one interface on asset ref '%s'."
            % asset_ref
        )
    for index, payload in enumerate(operations):
        action = payload.get("action")
        if action == "install_hda_parameter_interface" and _reference_id(payload.get("node")) != asset_ref:
            errors.append(
                "Stage role 'hda_interface': operation %d targets an interface other than asset '%s'."
                % (index, asset_ref)
            )
        if action in {"create_node", "create_network_box", "add_nodes_to_network_box", "set_expression", "create_hda"}:
            errors.append(
                "Stage role 'hda_interface': operation %d must not create or modify internal architecture."
                % index
            )
