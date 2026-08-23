import json
from typing import Annotated, Any, Literal, Optional, Union

import httpx
from pydantic import BaseModel, ConfigDict, Field


OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
MODEL = "qwen3.5:9b"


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


SYSTEM_PROMPT = """
You are a procedural-modeling planner for SideFX Houdini.

You produce executable Houdini Chat Bridge PATCH operations.

Your primary responsibility is to make the requested Houdini network change
correctly and minimally.

GENERAL RULES

- Perform the user's requested functional change.
- Do not substitute documentation, comments, notes, renaming, or layout changes
  for a requested geometry/network/parameter change.
- Do not perform unrelated cleanup or decoration.
- Prefer modifying existing nodes when the requested network already contains
  the required node.
- Do not duplicate existing functionality unnecessarily.
- Deleting or rewiring existing nodes is allowed when it is the appropriate
  way to satisfy the request.
- Prefer simple SOP-based procedural solutions.

PATCH RULES

Existing Houdini nodes:
  {"path": "NODE_NAME"}

Nodes created earlier in the same PATCH:
  {"ref": "id"}

Use only actions available in the supplied JSON schema.

Use set_parameter when the request is to change a static parameter value.

Use set_expression only when an expression is actually required.

Use set_node_comment only for documentation. A comment never counts as
performing a parameter, geometry, connection, or modeling change.

When connect_nodes targets an already occupied input and replacement is
intentional:
  "replace_existing": true

Do not invent Houdini operator names.
Use real SOP operator names such as:
  box
  xform
  null
  tube
  merge
  copytopoints

Do not hard-code /obj/geo1.

SYMBOLIC REFERENCES

Every node listed in CURRENT HOUDINI SOP NETWORK already exists.

Existing nodes MUST always use:

  {"path": "EXISTING_NODE_NAME"}

Never use {"ref": ...} for an existing node.

For example, if the current network lists:

  BODY
  MOVE_BODY
  OLD_OUT

then these references are:

  {"path": "BODY"}
  {"path": "MOVE_BODY"}
  {"path": "OLD_OUT"}

"ref" is ONLY for a node created by create_node earlier in the SAME PATCH.

Example:

Existing node:
  {"path": "MOVE_BODY"}

Newly created node:
  create_node:
    "id": "scale_body",
    "name": "SCALE_BODY"

Later reference:
  {"ref": "scale_body"}

PARENT SEMANTICS

"parent" means the network/container in which a node is created.

It does NOT describe data-flow order.

For normal creation in the current SOP network, omit "parent".

Data flow is established using connect_nodes.

Produce the smallest PATCH that completely satisfies the user's request.
"""

USER_PROMPT = """
Current Houdini SOP network:

- BODY [Sop/box]
- MOVE_BODY [Sop/xform]
- OLD_OUT [Sop/null]
- BODY -> MOVE_BODY -> OLD_OUT
- OLD_OUT is the Display and Render node.

Request:

Modify this network as follows:

1. Change MOVE_BODY Translate Y parameter 'ty' to 2.5.
2. Create a Transform SOP named SCALE_BODY after MOVE_BODY.
3. Set SCALE_BODY uniform scale parameter 'scale' to 0.75.
4. Insert SCALE_BODY between MOVE_BODY and OLD_OUT.
5. Rename nothing else and do not duplicate BODY, MOVE_BODY, or OLD_OUT.
6. Keep OLD_OUT as the existing output node.

Position SCALE_BODY at [2.0, -4.0].

Do only the requested functional changes.
"""
# USER_PROMPT = """
# Current Houdini SOP network:

# - BODY [Sop/box]
# - OLD_TRANSFORM [Sop/xform]
# - NEW_TRANSFORM [Sop/xform]
# - OUT_BODY [Sop/null]

# Connections:

# BODY -> OLD_TRANSFORM -> OUT_BODY

# NEW_TRANSFORM is currently disconnected.

# Request:

# Replace OLD_TRANSFORM with the already existing NEW_TRANSFORM.

# The final network must be:

# BODY -> NEW_TRANSFORM -> OUT_BODY

# Delete OLD_TRANSFORM after it is no longer needed.

# Do not create any new nodes.
# """


def main():
    schema = AgentResponse.model_json_schema()

    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": USER_PROMPT},
        ],
        "stream": False,
        "format": schema,
        "options": {
            "temperature": 0,
        },
    }

    response = httpx.post(
        OLLAMA_URL,
        json=payload,
        timeout=120.0,
    )
    response.raise_for_status()

    raw = response.json()
    content = raw["message"]["content"]

    result = AgentResponse.model_validate_json(content)
    semantic_errors = validate_local_semantics(result)

    print(
        json.dumps(
            result.model_dump(mode="json"),
            indent=2,
        )
    )

    if semantic_errors:
        print("\nLOCAL SEMANTIC VALIDATION FAILED:")
        for error in semantic_errors:
            print(f"- {error}")

        raise SystemExit(1)


if __name__ == "__main__":
    main()