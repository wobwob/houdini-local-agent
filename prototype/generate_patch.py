import json
from typing import Any, Literal, Optional, Union

import httpx
from pydantic import BaseModel


OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
MODEL = "qwen3.5:9b"


# ------------------------------------------------------------------
# Bridge references
# ------------------------------------------------------------------

class ExistingNode(BaseModel):
    path: str


class CreatedNode(BaseModel):
    ref: str


NodeRef = Union[ExistingNode, CreatedNode]


# ------------------------------------------------------------------
# Core Bridge operations
#
# This is deliberately only the first subset.
# It already permits normal editing of existing Houdini networks.
# ------------------------------------------------------------------

class CreateNode(BaseModel):
    action: Literal["create_node"]
    id: Optional[str] = None
    node_type_name: str
    name: Optional[str] = None
    position: Optional[list[float]] = None
    parent: Optional[NodeRef] = None


class DeleteNode(BaseModel):
    action: Literal["delete_node"]
    node: NodeRef


class SetParameter(BaseModel):
    action: Literal["set_parameter"]
    node: NodeRef
    parameter: str
    value: Any


class SetExpression(BaseModel):
    action: Literal["set_expression"]
    node: NodeRef
    parameter: str
    expression: str
    language: Optional[str] = None


class ConnectNodes(BaseModel):
    action: Literal["connect_nodes"]
    source: NodeRef
    target: NodeRef
    input_index: int = 0
    output_index: int = 0
    replace_existing: bool = False


class DisconnectInput(BaseModel):
    action: Literal["disconnect_input"]
    target: NodeRef
    input_index: int = 0


class SetNodePosition(BaseModel):
    action: Literal["set_node_position"]
    node: NodeRef
    position: list[float]


class SetNodeComment(BaseModel):
    action: Literal["set_node_comment"]
    node: NodeRef
    comment: str


class SetDisplayFlag(BaseModel):
    action: Literal["set_display_flag"]
    node: NodeRef
    enabled: bool


class SetRenderFlag(BaseModel):
    action: Literal["set_render_flag"]
    node: NodeRef
    enabled: bool


Operation = Union[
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
]


class AgentResponse(BaseModel):
    message: str
    patch: list[Operation]
    warnings: list[str] = []


SYSTEM_PROMPT = """
You are a procedural-modeling planner for SideFX Houdini.

You do NOT execute Python, shell commands, HOM, or arbitrary code.
You produce Houdini Chat Bridge PATCH operations.

IMPORTANT PATCH RULES:

- Existing Houdini nodes use:
    {"path": "NODE_NAME"}

- Nodes created earlier in the same PATCH use:
    {"ref": "id"}

- Do not invent action names.
- Do not invent wrapper structures around PATCH operations.
- Do not use absolute /obj/geo1 paths.
- Work inside the supplied current SOP context.
- Prefer modifying/reusing existing nodes when appropriate instead of
  duplicating the network.
- Rewiring existing inputs is normal and allowed.
- If connect_nodes should replace an occupied target input, set:
    "replace_existing": true
- Deleting obsolete nodes is allowed when the requested change requires it.
- Prefer simple SOP solutions.
- Produce readable procedural networks.
- Do not create unnecessary nodes.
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