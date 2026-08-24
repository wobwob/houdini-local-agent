import math
import posixpath
import re
from typing import Annotated, Any, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .staged_generation import MAX_GENERATION_STAGES, StageRole

# ------------------------------------------------------------------
# Bridge references
# ------------------------------------------------------------------

class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ModelingRequirements(StrictModel):
    """Explicit, per-proposal modeling preferences sent to the Local Agent."""

    controller_null: bool = False
    comments: bool = False
    cleanup: bool = False
    network_boxes: bool = False
    object_merges: bool = False
    create_hda: bool = False

    @model_validator(mode="after")
    def validate_finished_asset_controller(self) -> "ModelingRequirements":
        if self.create_hda and self.controller_null:
            raise ValueError(
                "Create HDA uses the HDA node as its controller; controller_null must be false."
            )
        return self


class HdaEnvironment(StrictModel):
    """Trusted Houdini capability metadata captured by the panel before Generate."""

    default_file_extension: str = Field(min_length=1, pattern=r"^[A-Za-z0-9_]+$")


class ProposalScope(StrictModel):
    """Trusted, frozen Houdini scope captured when a direct proposal begins."""

    context_mode: Literal["current_network", "selected_upstream"]
    root_path: str = Field(min_length=1)
    root_category: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_root_path(self) -> "ProposalScope":
        if not self.root_path.startswith("/"):
            raise ValueError("Proposal scope root_path must be an absolute Houdini path.")
        return self


class ExistingNode(StrictModel):
    path: str = Field(
        description="Existing Houdini node path relative to the current SOP network."
    )


class CreatedNode(StrictModel):
    ref: str = Field(
        description=(
            "Exact symbolic 'id' of a create operation that appeared "
            "EARLIER in this same PATCH. "
            "Do not use the Houdini node name unless it is also exactly the ID."
        )
    )


NodeRef = Union[ExistingNode, CreatedNode]


class ExistingNetworkBox(StrictModel):
    name: str = Field(description="Existing Network Box name in the current SOP network.")


class CreatedNetworkBox(StrictModel):
    ref: str = Field(
        description="Exact symbolic id of a create_network_box operation that appeared earlier in this PATCH."
    )


NetworkBoxRef = Union[ExistingNetworkBox, CreatedNetworkBox]


# ------------------------------------------------------------------
# Core Bridge operations
#
# This is deliberately only the first subset.
# It already permits normal editing of existing Houdini networks.
# ------------------------------------------------------------------

class CreateNode(StrictModel):
    action: Literal["create_node"]

    id: str = Field(
        description=(
            "Required symbolic ID for this newly created node. "
            "Later PATCH operations must reference this exact ID using "
            '{"ref": "<id>"}. This is NOT necessarily the Houdini node name.'
        )
    )

    node_type_name: str = Field(
        description=(
            "Exact Houdini operator type name used for node creation. "
            "Use names such as 'box', 'xform', 'null', 'tube', "
            "'merge', 'copytopoints'. "
            "Do NOT prefix it with 'Sop/', 'Object/', 'op::', or descriptive text."
        )
    )

    name: Optional[str] = Field(
        default=None,
        description=(
            "Requested Houdini node instance name. For a newly generated procedural "
            "network, provide a meaningful role-based name distinct from id."
        )
    )

    position: Optional[list[float]] = Field(
        default=None,
        min_length=2,
        max_length=2,
        description="Houdini Network Editor [x, y] position."
    )

    parent: Optional[NodeRef] = Field(
        default=None,
        description=(
            "NETWORK CONTAINER in which the new node must be created. "
            "Normally OMIT this to create the node in the current SOP network. "
            "Do NOT use a sibling processing SOP such as Box, Transform, "
            "Null, Blast, etc. as parent merely because it precedes this node."
        )
    )


class DeleteNode(StrictModel):
    action: Literal["delete_node"]
    node: NodeRef


class SetParameter(StrictModel):
    action: Literal["set_parameter"]
    node: NodeRef = Field(
        description="The existing or newly created Houdini node to modify."
    )
    parameter: str = Field(
        description="Exact Houdini internal parameter name, for example tx, ty, height, scale."
    )
    value: Any = Field(
        description="New static value for the Houdini parameter."
    )


class SetExpression(StrictModel):
    action: Literal["set_expression"]
    node: NodeRef
    parameter: str
    expression: str
    language: Literal["hscript", "python"] | None = None

    @field_validator("language", mode="before")
    @classmethod
    def normalize_classic_bridge_expression_language(cls, value: Any) -> Any:
        """Mirror Classic Bridge's case-insensitive hscript/python contract."""
        return value.lower() if isinstance(value, str) else value


