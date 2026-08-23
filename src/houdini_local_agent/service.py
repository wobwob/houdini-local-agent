from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from .models import AgentResponse, IntentReviewResponse, validate_local_semantics
from .ollama import DEFAULT_MODEL, generate_patch, generate_structured_response
from .prompts import (
    REPAIR_SYSTEM_PROMPT,
    REVIEW_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
    build_repair_user_prompt,
    build_review_user_prompt,
)


app = FastAPI(
    title="Houdini Local Agent",
    version="0.1.0",
)


class GenerateRequest(BaseModel):
    context: str
    request: str

    model: str = DEFAULT_MODEL


class GenerateResponse(BaseModel):
    result: AgentResponse
    semantic_errors: list[str] = Field(default_factory=list)


class RepairRequest(BaseModel):
    """The exact proposal and Bridge feedback needed for one manual repair."""

    context: str
    request: str
    patch: list[dict[str, Any]]
    check_error: str
    model: str = DEFAULT_MODEL


class ReviewRequest(BaseModel):
    """The exact Houdini-preflighted proposal to diagnose for user intent."""

    context: str
    request: str
    patch: list[dict[str, Any]]
    houdini_check_passed: Literal[True]
    model: str = DEFAULT_MODEL


class ReviewResponse(BaseModel):
    result: IntentReviewResponse


@app.get("/health")
def health():
    return {
        "status": "ok",
        "model": DEFAULT_MODEL,
    }


@app.post("/generate", response_model=GenerateResponse)
def generate(body: GenerateRequest):
    user_prompt = f"""
CURRENT HOUDINI SOP NETWORK

{body.context}


USER REQUEST

{body.request}
"""

    return _request_local_agent(
        system_prompt=SYSTEM_PROMPT,
        user_prompt=user_prompt,
        model=body.model,
    )


@app.post("/repair", response_model=GenerateResponse)
def repair(body: RepairRequest):
    """Ask the local model to correct a proposal from exact Bridge feedback."""
    return _request_local_agent(
        system_prompt=REPAIR_SYSTEM_PROMPT,
        user_prompt=build_repair_user_prompt(
            context=body.context,
            request=body.request,
            patch=body.patch,
            check_error=body.check_error,
        ),
        model=body.model,
    )


@app.post("/review", response_model=ReviewResponse)
def review(body: ReviewRequest):
    """Diagnose an already checked proposal without changing it."""
    try:
        result = generate_structured_response(
            system_prompt=REVIEW_SYSTEM_PROMPT,
            user_prompt=build_review_user_prompt(
                context=body.context,
                request=body.request,
                patch=body.patch,
            ),
            response_model=IntentReviewResponse,
            model=body.model,
            think=False,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Local model request failed: {exc}",
        ) from exc
    return ReviewResponse(result=result)


def _request_local_agent(*, system_prompt: str, user_prompt: str, model: str) -> GenerateResponse:
    try:
        result = generate_patch(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            model=model,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Local model request failed: {exc}",
        ) from exc
    return GenerateResponse(
        result=result,
        semantic_errors=validate_local_semantics(result),
    )
