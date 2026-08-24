import logging
from typing import Annotated, Any, Callable, Literal, TypeVar, Union

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, model_validator

from .models import (
    AgentResponse,
    BridgeCheckDiagnostic,
    FollowupResponse,
    GenerationPlan,
    GenerationStage,
    HdaEnvironment,
    HoudiniCapabilities,
    IntentReviewResponse,
    ModelingRequirements,
    Operation,
    ProposalScope,
    StageSplitResponse,
    StagePatchResponse,
    validate_local_semantics,
)
from .ollama import (
    DEFAULT_MODEL,
    DIRECT_BRIDGE_REPAIR_OUTPUT_TOKEN_LIMIT,
    DIRECT_BRIDGE_REPAIR_RETRY_OUTPUT_TOKEN_LIMIT,
    FOLLOWUP_OUTPUT_TOKEN_LIMIT,
    OllamaRequestError,
    OllamaOutputTruncatedError,
    PLAN_OUTPUT_TOKEN_LIMIT,
    REVIEW_OUTPUT_TOKEN_LIMIT,
    STAGE_PATCH_OUTPUT_TOKEN_LIMIT,
    STAGE_PATCH_RETRY_OUTPUT_TOKEN_LIMIT,
    STAGE_SPLIT_OUTPUT_TOKEN_LIMIT,
    generate_patch,
    generate_structured_response,
    list_installed_models,
)
from .prompts import (
    FOLLOWUP_SYSTEM_PROMPT,
    PLAN_SYSTEM_PROMPT,
    REPAIR_SYSTEM_PROMPT,
    STAGE_BRIDGE_REPAIR_SYSTEM_PROMPT,
    STAGE_PATCH_SYSTEM_PROMPT,
    STAGE_SPLIT_SYSTEM_PROMPT,
    STAGE_SEMANTIC_REPAIR_SYSTEM_PROMPT,
    INTENT_REPAIR_SYSTEM_PROMPT,
    SEMANTIC_REPAIR_SYSTEM_PROMPT,
    REVIEW_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
    build_generate_user_prompt,
    build_followup_user_prompt,
    build_plan_user_prompt,
    build_repair_user_prompt,
    build_intent_repair_user_prompt,
    build_semantic_repair_user_prompt,
    build_stage_patch_user_prompt,
    build_stage_bridge_repair_user_prompt,
    build_stage_split_user_prompt,
    build_stage_semantic_repair_user_prompt,
    build_review_user_prompt,
)
from .staged_generation import (
    MAX_PLAN_REPAIR_ATTEMPTS,
    validate_hda_plan_stages,
    validate_hda_stage_operations,
)


app = FastAPI(
    title="Houdini Local Agent",
    version="0.1.0",
)
logger = logging.getLogger(__name__)


EndpointResponse = TypeVar("EndpointResponse")


class HdaPlanLifecycleError(ValueError):
    """A safe, user-actionable failure after the bounded HDA plan retry."""


class GenerateRequest(BaseModel):
    context: str
    request: str
    requirements: ModelingRequirements = Field(default_factory=ModelingRequirements)
    hda_environment: HdaEnvironment | None = None
    proposal_scope: ProposalScope | None = None

    model: str = DEFAULT_MODEL

    @model_validator(mode="after")
    def require_hda_environment(self) -> "GenerateRequest":
        _require_hda_environment(self.requirements, self.hda_environment)
        return self


class BridgeRepairOutputRetry(BaseModel):
    """One service-owned transport retry reported without model text."""

    normal_output_token_limit: int = Field(gt=0)
    expanded_output_token_limit: int = Field(gt=0)


class GenerateResponse(BaseModel):
    result: AgentResponse
    semantic_errors: list[str] = Field(default_factory=list)
    bridge_repair_output_retry: BridgeRepairOutputRetry | None = None


class LocalModelsResponse(BaseModel):
    """Only locally installed Ollama names, for the panel's non-editable selector."""

    models: list[str] = Field(default_factory=list, max_length=64)
    default_model: str


class PlanRequest(BaseModel):
    context: str
    request: str
    requirements: ModelingRequirements = Field(default_factory=ModelingRequirements)
    hda_environment: HdaEnvironment | None = None
    model: str = DEFAULT_MODEL

    @model_validator(mode="after")
    def require_hda_environment(self) -> "PlanRequest":
        _require_hda_environment(self.requirements, self.hda_environment)
        return self


