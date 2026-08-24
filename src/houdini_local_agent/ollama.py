import json
from typing import TypeVar

import httpx
from pydantic import BaseModel

from .models import AgentResponse


OLLAMA_BASE_URL = "http://127.0.0.1:11434"
OLLAMA_URL = "%s/api/chat" % OLLAMA_BASE_URL
OLLAMA_TAGS_URL = "%s/api/tags" % OLLAMA_BASE_URL
DEFAULT_MODEL = "qwen3.5:9b"
OLLAMA_TIMEOUT_SECONDS = 120.0
# Keep the explicitly selected local model resident briefly across the direct
# Generate → repair/review lineage. This is request-scoped Ollama behavior;
# it does not start, pull, stop, or otherwise manage models.
OLLAMA_INFERENCE_KEEP_ALIVE = "60s"
MAX_LOCAL_MODELS = 64
PLAN_OUTPUT_TOKEN_LIMIT = 700
STAGE_PATCH_OUTPUT_TOKEN_LIMIT = 2200
STAGE_PATCH_RETRY_OUTPUT_TOKEN_LIMIT = 3200
STAGE_SPLIT_OUTPUT_TOKEN_LIMIT = 700
# The direct simple-agent path intentionally has one bounded complete-PATCH
# budget. Requests that exceed it must be split by the user rather than routed
# into the parked staged-generation experiment.
SIMPLE_PATCH_OUTPUT_TOKEN_LIMIT = 4200
# A direct Bridge Repair must return a complete replacement PATCH. Keep its
# normal budget aligned with the simple direct path, but permit one larger,
# explicitly named retry only after Ollama reports a length stop.
DIRECT_BRIDGE_REPAIR_OUTPUT_TOKEN_LIMIT = SIMPLE_PATCH_OUTPUT_TOKEN_LIMIT
DIRECT_BRIDGE_REPAIR_RETRY_OUTPUT_TOKEN_LIMIT = 7200
REVIEW_OUTPUT_TOKEN_LIMIT = 900
FOLLOWUP_OUTPUT_TOKEN_LIMIT = 500


StructuredResponse = TypeVar("StructuredResponse", bound=BaseModel)


class OllamaRequestError(RuntimeError):
    """A safe, user-facing category for a failed local Ollama request."""

    error_code = "ollama_request_error"

    def __init__(self, message: str, *, log_detail: str | None = None) -> None:
        super().__init__(message)
        self.log_detail = log_detail or message


class OllamaUnavailableError(OllamaRequestError):
    error_code = "ollama_unavailable"


class OllamaTimeoutError(OllamaRequestError):
    error_code = "ollama_timeout"


class OllamaHTTPError(OllamaRequestError):
    error_code = "ollama_http_error"


class OllamaInvalidResponseError(OllamaRequestError):
    error_code = "ollama_invalid_response"


class StructuredOutputInvalidError(OllamaRequestError):
    error_code = "structured_output_invalid"


class OllamaOutputTruncatedError(OllamaRequestError):
    """Ollama stopped at its output limit before a response could be trusted."""

    error_code = "ollama_output_truncated"


def list_installed_models() -> list[str]:
    """Return a bounded, de-duplicated list from Ollama's local tags API only."""
    try:
        response = httpx.get(OLLAMA_TAGS_URL, timeout=OLLAMA_TIMEOUT_SECONDS)
        response.raise_for_status()
    except httpx.TimeoutException as error:
        raise OllamaTimeoutError(
            "Ollama model discovery did not respond within %d seconds."
            % OLLAMA_TIMEOUT_SECONDS,
            log_detail="%s: %s" % (type(error).__name__, error),
        ) from error
    except httpx.ConnectError as error:
        raise OllamaUnavailableError(
            "Ollama is not reachable at 127.0.0.1:11434.",
            log_detail="%s: %s" % (type(error).__name__, error),
        ) from error
    except httpx.HTTPStatusError as error:
        status = error.response.status_code
        raise OllamaHTTPError(
            "Ollama returned HTTP %d while listing local models." % status,
            log_detail="%s: HTTP %d" % (type(error).__name__, status),
        ) from error
    except httpx.RequestError as error:
        raise OllamaUnavailableError(
            "Ollama model discovery request to 127.0.0.1:11434 failed.",
            log_detail="%s: %s" % (type(error).__name__, error),
        ) from error

    try:
        payload = response.json()
    except (ValueError, json.JSONDecodeError) as error:
        raise OllamaInvalidResponseError(
            "Ollama returned an invalid local model list.",
            log_detail="%s: %s" % (type(error).__name__, error),
        ) from error
    return _installed_model_names(payload)


