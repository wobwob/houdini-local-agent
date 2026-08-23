from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from .models import AgentResponse, validate_local_semantics
from .ollama import DEFAULT_MODEL, generate_patch
from .prompts import SYSTEM_PROMPT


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

    try:
        result = generate_patch(
            system_prompt=SYSTEM_PROMPT,
            user_prompt=user_prompt,
            model=body.model,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Local model request failed: {exc}",
        ) from exc

    semantic_errors = validate_local_semantics(result)

    return GenerateResponse(
        result=result,
        semantic_errors=semantic_errors,
    )