class PlanResponse(BaseModel):
    plan: GenerationPlan


class StageGenerateRequest(BaseModel):
    context: str
    request: str
    requirements: ModelingRequirements = Field(default_factory=ModelingRequirements)
    hda_environment: HdaEnvironment | None = None
    plan: GenerationPlan
    stage: GenerationStage
    previous_operations: list[Operation] = Field(default_factory=list)
    hda_asset_ref: str | None = None
    model: str = DEFAULT_MODEL

    @model_validator(mode="after")
    def validate_hda_environment(self) -> "StageGenerateRequest":
        _require_hda_environment(self.requirements, self.hda_environment)
        if self.requirements.create_hda:
            errors = validate_hda_plan_stages(self.plan.stages)
            if errors:
                raise ValueError(" ".join(errors))
        return self


class StageRepairRequest(StageGenerateRequest):
    stage_operations: list[Operation]
    errors: list[str] = Field(min_length=1)


class StageBridgeRepairRequest(StageGenerateRequest):
    """One completed fragment plus exact mapped Classic Bridge diagnostics."""

    stage_operations: list[Operation]
    later_operations: list[Operation] = Field(default_factory=list)
    later_stages: list[GenerationStage] = Field(default_factory=list)
    exported_ids: list[str] = Field(default_factory=list)
    later_consumed_refs: list[str] = Field(default_factory=list)
    errors: list[BridgeCheckDiagnostic] = Field(min_length=1)
    houdini_capabilities: HoudiniCapabilities | None = None


class StageGenerateResponse(BaseModel):
    result: StagePatchResponse
    semantic_errors: list[str] = Field(default_factory=list)
    length_retry_used: bool = False


class StageSplitRequest(BaseModel):
    """Frozen proposal inputs used to re-plan one output-truncated stage only."""

    context: str
    request: str
    requirements: ModelingRequirements = Field(default_factory=ModelingRequirements)
    hda_environment: HdaEnvironment | None = None
    plan: GenerationPlan
    stage: GenerationStage
    previous_operations: list[Operation] = Field(default_factory=list)
    hda_asset_ref: str | None = None
    model: str = DEFAULT_MODEL

    @model_validator(mode="after")
    def validate_hda_environment(self) -> "StageSplitRequest":
        _require_hda_environment(self.requirements, self.hda_environment)
        if self.requirements.create_hda:
            errors = validate_hda_plan_stages(self.plan.stages)
            if errors:
                raise ValueError(" ".join(errors))
        return self


class FollowupRequest(BaseModel):
    context: str
    request: str
    requirements: ModelingRequirements = Field(default_factory=ModelingRequirements)
    patch: list[Operation]
    model: str = DEFAULT_MODEL


class BridgeCheckRepairFeedback(BaseModel):
    """A real Classic Bridge dry-run diagnosis."""

    source: Literal["bridge_check"]
    check_error: str


class LocalSemanticRepairFeedback(BaseModel):
    """Static PATCH semantic diagnostics produced before Classic Bridge runs."""

    source: Literal["local_semantic_validation"]
    errors: list[str] = Field(min_length=1)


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
    Union[
        LocalSemanticRepairFeedback,
        BridgeCheckRepairFeedback,
        IntentReviewRepairFeedback,
    ],
    Field(discriminator="source"),
]


class RepairRequest(BaseModel):
    """One explicit diagnostic source and the exact proposal it must repair."""

    context: str
    request: str
    requirements: ModelingRequirements = Field(default_factory=ModelingRequirements)
    hda_environment: HdaEnvironment | None = None
    proposal_scope: ProposalScope | None = None
    houdini_capabilities: HoudiniCapabilities | None = None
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

    @model_validator(mode="after")
    def require_hda_environment(self) -> "RepairRequest":
        _require_hda_environment(self.requirements, self.hda_environment)
        return self


class ReviewRequest(BaseModel):
    """The exact Houdini-preflighted proposal to diagnose for user intent."""

    context: str
    request: str
    requirements: ModelingRequirements = Field(default_factory=ModelingRequirements)
    hda_environment: HdaEnvironment | None = None
    proposal_scope: ProposalScope | None = None
    patch: list[dict[str, Any]]
    houdini_check_passed: Literal[True]
    model: str = DEFAULT_MODEL

    @model_validator(mode="after")
    def require_hda_environment(self) -> "ReviewRequest":
        _require_hda_environment(self.requirements, self.hda_environment)
        return self


