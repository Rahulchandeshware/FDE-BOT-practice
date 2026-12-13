"""FastAPI server exposing POST /ask for the Masai Student Support assistant."""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from agent import SupportAgent
from masai_client import MasaiClient, StudentAuthError

load_dotenv()


class AskRequest(BaseModel):
    student_token: str = Field(..., min_length=1)
    conversation_id: str = Field(..., min_length=1)
    message: str = Field(..., min_length=1)


class AskResponse(BaseModel):
    reply: str
    action: Literal["answered", "clarify", "handoff"]
    handoff_summary: str = ""


masai_client: MasaiClient | None = None
support_agent: SupportAgent | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global masai_client, support_agent
    masai_api_key = os.getenv("MASAI_API_KEY", "").strip()
    masai_base_url = os.getenv("MASAI_BASE_URL", "https://fde.iasam.dev/v1").strip()
    openrouter_api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    openrouter_model = os.getenv("OPENROUTER_MODEL", "").strip()
    openrouter_base_url = os.getenv(
        "OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"
    ).strip()

    if not masai_api_key:
        raise RuntimeError("MASAI_API_KEY is not set.")

    masai_client = MasaiClient(api_key=masai_api_key, base_url=masai_base_url)

    if openrouter_api_key and openrouter_model:
        support_agent = SupportAgent(
            masai_client=masai_client,
            openrouter_api_key=openrouter_api_key,
            model=openrouter_model,
            openrouter_base_url=openrouter_base_url,
        )
    else:
        support_agent = None

    try:
        yield
    finally:
        if masai_client is not None:
            await masai_client.close()


app = FastAPI(title="Samadhan Student Support Bot", lifespan=lifespan)
INDEX_HTML = Path(__file__).parent / "static" / "index.html"


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(INDEX_HTML)


@app.get("/health")
async def health() -> dict[str, object]:
    return {
        "status": "ok",
        "agent_configured": support_agent is not None,
    }


@app.post("/ask", response_model=AskResponse)
async def ask(req: AskRequest) -> AskResponse:
    if support_agent is None:
        raise HTTPException(
            status_code=503,
            detail="OPENROUTER_API_KEY and OPENROUTER_MODEL must be configured.",
        )
    if not req.message.strip():
        raise HTTPException(status_code=400, detail="Message must not be empty.")
    try:
        result = await asyncio.wait_for(
            support_agent.ask(
                student_token=req.student_token,
                conversation_id=req.conversation_id,
                message=req.message,
            ),
            timeout=26.0,
        )
        return AskResponse(**result)
    except asyncio.TimeoutError:
        return AskResponse(
            reply="I'm sorry, this request is taking longer than expected. I've passed your question to our support team so they can assist you.",
            action="handoff",
            handoff_summary="Assistant timed out before completing the response; staff follow-up needed.",
        )
    except StudentAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except Exception as exc:
        return AskResponse(
            reply="I'm sorry, I ran into a temporary issue while processing your request. I've passed it to our support team to assist you.",
            action="handoff",
            handoff_summary=f"Assistant encountered an upstream/runtime error ({type(exc).__name__}); staff follow-up needed.",
        )