class ConnectNodes(StrictModel):
    action: Literal["connect_nodes"]

    source: NodeRef
    target: NodeRef

    input_index: int = Field(
        default=0,
        description="Target node input connector index."
    )

    output_index: int = Field(
        default=0,
        description="Source node output connector index."
    )

    replace_existing: bool = Field(
        description=(
            "Set true when the target input is already occupied and "
            "the requested change intentionally replaces that connection. "
            "Set false only when the target input is currently unconnected."
        )
    )


class DisconnectInput(StrictModel):
    action: Literal["disconnect_input"]
    target: NodeRef
    input_index: int = 0


class SetNodePosition(StrictModel):
    action: Literal["set_node_position"]
    node: NodeRef
    position: list[float] = Field(min_length=2, max_length=2)


class SetNodeComment(StrictModel):
    action: Literal["set_node_comment"]
    node: NodeRef
    comment: str = Field(
        description=(
            "Documentation only. Changes the node comment and does NOT modify "
            "geometry, parameters, connections, or behavior. Use only when "
            "documentation is explicitly requested or enabled by preferences."
        )
    )


class HdaParameterTemplateBase(StrictModel):
    """Shared fields accepted by Classic Bridge HDA parameter templates."""

    name: str
    label: str
    # Classic Bridge applies defaults when these fields are omitted, but rejects
    # explicit JSON null.  A non-null annotation rejects LLM-emitted null while
    # the None default remains omission-only at the serialization boundary.
    help: str = None
    hidden: bool = None
    tags: dict[str, str] = None


class HdaFolderParameterTemplate(HdaParameterTemplateBase):
    type: Literal["folder"]
    children: list["HdaParameterTemplate"] = Field(default_factory=list)

    @model_validator(mode="after")
    def reject_folder_help_text(self) -> "HdaFolderParameterTemplate":
        if self.help is not None:
            raise ValueError("Folder HDA parameter templates do not support help text.")
        return self


class HdaFloatParameterTemplate(HdaParameterTemplateBase):
    type: Literal["float"]
    components: int = Field(default=1, ge=1)
    default: float | list[float] = None
    min: float = None
    max: float = None
    min_is_strict: bool = None
    max_is_strict: bool = None


class HdaIntParameterTemplate(HdaParameterTemplateBase):
    type: Literal["int"]
    components: int = Field(default=1, ge=1)
    default: int | list[int] = None
    min: int = None
    max: int = None
    min_is_strict: bool = None
    max_is_strict: bool = None


class HdaToggleParameterTemplate(HdaParameterTemplateBase):
    type: Literal["toggle"]
    default: bool = None


class HdaStringParameterTemplate(HdaParameterTemplateBase):
    type: Literal["string"]
    components: int = Field(default=1, ge=1)
    default: str | list[str] = None


class HdaMenuParameterTemplate(HdaParameterTemplateBase):
    type: Literal["menu"]
    items: list[str] = None
    labels: list[str] = None
    menu_items: list[str] = None
    menu_labels: list[str] = None
    default: int = None

    @model_validator(mode="after")
    def validate_menu_shape(self) -> "HdaMenuParameterTemplate":
        has_explicit_items = self.menu_items is not None
        has_explicit_labels = self.menu_labels is not None
        if has_explicit_items != has_explicit_labels:
            raise ValueError("HDA menu templates require both menu_items and menu_labels.")
        if has_explicit_items:
            if self.items is not None or self.labels is not None:
                raise ValueError("HDA menu templates cannot mix explicit and legacy item fields.")
            return self
        if not self.items:
            raise ValueError("HDA menu templates require a non-empty items list.")
        return self


HdaParameterTemplate = Annotated[
    Union[
        HdaFolderParameterTemplate,
        HdaFloatParameterTemplate,
        HdaIntParameterTemplate,
        HdaToggleParameterTemplate,
        HdaStringParameterTemplate,
        HdaMenuParameterTemplate,
    ],
    Field(discriminator="type"),
]
HdaFolderParameterTemplate.model_rebuild()


class CreateHda(StrictModel):
    """Exact Classic Bridge HDA conversion action."""

    action: Literal["create_hda"]
    node: NodeRef
    type_name: str
    label: str
    file_path: str
    min_inputs: int = 0
    max_inputs: int = 0


class InstallHdaParameterInterface(StrictModel):
    """Exact Classic Bridge HDA-definition interface action."""

    action: Literal["install_hda_parameter_interface"]
    node: NodeRef
    templates: list[HdaParameterTemplate]
    mode: Literal["replace"] = "replace"


# These templates intentionally mirror Classic Bridge's *ordinary node* spare
# parameter interface, which is deliberately different from the HDA-definition
# interface above.  In particular, it has no ``mode``, ``components``, help,
# hidden, or tag fields.  Controller Nulls use this action.
class NodeParameterTemplateBase(StrictModel):
    name: str
    label: str


class NodeFolderParameterTemplate(NodeParameterTemplateBase):
    type: Literal["folder"]
    children: list["NodeParameterTemplate"]