class ReviewResponse(BaseModel):
    result: IntentReviewResponse


@app.get("/health")
def health():
    return {
        "status": "ok",
        "model": DEFAULT_MODEL,
    }


@app.get("/models", response_model=LocalModelsResponse)
def local_models():
    """Expose the bounded local Ollama inventory; never pull or browse models."""
    return _run_endpoint(
        "models",
        lambda: LocalModelsResponse(
            models=list_installed_models(),
            default_model=DEFAULT_MODEL,
        ),
    )


@app.post("/generate", response_model=GenerateResponse, response_model_exclude_none=True)
def generate(body: GenerateRequest):
    return _run_endpoint(
        "generate",
        lambda: _request_local_agent(
            system_prompt=SYSTEM_PROMPT,
            user_prompt=build_generate_user_prompt(
                context=body.context,
                request=body.request,
                requirements=body.requirements,
                hda_environment=body.hda_environment,
                proposal_scope=body.proposal_scope,
            ),
            model=body.model,
            proposal_scope=body.proposal_scope,
        ),
    )


@app.post("/plan", response_model=PlanResponse)
def plan(body: PlanRequest):
    """Return a bounded non-reasoning outline before stage PATCH generation."""
    return _run_endpoint(
        "plan",
        lambda: PlanResponse(plan=_request_generation_plan(body)),
    )


@app.post(
    "/generate-stage",
    response_model=StageGenerateResponse,
    response_model_exclude_none=True,
)
def generate_stage(body: StageGenerateRequest):
    """Generate only one new stage fragment and validate it cumulatively."""
    return _run_endpoint(
        "generate-stage",
        lambda: _generate_stage_response(
            context=body.context,
            request=body.request,
            requirements=body.requirements,
            hda_environment=body.hda_environment,
            plan=body.plan,
            stage=body.stage,
            previous_operations=body.previous_operations,
            hda_asset_ref=body.hda_asset_ref,
            model=body.model,
        ),
    )


@app.post(
    "/repair-stage",
    response_model=StageGenerateResponse,
    response_model_exclude_none=True,
)
def repair_stage(body: StageRepairRequest):
    """Replace only the failing stage fragment; accepted earlier stages stay frozen."""
    return _run_endpoint(
        "repair-stage",
        lambda: _generate_stage_response(
            context=body.context,
            request=body.request,
            requirements=body.requirements,
            hda_environment=body.hda_environment,
            plan=body.plan,
            stage=body.stage,
            previous_operations=body.previous_operations,
            hda_asset_ref=body.hda_asset_ref,
            model=body.model,
            system_prompt=STAGE_SEMANTIC_REPAIR_SYSTEM_PROMPT,
            user_prompt=build_stage_semantic_repair_user_prompt(
                context=body.context,
                request=body.request,
                requirements=body.requirements,
                hda_environment=body.hda_environment,
                plan=body.plan,
                stage=body.stage,
                previous_operations=_operations_to_json(body.previous_operations),
                stage_operations=_operations_to_json(body.stage_operations),
                errors=body.errors,
                hda_asset_ref=body.hda_asset_ref,
            ),
        ),
    )


@app.post(
    "/repair-stage-bridge",
    response_model=StageGenerateResponse,
    response_model_exclude_none=True,
)
def repair_stage_bridge(body: StageBridgeRepairRequest):
    """Replace one accepted stage fragment after a mapped Bridge Check failure."""
    return _run_endpoint(
        "repair-stage-bridge",
        lambda: _generate_stage_response(
            context=body.context,
            request=body.request,
            requirements=body.requirements,
            hda_environment=body.hda_environment,
            plan=body.plan,
            stage=body.stage,
            previous_operations=body.previous_operations,
            later_operations=body.later_operations,
            hda_asset_ref=body.hda_asset_ref,
            model=body.model,
            system_prompt=STAGE_BRIDGE_REPAIR_SYSTEM_PROMPT,
            user_prompt=build_stage_bridge_repair_user_prompt(
                context=body.context,
                request=body.request,
                requirements=body.requirements,
                hda_environment=body.hda_environment,
                plan=body.plan,
                stage=body.stage,
                previous_operations=_operations_to_json(body.previous_operations),
                stage_operations=_operations_to_json(body.stage_operations),
                later_stages=body.later_stages,
                exported_ids=body.exported_ids,
                later_consumed_refs=body.later_consumed_refs,
                errors=body.errors,
                hda_asset_ref=body.hda_asset_ref,
                houdini_capabilities=body.houdini_capabilities,
            ),
        ),
    )