def _installed_model_names(payload: object) -> list[str]:
    """Extract only safe installed names from an Ollama ``/api/tags`` payload."""
    records = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(records, list):
        raise OllamaInvalidResponseError(
            "Ollama returned an invalid local model list.",
            log_detail="/api/tags response models was not a list",
        )
    names: list[str] = []
    seen: set[str] = set()
    for record in records:
        name = record.get("name") if isinstance(record, dict) else None
        if (
            not isinstance(name, str)
            or not name.strip()
            or len(name) > 256
            or name in seen
        ):
            continue
        seen.add(name)
        names.append(name)
        if len(names) == MAX_LOCAL_MODELS:
            break
    return names


def generate_structured_response(
    *,
    system_prompt: str,
    user_prompt: str,
    response_model: type[StructuredResponse],
    model: str = DEFAULT_MODEL,
    think: bool | None = None,
    output_token_limit: int | None = None,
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
        "keep_alive": OLLAMA_INFERENCE_KEEP_ALIVE,
        "options": {
            "temperature": 0,
        },
    }
    if output_token_limit is not None:
        payload["options"]["num_predict"] = output_token_limit
    if think is not None:
        payload["think"] = think

    try:
        response = httpx.post(
            OLLAMA_URL,
            json=payload,
            timeout=OLLAMA_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
    except httpx.TimeoutException as error:
        raise OllamaTimeoutError(
            "Ollama did not respond within %d seconds." % OLLAMA_TIMEOUT_SECONDS,
            log_detail="%s: %s" % (type(error).__name__, error),
        ) from error
    except httpx.ConnectError as error:
        raise OllamaUnavailableError(
            "Ollama is not reachable at 127.0.0.1:11434.",
            log_detail="%s: %s" % (type(error).__name__, error),
        ) from error
    except httpx.HTTPStatusError as error:
        status = error.response.status_code
        raise OllamaHTTPError(
            "Ollama returned HTTP %d." % status,
            log_detail="%s: HTTP %d" % (type(error).__name__, status),
        ) from error
    except httpx.RequestError as error:
        raise OllamaUnavailableError(
            "Ollama request to 127.0.0.1:11434 failed.",
            log_detail="%s: %s" % (type(error).__name__, error),
        ) from error

    try:
        raw = response.json()
        if isinstance(raw, dict) and raw.get("done_reason") == "length":
            raise OllamaOutputTruncatedError(
                "Ollama stopped at the configured output limit before completing structured output.",
                log_detail="done_reason=length",
            )
        message = raw.get("message") if isinstance(raw, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
    except (ValueError, json.JSONDecodeError) as error:
        raise OllamaInvalidResponseError(
            "Ollama returned an invalid response.",
            log_detail="%s: %s" % (type(error).__name__, error),
        ) from error
    if not isinstance(content, str) or not content.strip():
        raise OllamaInvalidResponseError(
            "Ollama returned an empty structured response.",
            log_detail="response message.content was missing or empty",
        )

    try:
        return response_model.model_validate_json(content)
    except ValueError as error:
        details = _validation_detail(error)
        raise StructuredOutputInvalidError(
            "Ollama returned structured output that did not match the required schema: %s"
            % details,
            log_detail="%s: %s" % (type(error).__name__, details),
        ) from error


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
        think=False,
        output_token_limit=SIMPLE_PATCH_OUTPUT_TOKEN_LIMIT,
    )


def _validation_detail(error: ValueError) -> str:
    """Return a concise schema diagnosis without logging model output text."""
    errors = getattr(error, "errors", None)
    if callable(errors):
        records = errors()
        if isinstance(records, list) and records:
            first = records[0]
            if isinstance(first, dict):
                message = first.get("msg")
                if isinstance(message, str) and message:
                    return message
    return "validation failed"