class NodeFloatParameterTemplate(NodeParameterTemplateBase):
    type: Literal["float"]
    default: float = None
    min: float = None
    max: float = None
    min_strict: bool = None
    max_strict: bool = None

    @model_validator(mode="after")
    def validate_range(self) -> "NodeFloatParameterTemplate":
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("min cannot be greater than max.")
        return self


class NodeIntParameterTemplate(NodeParameterTemplateBase):
    type: Literal["int"]
    default: int = None
    min: int = None
    max: int = None
    min_strict: bool = None
    max_strict: bool = None

    @model_validator(mode="after")
    def validate_range(self) -> "NodeIntParameterTemplate":
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("min cannot be greater than max.")
        return self


class NodeToggleParameterTemplate(NodeParameterTemplateBase):
    type: Literal["toggle"]
    default: bool = None


class NodeStringParameterTemplate(NodeParameterTemplateBase):
    type: Literal["string"]
    default: str = None


class NodeMenuItem(StrictModel):
    value: str
    label: str


class NodeMenuParameterTemplate(NodeParameterTemplateBase):
    type: Literal["menu"]
    items: list[NodeMenuItem] = None
    menu_items: list[str] = None
    menu_labels: list[str] = None
    default: str | int = None

    @model_validator(mode="after")
    def validate_menu_shape(self) -> "NodeMenuParameterTemplate":
        explicit_items = self.menu_items is not None
        explicit_labels = self.menu_labels is not None
        if explicit_items != explicit_labels:
            raise ValueError("menu templates require both menu_items and menu_labels.")
        if explicit_items:
            if self.items is not None:
                raise ValueError("menu templates cannot mix items with menu_items/menu_labels.")
            if not self.menu_items or not self.menu_labels:
                raise ValueError("menu_items and menu_labels must be non-empty.")
            if len(self.menu_items) != len(self.menu_labels):
                raise ValueError("menu_items and menu_labels must have the same length.")
            if self.default is not None:
                if isinstance(self.default, bool) or not isinstance(self.default, int):
                    raise ValueError("explicit menu default must be an integer index.")
                if not 0 <= self.default < len(self.menu_items):
                    raise ValueError("explicit menu default index is outside the available range.")
            return self
        if not self.items:
            raise ValueError("menu templates require a non-empty items list.")
        if self.default is not None:
            values = {item.value for item in self.items}
            if not isinstance(self.default, str) or self.default not in values:
                raise ValueError("menu default must be one of its item values.")
        return self


class NodeRampPoint(StrictModel):
    position: float
    value: float
    basis: str


class NodeRampParameterTemplate(NodeParameterTemplateBase):
    type: Literal["ramp"]
    ramp_type: Literal["float"]
    default: list[NodeRampPoint]


NodeParameterTemplate = Annotated[
    Union[
        NodeFolderParameterTemplate,
        NodeFloatParameterTemplate,
        NodeIntParameterTemplate,
        NodeToggleParameterTemplate,
        NodeStringParameterTemplate,
        NodeMenuParameterTemplate,
        NodeRampParameterTemplate,
    ],
    Field(discriminator="type"),
]
NodeFolderParameterTemplate.model_rebuild()


class InstallNodeParameterInterface(StrictModel):
    """Classic Bridge spare-parameter installation for an ordinary node."""

    action: Literal["install_node_parameter_interface"]
    node: NodeRef
    templates: list[NodeParameterTemplate]


class CreateNetworkBox(StrictModel):
    action: Literal["create_network_box"]
    id: Optional[str] = Field(
        default=None,
        description=(
            "Optional symbolic ID for this Network Box. Include it when a later "
            "PATCH operation will add nodes to this new box."
        ),
    )
    name: Optional[str] = Field(
        default=None,
        description=(
            "Optional internal Classic Bridge Network Box name, distinct from id. When "
            "supplied, it must match [A-Za-z0-9_.-]+. Generated boxes prefer meaningful "
            "role-based names such as BOX_GEOMETRY."
        ),
    )
    comment: Optional[str] = Field(
        default=None,
        description="Optional visible Network Box title or concise architectural note.",
    )
    color: list[float] = Field(
        default=None,
        min_length=3,
        max_length=3,
        description=(
            "Normalized RGB color. Omit only to use Classic Bridge's black default; "
            "generated logical boxes should explicitly use [0.0, 0.0, 0.0]."
        ),
    )
    parent: Optional[NodeRef] = Field(
        default=None,
        description="Network container in which to create the box; omit for the current SOP network.",
    )

    @field_validator("name")
    @classmethod
    def validate_bridge_network_box_name(cls, name: str | None) -> str | None:
        """Mirror Classic Bridge validate_network_box_name exactly."""
        if name is None:
            return None
        if re.fullmatch(r"[A-Za-z0-9_.-]+", name) is None:
            raise ValueError("network box name must match [A-Za-z0-9_.-]+.")
        return name

    @field_validator("color", mode="before")
    @classmethod
    def validate_bridge_rgb_color(cls, color: Any) -> list[float]:
        """Match Classic Bridge's normalized three-item RGB preflight contract."""
        if not isinstance(color, (list, tuple)) or len(color) != 3:
            raise ValueError("color must be a three-item RGB tuple or list.")
        for component in color:
            if isinstance(component, bool) or not isinstance(component, (int, float)):
                raise ValueError("color components must be numeric values from 0.0 to 1.0.")
            if not math.isfinite(float(component)) or not 0.0 <= float(component) <= 1.0:
                raise ValueError("color components must be numeric values from 0.0 to 1.0.")
        return [float(component) for component in color]