@app.post("/split-stage", response_model=StageSplitResponse)
def split_stage(body: StageSplitRequest):
    """Return a small child-stage outline after both PATCH budgets truncated."""
    return _run_endpoint(
        "split-stage",
        lambda: _request_stage_split(
            context=body.context,
            request=body.request,
            requirements=body.requirements,
            hda_environment=body.hda_environment,
            plan=body.plan,
            stage=body.stage,
            previous_operations=body.previous_operations,
            hda_asset_ref=body.hda_asset_ref,
            model=body.model,
        ),
    )


@app.post("/followups", response_model=FollowupResponse)
def followups(body: FollowupRequest):
    """Return optional user-controlled ideas from refreshed post-execution context."""
    return _run_endpoint(
        "followups",
        lambda: generate_structured_response(
            system_prompt=FOLLOWUP_SYSTEM_PROMPT,
            user_prompt=build_followup_user_prompt(
                context=body.context,
                request=body.request,
                requirements=body.requirements,
                patch=_operations_to_json(body.patch),
            ),
            response_model=FollowupResponse,
            model=body.model,
            think=False,
            output_token_limit=FOLLOWUP_OUTPUT_TOKEN_LIMIT,
        ),
    )


@app.post("/repair", response_model=GenerateResponse, response_model_exclude_none=True)
def repair(body: RepairRequest):
    """Ask the local model to correct a proposal from one explicit diagnosis."""
    if isinstance(body.feedback, LocalSemanticRepairFeedback):
        system_prompt = SEMANTIC_REPAIR_SYSTEM_PROMPT
        user_prompt = build_semantic_repair_user_prompt(
            context=body.context,
            request=body.request,
            requirements=body.requirements,
            hda_environment=body.hda_environment,
            patch=body.patch,
            errors=body.feedback.errors,
            proposal_scope=body.proposal_scope,
        )
        request_response = lambda: _request_local_agent(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            model=body.model,
            proposal_scope=body.proposal_scope,
        )
    elif isinstance(body.feedback, BridgeCheckRepairFeedback):
        system_prompt = REPAIR_SYSTEM_PROMPT
        user_prompt = build_repair_user_prompt(
            context=body.context,
            request=body.request,
            requirements=body.requirements,
            hda_environment=body.hda_environment,
            patch=body.patch,
            check_error=body.feedback.check_error,
            houdini_capabilities=body.houdini_capabilities,
            proposal_scope=body.proposal_scope,
        )
        request_response = lambda: _request_direct_bridge_repair(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            model=body.model,
            proposal_scope=body.proposal_scope,
        )
    else:
        system_prompt = INTENT_REPAIR_SYSTEM_PROMPT
        user_prompt = build_intent_repair_user_prompt(
            context=body.context,
            request=body.request,
            requirements=body.requirements,
            hda_environment=body.hda_environment,
            patch=body.patch,
            intent_review=body.feedback.intent_review,
            proposal_scope=body.proposal_scope,
        )
        request_response = lambda: _request_local_agent(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            model=body.model,
            proposal_scope=body.proposal_scope,
        )
    return _run_endpoint(
        "repair",
        request_response,
    )


@app.post("/review", response_model=ReviewResponse)
def review(body: ReviewRequest):
    """Diagnose an already checked proposal without changing it."""
    return _run_endpoint(
        "review",
        lambda: ReviewResponse(
            result=generate_structured_response(
                system_prompt=REVIEW_SYSTEM_PROMPT,
                user_prompt=build_review_user_prompt(
                    context=body.context,
                    request=body.request,
                    requirements=body.requirements,
                    hda_environment=body.hda_environment,
                    patch=body.patch,
                    proposal_scope=body.proposal_scope,
                ),
                response_model=IntentReviewResponse,
                model=body.model,
                think=False,
                output_token_limit=REVIEW_OUTPUT_TOKEN_LIMIT,
            )
        ),
    )


def _request_local_agent(
    *,
    system_prompt: str,
    user_prompt: str,
    model: str,
    proposal_scope: ProposalScope | None = None,
) -> GenerateResponse:
    result = generate_patch(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        model=model,
    )
    return GenerateResponse(
        result=result,
        semantic_errors=validate_local_semantics(result, proposal_scope=proposal_scope),
    )


