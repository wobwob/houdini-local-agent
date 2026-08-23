from typing import Annotated, Any, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

# ------------------------------------------------------------------
# Bridge references
# ------------------------------------------------------------------

class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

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
        description="Requested Houdini node instance name."
    )

    position: Optional[list[float]] = Field(
        default=None,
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
    language: Optional[str] = None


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
    position: list[float]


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
        SetDisplayFlag,
        SetRenderFlag,
    ],
    Field(discriminator="action"),
]


class AgentResponse(StrictModel):
    message: str
    patch: list[Operation]
    warnings: list[str] = Field(default_factory=list)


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

def validate_local_semantics(result: AgentResponse) -> list[str]:
    errors: list[str] = []
    known_ids: set[str] = set()

    def check_ref(ref: NodeRef, operation_index: int):
        if isinstance(ref, CreatedNode):
            if ref.ref not in known_ids:
                errors.append(
                    f"Operation {operation_index}: "
                    f"unknown or forward ref '{ref.ref}'"
                )

    for index, operation in enumerate(result.patch):
        if isinstance(operation, CreateNode):
            if operation.id in known_ids:
                errors.append(
                    f"Operation {index}: duplicate id '{operation.id}'"
                )

            if operation.parent is not None:
                check_ref(operation.parent, index)

            known_ids.add(operation.id)

        elif isinstance(operation, SetParameter):
            check_ref(operation.node, index)

        elif isinstance(operation, SetExpression):
            check_ref(operation.node, index)

        elif isinstance(operation, ConnectNodes):
            check_ref(operation.source, index)
            check_ref(operation.target, index)

        elif isinstance(operation, DisconnectInput):
            check_ref(operation.target, index)

        elif isinstance(operation, DeleteNode):
            check_ref(operation.node, index)

        elif isinstance(operation, SetNodePosition):
            check_ref(operation.node, index)

        elif isinstance(operation, SetNodeComment):
            check_ref(operation.node, index)

        elif isinstance(operation, SetDisplayFlag):
            check_ref(operation.node, index)

        elif isinstance(operation, SetRenderFlag):
            check_ref(operation.node, index)

    return errors