class AddNodesToNetworkBox(StrictModel):
    action: Literal["add_nodes_to_network_box"]
    box: NetworkBoxRef
    nodes: list[NodeRef] = Field(min_length=1)
    fit: bool = Field(
        default=True,
        description="Fit the Network Box around its affected contents after adding nodes.",
    )


class SetDisplayFlag(StrictModel):
    action: Literal["set_display_flag"]
    node: NodeRef
    enabled: bool


class SetRenderFlag(StrictModel):
    action: Literal["set_render_flag"]
    node: NodeRef
    enabled: bool


Operation = Annotated[
    Union[
        CreateNode,
        DeleteNode,
        SetParameter,
        SetExpression,
        ConnectNodes,
        DisconnectInput,
        SetNodePosition,
        SetNodeComment,
        CreateHda,
        InstallHdaParameterInterface,
        InstallNodeParameterInterface,
        CreateNetworkBox,
        AddNodesToNetworkBox,
        SetDisplayFlag,
        SetRenderFlag,
    ],
    Field(discriminator="action"),
]


class AgentResponse(StrictModel):
    message: str
    patch: list[Operation]
    warnings: list[str] = Field(default_factory=list)


class GenerationStage(StrictModel):
    """A concise non-reasoning outline item for one bounded PATCH fragment."""

    id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    goal: str = Field(min_length=1)
    role: StageRole = "general"


class GenerationPlan(StrictModel):
    """A bounded generation outline; it intentionally contains no PATCH data."""

    summary: str = Field(min_length=1)
    complexity: Literal["simple", "moderate", "complex"]
    stages: list[GenerationStage] = Field(min_length=1, max_length=MAX_GENERATION_STAGES)

    @model_validator(mode="after")
    def validate_unique_stage_ids(self) -> "GenerationPlan":
        stage_ids = [stage.id for stage in self.stages]
        if len(stage_ids) != len(set(stage_ids)):
            raise ValueError("Generation plan stage ids must be unique.")
        return self


class StagePatchResponse(StrictModel):
    """Only the new operations generated for one plan stage."""

    stage_id: str = Field(min_length=1)
    message: str
    operations: list[Operation]


class BridgeCheckDiagnostic(StrictModel):
    """One structured, zero-based Classic Bridge preflight failure."""

    operation_index: int = Field(ge=0)
    action: str = None
    message: str = Field(min_length=1)


class HoudiniParameterTupleCapability(StrictModel):
    """Bounded installed metadata for one Houdini parameter tuple."""

    tuple_name: str = Field(min_length=1, max_length=128)
    label: str = Field(max_length=256)
    component_names: list[str] = Field(min_length=1, max_length=16)
    parameter_type: str | None = Field(default=None, max_length=64)


class HoudiniOperatorCandidateCapability(StrictModel):
    """One installed SOP candidate offered only when an exact lookup failed."""

    actual_type_name: str = Field(min_length=1, max_length=256)
    type_label: str | None = Field(default=None, max_length=256)


class HoudiniNodeTypeCapability(StrictModel):
    """Exact installed-Houdini SOP type lookup supplied by trusted panel code."""

    requested_type_name: str = Field(min_length=1, max_length=256)
    actual_type_name: str | None = Field(default=None, max_length=256)
    exists: bool
    category: Literal["Sop"] = "Sop"
    type_label: str | None = Field(default=None, max_length=256)
    parameter_tuples: list[HoudiniParameterTupleCapability] = Field(
        default_factory=list, max_length=256
    )
    operator_candidates: list[HoudiniOperatorCandidateCapability] = Field(
        default_factory=list, max_length=5
    )

    @model_validator(mode="after")
    def validate_lookup_consistency(self) -> "HoudiniNodeTypeCapability":
        if self.exists and self.actual_type_name is None:
            raise ValueError("An installed node type requires its actual type name.")
        if self.exists and self.operator_candidates:
            raise ValueError("An installed node type cannot contain replacement candidates.")
        if not self.exists and (self.actual_type_name is not None or self.parameter_tuples):
            raise ValueError("A missing node type cannot contain installed metadata.")
        return self


class HoudiniCapabilities(StrictModel):
    """Ephemeral metadata for only the SOP types affected by Bridge errors."""

    node_types: list[HoudiniNodeTypeCapability] = Field(
        default_factory=list, max_length=8
    )