def _request_direct_bridge_repair(
    *,
    system_prompt: str,
    user_prompt: str,
    model: str,
    proposal_scope: ProposalScope | None = None,
) -> GenerateResponse:
    """Return one full direct Bridge Repair, retrying only a confirmed length stop."""
    retry_used = False
    try:
        result = generate_structured_response(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_model=AgentResponse,
            model=model,
            think=False,
            output_token_limit=DIRECT_BRIDGE_REPAIR_OUTPUT_TOKEN_LIMIT,
        )
    except OllamaOutputTruncatedError as first_error:
        retry_used = True
        try:
            result = generate_structured_response(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                response_model=AgentResponse,
                model=model,
                think=False,
                output_token_limit=DIRECT_BRIDGE_REPAIR_RETRY_OUTPUT_TOKEN_LIMIT,
            )
        except OllamaOutputTruncatedError as second_error:
            raise OllamaOutputTruncatedError(
                "Bridge Repair output truncated at %d. Retrying once with %d. "
                "Bridge Repair output truncated again at %d; proposal needs attention."
                % (
                    DIRECT_BRIDGE_REPAIR_OUTPUT_TOKEN_LIMIT,
                    DIRECT_BRIDGE_REPAIR_RETRY_OUTPUT_TOKEN_LIMIT,
                    DIRECT_BRIDGE_REPAIR_RETRY_OUTPUT_TOKEN_LIMIT,
                ),
                log_detail="first=%s; second=%s"
                % (first_error.log_detail, second_error.log_detail),
            ) from second_error
    return GenerateResponse(
        result=result,
        semantic_errors=validate_local_semantics(result, proposal_scope=proposal_scope),
        bridge_repair_output_retry=(
            BridgeRepairOutputRetry(
                normal_output_token_limit=DIRECT_BRIDGE_REPAIR_OUTPUT_TOKEN_LIMIT,
                expanded_output_token_limit=DIRECT_BRIDGE_REPAIR_RETRY_OUTPUT_TOKEN_LIMIT,
            )
            if retry_used
            else None
        ),
    )


def _request_generation_plan(body: PlanRequest) -> GenerationPlan:
    """Generate one plan, with one fresh lifecycle-correction retry for HDA work."""
    validation_error: str | None = None
    for attempt in range(MAX_PLAN_REPAIR_ATTEMPTS + 1):
        result = generate_structured_response(
            system_prompt=PLAN_SYSTEM_PROMPT,
            user_prompt=build_plan_user_prompt(
                context=body.context,
                request=body.request,
                requirements=body.requirements,
                hda_environment=body.hda_environment,
                plan_validation_error=validation_error,
            ),
            response_model=GenerationPlan,
            model=body.model,
            think=False,
            output_token_limit=PLAN_OUTPUT_TOKEN_LIMIT,
        )
        errors = validate_hda_plan_stages(result.stages) if body.requirements.create_hda else []
        if not errors:
            return result
        validation_error = "\n".join(errors)
        if attempt == MAX_PLAN_REPAIR_ATTEMPTS:
            raise HdaPlanLifecycleError(
                "Create-HDA planning failed after %d lifecycle correction retry: %s"
                % (MAX_PLAN_REPAIR_ATTEMPTS, validation_error)
            )
    raise AssertionError("unreachable")


def _generate_stage_response(
    *,
    context: str,
    request: str,
    requirements: ModelingRequirements,
    hda_environment: HdaEnvironment | None,
    plan: GenerationPlan,
    stage: GenerationStage,
    previous_operations: list[Operation],
    later_operations: list[Operation] | None = None,
    hda_asset_ref: str | None = None,
    model: str,
    system_prompt: str = STAGE_PATCH_SYSTEM_PROMPT,
    user_prompt: str | None = None,
) -> StageGenerateResponse:
    """Call a stage model with one bounded fresh retry for a length stop."""
    if user_prompt is None:
        user_prompt = build_stage_patch_user_prompt(
            context=context,
            request=request,
            requirements=requirements,
            hda_environment=hda_environment,
            plan=plan,
            stage=stage,
            previous_operations=_operations_to_json(previous_operations),
            hda_asset_ref=hda_asset_ref,
        )
    length_retry_used = False
    try:
        result = generate_structured_response(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_model=StagePatchResponse,
            model=model,
            think=False,
            output_token_limit=STAGE_PATCH_OUTPUT_TOKEN_LIMIT,
        )
    except OllamaOutputTruncatedError:
        length_retry_used = True
        result = generate_structured_response(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_model=StagePatchResponse,
            model=model,
            think=False,
            output_token_limit=STAGE_PATCH_RETRY_OUTPUT_TOKEN_LIMIT,
        )
    if result.stage_id != stage.id:
        raise ValueError("Stage response id does not match the requested stage.")
    cumulative = AgentResponse(
        message=result.message,
        patch=[*previous_operations, *result.operations, *(later_operations or [])],
    )
    return StageGenerateResponse(
        result=result,
        semantic_errors=[
            *validate_local_semantics(cumulative),
            *(
                validate_hda_stage_operations(
                    stage=stage,
                    operations=result.operations,
                    previous_operations=previous_operations,
                    hda_asset_ref=hda_asset_ref,
                    is_split_stage=not any(item.id == stage.id for item in plan.stages),
                )
                if requirements.create_hda
                else []
            ),
        ],
        length_retry_used=length_retry_used,
    )


