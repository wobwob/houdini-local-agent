from typing import Annotated, Any, Literal, Union

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, model_validator

from .models import AgentResponse, IntentReviewResponse, validate_local_semantics
from .ollama import DEFAULT_MODEL, generate_patch, generate_structured_response
from .prompts import (
    REPAIR_SYSTEM_PROMPT,
    INTENT_REPAIR_SYSTEM_PROMPT,
    REVIEW_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
    build_repair_user_prompt,
    build_intent_repair_user_prompt,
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


class BridgeCheckRepairFeedback(BaseModel):
    """A real Classic Bridge dry-run diagnosis."""

    source: Literal["bridge_check"]
    check_error: str


class IntentReviewRepairFeedback(BaseModel):
    """A failed intent/completeness diagnosis for a preflighted PATCH."""

    source: Literal["intent_review"]
    houdini_check_passed: Literal[True]
    intent_review: IntentReviewResponse

    @model_validator(mode="after")
    def require_failed_review(self) -> "IntentReviewRepairFeedback":
        if self.intent_review.passed:
            raise ValueError("Intent Review Repair requires a failed Intent Review.")
        return self


RepairFeedback = Annotated[
    Union[BridgeCheckRepairFeedback, IntentReviewRepairFeedback],
    Field(discriminator="source"),
]


class RepairRequest(BaseModel):
    """One explicit diagnostic source and the exact proposal it must repair."""

    context: str
    request: str
    patch: list[dict[str, Any]]
    feedback: RepairFeedback
    model: str = DEFAULT_MODEL

    @model_validator(mode="before")
    @classmethod
    def accept_legacy_bridge_check_shape(cls, value: Any) -> Any:
        """Keep prior Bridge-error callers working while exposing one clean API."""
        if isinstance(value, dict) and "feedback" not in value and "check_error" in value:
            value = dict(value)
            value["feedback"] = {
                "source": "bridge_check",
                "check_error": value["check_error"],
            }
        return value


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
    """Ask the local model to correct a proposal from one explicit diagnosis."""
    if isinstance(body.feedback, BridgeCheckRepairFeedback):
        system_prompt = REPAIR_SYSTEM_PROMPT
        user_prompt = build_repair_user_prompt(
            context=body.context,
            request=body.request,
            patch=body.patch,
            check_error=body.feedback.check_error,
        )
    else:
        system_prompt = INTENT_REPAIR_SYSTEM_PROMPT
        user_prompt = build_intent_repair_user_prompt(
            context=body.context,
            request=body.request,
            patch=body.patch,
            intent_review=body.feedback.intent_review,
        )
    return _request_local_agent(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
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