class StageSplitResponse(StrictModel):
    """A bounded replacement outline for one output-truncated PATCH stage."""

    parent_stage_id: str = Field(min_length=1)
    stages: list[GenerationStage] = Field(min_length=2, max_length=MAX_GENERATION_STAGES)

    @model_validator(mode="after")
    def validate_unique_child_stage_ids(self) -> "StageSplitResponse":
        stage_ids = [stage.id for stage in self.stages]
        if len(stage_ids) != len(set(stage_ids)):
            raise ValueError("Stage split child ids must be unique.")
        if self.parent_stage_id in stage_ids:
            raise ValueError("Stage split child ids must not reuse the parent stage id.")
        return self


class FollowupSuggestion(StrictModel):
    """A user-controlled next-request suggestion after successful execution."""

    title: str = Field(min_length=1, max_length=80)
    prompt: str = Field(min_length=1, max_length=500)


class FollowupResponse(StrictModel):
    suggestions: list[FollowupSuggestion] = Field(default_factory=list, max_length=3)


class ReviewIssue(StrictModel):
    """One concrete intent/completeness concern in a checked PATCH."""

    category: Literal[
        "missing_requirement",
        "unnecessary_change",
        "semantic_concern",
    ]
    message: str


class IntentReviewResponse(StrictModel):
    """Structured diagnosis of whether a checked PATCH meets user intent."""

    passed: bool
    summary: str
    issues: list[ReviewIssue] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_issue_consistency(self) -> "IntentReviewResponse":
        if self.passed and self.issues:
            raise ValueError("A passing Intent Review must not include issues.")
        if not self.passed and not self.issues:
            raise ValueError("A failing Intent Review must include at least one issue.")
        return self

OBJECT_CATEGORY_CONTAINER_TYPES = frozenset({"geo"})
_HOUDINI_AUTO_GENERATED_NODE_NAME = re.compile(r"(?:box|null|merge)\d+", re.IGNORECASE)
_SIMPLE_RELATIVE_CHANNEL_REFERENCE = re.compile(
    r'''(?<![\w$])\$?(?:ch|chf|chi)\s*\(\s*(?P<quote>["'])\.\./(?P<node>[^/"']+)/(?P<parameter>[^/"']+)(?P=quote)\s*\)'''
)


