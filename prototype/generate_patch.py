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
        description="ID of a node created earlier in this same PATCH."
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
    id: Optional[str] = Field(
        default=None,
        description="Symbolic ID used to reference this newly created node later in the PATCH.",
    )
    node_type_name: str = Field(
        description="Real Houdini SOP operator type name, for example box, xform, null, tube."
    )
    name: Optional[str] = None
    position: Optional[list[float]] = None
    parent: Optional[NodeRef] = None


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
    input_index: int = 0
    output_index: int = 0
    replace_existing: bool = False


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

Produce the smallest PATCH that completely satisfies the user's request.
"""


USER_PROMPT = """
Current Houdini SOP network:

- BODY [Sop/box]
- MOVE_BODY [Sop/xform]
- OUT_BODY [Sop/null]
- BODY -> MOVE_BODY -> OUT_BODY

Request:

Change MOVE_BODY so its Translate Y parameter 'ty' is 2.5.
Do not create any new nodes.
"""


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

    print(
        json.dumps(
            result.model_dump(mode="json"),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()