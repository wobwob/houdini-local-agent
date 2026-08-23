from typing import TypeVar

import httpx
from pydantic import BaseModel

from .models import AgentResponse


OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
DEFAULT_MODEL = "qwen3.5:9b"


StructuredResponse = TypeVar("StructuredResponse", bound=BaseModel)


def generate_structured_response(
    *,
    system_prompt: str,
    user_prompt: str,
    response_model: type[StructuredResponse],
    model: str = DEFAULT_MODEL,
    think: bool | None = None,
) -> StructuredResponse:
    """Ask Ollama for one Pydantic-validated local structured response."""
    schema = response_model.model_json_schema()

    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": system_prompt,
            },
            {
                "role": "user",
                "content": user_prompt,
            },
        ],
        "stream": False,
        "format": schema,
        "options": {
            "temperature": 0,
        },
    }
    if think is not None:
        payload["think"] = think

    response = httpx.post(
        OLLAMA_URL,
        json=payload,
        timeout=120.0,
    )
    response.raise_for_status()

    raw = response.json()
    content = raw["message"]["content"]
    return response_model.model_validate_json(content)


def generate_patch(
    *,
    system_prompt: str,
    user_prompt: str,
    model: str = DEFAULT_MODEL,
) -> AgentResponse:
    return generate_structured_response(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        response_model=AgentResponse,
        model=model,
    )
