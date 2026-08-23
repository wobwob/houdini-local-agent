import json
from typing import Annotated, Any, Literal, Optional, Union

import httpx
from pydantic import BaseModel, ConfigDict, Field


OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
MODEL = "qwen3.5:9b"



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