def validate_local_semantics(
    result: AgentResponse,
    *,
    proposal_scope: ProposalScope | None = None,
) -> list[str]:
    """Validate only PATCH relationships knowable without Houdini.

    Installed Houdini remains authoritative for operator names, parameter names,
    and topology.  This deliberately checks only symbolic references and the
    explicit container/HDA relationships carried by the PATCH itself.
    """
    errors: list[str] = []
    known_ids: dict[str, str] = {}
    planned_node_types: dict[str, str] = {}
    planned_node_parents: dict[str, str | None] = {}
    planned_network_box_parents: dict[str, str | None] = {}
    converted_hda_assets: dict[str, int] = {}
    declared_interface_controls: dict[str, set[str]] = {}
    installed_interface_controls: dict[str, set[str]] = {}

    scoped_current_sop = (
        proposal_scope is not None
        and proposal_scope.context_mode == "current_network"
        and proposal_scope.root_category.casefold() == "sop"
    )
    scoped_root_path = (
        posixpath.normpath(proposal_scope.root_path)
        if scoped_current_sop and proposal_scope is not None
        else None
    )

    def check_frozen_sop_parent_scope(
        parent: NodeRef | None, operation_index: int
    ) -> None:
        """Reject explicit existing parent paths that leave a frozen SOP root."""
        if (
            scoped_root_path is None
            or not isinstance(parent, ExistingNode)
        ):
            return
        resolved_parent = (
            posixpath.normpath(parent.path)
            if parent.path.startswith("/")
            else posixpath.normpath(posixpath.join(scoped_root_path, parent.path))
        )
        if resolved_parent != scoped_root_path and not resolved_parent.startswith(
            scoped_root_path + "/"
        ):
            errors.append(
                "Operation %d: explicit parent path %r resolves outside frozen "
                "Current Network SOP scope %r."
                % (operation_index, parent.path, scoped_root_path)
            )

    def interface_leaf_names(templates: list[NodeParameterTemplate]) -> set[str]:
        names: set[str] = set()
        for template in templates:
            if isinstance(template, NodeFolderParameterTemplate):
                names.update(interface_leaf_names(template.children))
            else:
                names.add(template.name)
        return names

    # This intentionally looks ahead only at metadata declared by the PATCH,
    # not at installed Houdini parameters.  It lets us catch a deterministic
    # ordering error: a planned spare parameter being used before its own
    # install_node_parameter_interface operation.
    for operation in result.patch:
        if (
            isinstance(operation, InstallNodeParameterInterface)
            and isinstance(operation.node, CreatedNode)
        ):
            declared_interface_controls.setdefault(operation.node.ref, set()).update(
                interface_leaf_names(operation.templates)
            )

    planned_node_type_declarations = {
        operation.id: operation.node_type_name
        for operation in result.patch
        if isinstance(operation, CreateNode)
    }
    planned_nodes_by_id = {
        operation.id: operation
        for operation in result.patch
        if isinstance(operation, CreateNode)
    }
    controller_interface_nodes = {
        node_id
        for node_id, controls in declared_interface_controls.items()
        if controls and planned_node_type_declarations.get(node_id) == "null"
    }

    def has_meaningful_name(node: CreateNode) -> bool:
        return isinstance(node.name, str) and bool(node.name.strip())

    def has_auto_generated_houdini_name(node: CreateNode) -> bool:
        return bool(
            isinstance(node.name, str)
            and _HOUDINI_AUTO_GENERATED_NODE_NAME.fullmatch(node.name.strip())
        )

    created_node_ids = set(planned_nodes_by_id)
    is_new_procedural_network = (
        len(planned_nodes_by_id) >= 2
        and any(
            isinstance(operation, ConnectNodes)
            and isinstance(operation.source, CreatedNode)
            and isinstance(operation.target, CreatedNode)
            and operation.source.ref in created_node_ids
            and operation.target.ref in created_node_ids
            for operation in result.patch
        )
    )
    if is_new_procedural_network:
        for index, operation in enumerate(result.patch):
            if isinstance(operation, CreateNode):
                if not has_meaningful_name(operation):
                    errors.append(
                        "Operation %d: new procedural-network create_node %r must provide "
                        "an explicit meaningful name; PATCH id is symbolic only."
                        % (index, operation.id)
                    )
                elif has_auto_generated_houdini_name(operation):
                    errors.append(
                        "Operation %d: new procedural-network create_node name %r resembles "
                        "a Houdini auto-generated name; use a meaningful role-based name."
                        % (index, operation.name)
                    )
    def planned_node_for_channel_target(
        target_name: str,
    ) -> tuple[CreateNode | None, str | None]:
        """Find only deterministic planned-node matches for a simple channel path.

        An unmatched path remains an existing-scene reference.  PATCH ids are
        considered solely to catch the common error of using an id as a Houdini
        node name; they are never accepted as a valid expression path.
        """
        for node in planned_nodes_by_id.values():
            if node.name == target_name:
                return node, "actual_name"
        target_folded = target_name.casefold()
        for node in planned_nodes_by_id.values():
            if node.id.casefold() == target_folded:
                return node, "symbolic_id"
        for node in planned_nodes_by_id.values():
            if isinstance(node.name, str) and node.name.casefold() == target_folded:
                return node, "casefolded_actual_name"
        return None, None

    def check_channel_reference(
        operation: SetExpression, operation_index: int
    ) -> None:
        """Check only simple relative references to deterministically planned nodes."""
        for match in _SIMPLE_RELATIVE_CHANNEL_REFERENCE.finditer(operation.expression):
            target_name = match.group("node")
            parameter_name = match.group("parameter")
            target_node, match_kind = planned_node_for_channel_target(target_name)
            if target_node is None:
                # This can legitimately reference an existing Houdini node.
                continue
            if not has_meaningful_name(target_node):
                errors.append(
                    "Operation %d: relative channel path %r targets planned node id %r, "
                    "which has no explicit create_node.name. PATCH ids are not Houdini "
                    "node names."
                    % (operation_index, target_name, target_node.id)
                )
                continue
            if match_kind != "actual_name":
                errors.append(
                    "Operation %d: relative channel path uses %r for planned node id %r, "
                    "but its actual create_node.name is %r."
                    % (operation_index, target_name, target_node.id, target_node.name)
                )
                continue
            if (
                target_node.id in controller_interface_nodes
                and parameter_name in declared_interface_controls.get(target_node.id, set())
                and parameter_name
                not in installed_interface_controls.get(target_node.id, set())
            ):
                errors.append(
                    "Operation %d: planned controller parameter %r on node %r must be "
                    "installed with install_node_parameter_interface before its channel "
                    "expression is used."
                    % (operation_index, parameter_name, target_node.id)
                )

    for controller_id in controller_interface_nodes:
        controller = planned_nodes_by_id.get(controller_id)
        if controller is not None and not has_meaningful_name(controller):
            errors.append(
                "Planned Controller Null %r with custom controls must provide a meaningful "
                "explicit create_node.name for channel paths."
                % controller_id
            )

    def check_node_ref(ref: NodeRef, operation_index: int) -> None:
        if isinstance(ref, CreatedNode):
            if ref.ref not in known_ids:
                errors.append(
                    f"Operation {operation_index}: "
                    f"unknown or forward ref '{ref.ref}'"
                )
            elif known_ids[ref.ref] != "node":
                errors.append(
                    f"Operation {operation_index}: ref '{ref.ref}' is not a node"
                )

    def check_network_box_ref(ref: NetworkBoxRef, operation_index: int) -> None:
        if isinstance(ref, CreatedNetworkBox):
            if ref.ref not in known_ids:
                errors.append(
                    f"Operation {operation_index}: "
                    f"unknown or forward ref '{ref.ref}'"
                )
            elif known_ids[ref.ref] != "network_box":
                errors.append(
                    f"Operation {operation_index}: ref '{ref.ref}' is not a network box"
                )

    def record_id(identifier: str, kind: str, operation_index: int) -> bool:
        if identifier in known_ids:
            errors.append(f"Operation {operation_index}: duplicate id '{identifier}'")
            return False
        known_ids[identifier] = kind
        return True

    def node_parent_id(ref: NodeRef | None) -> str | None:
        return ref.ref if isinstance(ref, CreatedNode) else None

    def is_inside_asset(node_id: str, asset_id: str) -> bool:
        """Walk only explicit planned parent refs; never infer HOM hierarchy."""
        seen: set[str] = set()
        current = node_id
        while current not in seen:
            seen.add(current)
            parent = planned_node_parents.get(current)
            if parent == asset_id:
                return True
            if parent is None:
                return False
            current = parent
        return False

    def containing_converted_asset(parent_id: str | None) -> str | None:
        if parent_id is None:
            return None
        if parent_id in converted_hda_assets:
            return parent_id
        for asset_id in converted_hda_assets:
            if is_inside_asset(parent_id, asset_id):
                return asset_id
        return None

    def report_late_internal_construction(
        operation_index: int, asset_id: str, detail: str
    ) -> None:
        errors.append(
            "Operation %d: HDA asset '%s' was converted before %s; "
            "construct and organize its internals before create_hda."
            % (operation_index, asset_id, detail)
        )

    def report_if_late_node_parent(operation_index: int, parent_id: str | None, detail: str) -> None:
        asset_id = containing_converted_asset(parent_id)
        if asset_id is not None:
            report_late_internal_construction(operation_index, asset_id, detail)

    def report_if_late_internal_node_ref(
        operation_index: int, ref: NodeRef, detail: str, *, allow_asset: str | None = None
    ) -> None:
        if not isinstance(ref, CreatedNode):
            return
        if ref.ref == allow_asset:
            return
        asset_id = containing_converted_asset(ref.ref)
        if asset_id is not None:
            report_late_internal_construction(operation_index, asset_id, detail)

    for index, operation in enumerate(result.patch):
        if isinstance(operation, CreateNode):
            if operation.parent is not None:
                check_node_ref(operation.parent, index)
            check_frozen_sop_parent_scope(operation.parent, index)
            if (
                scoped_root_path is not None
                and operation.node_type_name.casefold()
                in OBJECT_CATEGORY_CONTAINER_TYPES
            ):
                errors.append(
                    "Operation %d: cannot create Object-category container %r inside "
                    "Current Network SOP scope %r. Create requested SOP nodes directly "
                    "in the frozen SOP root."
                    % (index, operation.node_type_name, scoped_root_path)
                )
            parent_id = node_parent_id(operation.parent)
            report_if_late_node_parent(index, parent_id, "a child node was created")
            if record_id(operation.id, "node", index):
                planned_node_types[operation.id] = operation.node_type_name
                planned_node_parents[operation.id] = parent_id

        elif isinstance(operation, CreateNetworkBox):
            if operation.parent is not None:
                check_node_ref(operation.parent, index)
            check_frozen_sop_parent_scope(operation.parent, index)
            parent_id = node_parent_id(operation.parent)
            report_if_late_node_parent(index, parent_id, "organizational content was created")
            if operation.id is not None and record_id(operation.id, "network_box", index):
                planned_network_box_parents[operation.id] = parent_id

        elif isinstance(operation, AddNodesToNetworkBox):
            check_network_box_ref(operation.box, index)
            box_parent = (
                planned_network_box_parents.get(operation.box.ref)
                if isinstance(operation.box, CreatedNetworkBox)
                else None
            )
            if isinstance(operation.box, CreatedNetworkBox):
                report_if_late_node_parent(index, box_parent, "Network Box contents were modified")
            for node in operation.nodes:
                check_node_ref(node, index)
                if isinstance(node, CreatedNode):
                    node_parent = planned_node_parents.get(node.ref)
                    if (
                        isinstance(operation.box, CreatedNetworkBox)
                        and operation.box.ref in planned_network_box_parents
                        and node.ref in planned_node_parents
                        and node_parent != box_parent
                    ):
                        errors.append(
                            "Operation %d: node '%s' belongs to container %r, "
                            "not Network Box '%s' container %r."
                            % (
                                index,
                                node.ref,
                                node_parent,
                                operation.box.ref,
                                box_parent,
                            )
                        )
                    report_if_late_internal_node_ref(
                        index, node, "Network Box contents were modified"
                    )

        elif isinstance(operation, SetParameter):
            check_node_ref(operation.node, index)
            if isinstance(operation.node, CreatedNode):
                declared_controls = declared_interface_controls.get(operation.node.ref, set())
                installed_controls = installed_interface_controls.get(operation.node.ref, set())
                if (
                    operation.parameter in declared_controls
                    and operation.parameter not in installed_controls
                ):
                    errors.append(
                        "Operation %d: planned custom parameter '%s' on node '%s' "
                        "must be installed with install_node_parameter_interface before use."
                        % (index, operation.parameter, operation.node.ref)
                    )
            if (
                controller_interface_nodes
                and isinstance(operation.value, str)
                and re.match(r"^\s*\$?ch\s*\(", operation.value)
            ):
                errors.append(
                    "Operation %d: controller-driven channel expressions must use "
                    "set_expression, not set_parameter."
                    % index
                )
            report_if_late_internal_node_ref(index, operation.node, "an internal node was modified")

        elif isinstance(operation, SetExpression):
            check_node_ref(operation.node, index)
            check_channel_reference(operation, index)
            if isinstance(operation.node, CreatedNode):
                declared_controls = declared_interface_controls.get(operation.node.ref, set())
                installed_controls = installed_interface_controls.get(operation.node.ref, set())
                if (
                    operation.parameter in declared_controls
                    and operation.parameter not in installed_controls
                ):
                    errors.append(
                        "Operation %d: planned custom parameter '%s' on node '%s' "
                        "must be installed with install_node_parameter_interface before use."
                        % (index, operation.parameter, operation.node.ref)
                    )
            report_if_late_internal_node_ref(index, operation.node, "an internal node was modified")

        elif isinstance(operation, ConnectNodes):
            check_node_ref(operation.source, index)
            check_node_ref(operation.target, index)
            for endpoint, role in ((operation.source, "source"), (operation.target, "target")):
                if (
                    isinstance(endpoint, CreatedNode)
                    and endpoint.ref in controller_interface_nodes
                ):
                    errors.append(
                        "Operation %d: Controller Null %r must remain wire-free; it cannot "
                        "be connect_nodes.%s."
                        % (index, endpoint.ref, role)
                    )
            report_if_late_internal_node_ref(index, operation.source, "internal wiring was modified")
            report_if_late_internal_node_ref(index, operation.target, "internal wiring was modified")

        elif isinstance(operation, DisconnectInput):
            check_node_ref(operation.target, index)
            report_if_late_internal_node_ref(index, operation.target, "internal wiring was modified")

        elif isinstance(operation, DeleteNode):
            check_node_ref(operation.node, index)
            report_if_late_internal_node_ref(index, operation.node, "an internal node was modified")

        elif isinstance(operation, SetNodePosition):
            check_node_ref(operation.node, index)
            report_if_late_internal_node_ref(index, operation.node, "an internal node was modified")

        elif isinstance(operation, SetNodeComment):
            check_node_ref(operation.node, index)
            report_if_late_internal_node_ref(index, operation.node, "an internal node was modified")

        elif isinstance(operation, CreateHda):
            check_node_ref(operation.node, index)
            if isinstance(operation.node, CreatedNode):
                node_type = planned_node_types.get(operation.node.ref)
                if node_type is not None and node_type != "subnet":
                    errors.append(
                        "Operation %d: create_hda target '%s' must be a planned subnet node, not '%s'."
                        % (index, operation.node.ref, node_type)
                    )
                if known_ids.get(operation.node.ref) == "node":
                    converted_hda_assets[operation.node.ref] = index

        elif isinstance(operation, InstallHdaParameterInterface):
            check_node_ref(operation.node, index)
            if (
                isinstance(operation.node, CreatedNode)
                and known_ids.get(operation.node.ref) == "node"
            ):
                if operation.node.ref not in converted_hda_assets:
                    errors.append(
                        "Operation %d: install_hda_parameter_interface for generated asset '%s' "
                        "must follow create_hda on that same asset."
                        % (index, operation.node.ref)
                    )
                report_if_late_internal_node_ref(
                    index,
                    operation.node,
                    "an internal node was modified",
                    allow_asset=operation.node.ref,
                )

        elif isinstance(operation, InstallNodeParameterInterface):
            check_node_ref(operation.node, index)
            if isinstance(operation.node, CreatedNode) and known_ids.get(operation.node.ref) == "node":
                installed_interface_controls.setdefault(operation.node.ref, set()).update(
                    interface_leaf_names(operation.templates)
                )
            report_if_late_internal_node_ref(index, operation.node, "an internal node was modified")

        elif isinstance(operation, SetDisplayFlag):
            check_node_ref(operation.node, index)
            report_if_late_internal_node_ref(index, operation.node, "an internal node was modified")

        elif isinstance(operation, SetRenderFlag):
            check_node_ref(operation.node, index)
            report_if_late_internal_node_ref(index, operation.node, "an internal node was modified")

    return errors