def _request_stage_split(
    *,
    context: str,
    request: str,
    requirements: ModelingRequirements,
    hda_environment: HdaEnvironment | None,
    plan: GenerationPlan,
    stage: GenerationStage,
    previous_operations: list[Operation],
    hda_asset_ref: str | None,
    model: str,
) -> StageSplitResponse:
    """Ask only for fresh child stage metadata; no partial PATCH is retained."""
    result = generate_structured_response(
        system_prompt=STAGE_SPLIT_SYSTEM_PROMPT,
        user_prompt=build_stage_split_user_prompt(
            context=context,
            request=request,
            requirements=requirements,
            hda_environment=hda_environment,
            plan=plan,
            stage=stage,
            previous_operations=_operations_to_json(previous_operations),
            hda_asset_ref=hda_asset_ref,
        ),
        response_model=StageSplitResponse,
        model=model,
        think=False,
        output_token_limit=STAGE_SPLIT_OUTPUT_TOKEN_LIMIT,
    )
    if result.parent_stage_id != stage.id:
        raise ValueError("Stage split parent id does not match the failed stage.")
    # The parent role is frozen lifecycle metadata.  The model may make child
    # titles/goals narrower, but it never gets to move work across a lifecycle
    # boundary by changing a child role.
    return StageSplitResponse(
        parent_stage_id=result.parent_stage_id,
        stages=[child.model_copy(update={"role": stage.role}) for child in result.stages],
    )


def _operations_to_json(operations: list[Operation]) -> list[dict[str, Any]]:
    """Serialize only the ordinary Bridge contract, omitting optional defaults.

    Classic Bridge distinguishes an absent optional key (apply its default)
    from an explicit JSON null (invalid for several fields).  This is a narrow
    schema-boundary conversion, not a semantic PATCH cleanup pass.
    """
    return [operation.model_dump(mode="json", exclude_none=True) for operation in operations]


def _run_endpoint(endpoint: str, operation: Callable[[], EndpointResponse]) -> EndpointResponse:
    """Map local-model failures to safe JSON while retaining diagnostic logs."""
    try:
        return operation()
    except OllamaRequestError as error:
        logger.warning(
            "Local Agent endpoint=%s failure_category=%s exception=%s details=%s",
            endpoint,
            error.error_code,
            type(error.__cause__).__name__ if error.__cause__ is not None else type(error).__name__,
            error.log_detail,
        )
        raise HTTPException(
            status_code=502,
            detail={"error": error.error_code, "message": str(error)},
        ) from error
    except HdaPlanLifecycleError as error:
        logger.info("Local Agent endpoint=%s invalid_hda_stage_plan=%s", endpoint, error)
        raise HTTPException(
            status_code=422,
            detail={"error": "invalid_hda_stage_plan", "message": str(error)},
        ) from error
    except Exception as error:
        logger.exception(
            "Local Agent endpoint=%s failure_category=internal_service_error exception=%s",
            endpoint,
            type(error).__name__,
        )
        raise HTTPException(
            status_code=500,
            detail={
                "error": "internal_service_error",
                "message": "Local Agent encountered an internal service error. See server logs for details.",
            },
        ) from error


def _require_hda_environment(
    requirements: ModelingRequirements, hda_environment: HdaEnvironment | None
) -> None:
    """Reject untrusted extension guessing when HDA authoring is selected."""
    if requirements.create_hda and hda_environment is None:
        raise ValueError(
            "Create HDA requires trusted hda_environment.default_file_extension metadata."
        )
