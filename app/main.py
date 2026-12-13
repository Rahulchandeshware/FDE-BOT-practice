"""FastAPI application factory, dependency injection, and HTTP routes."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse

from app.agent.support_agent import SupportAgent
from app.clients.masai_client import MasaiClient, StudentAuthError
from app.config import Settings
from app.memory.conversation_store import ConversationStore
from app.middleware import RequestLoggingMiddleware
from app.schemas import AskRequest, AskResponse, HealthResponse

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)

STATIC_INDEX = Path(__file__).resolve().parent.parent / "static" / "index.html"


def get_support_agent(request: Request) -> SupportAgent:
    """FastAPI dependency returning the initialized SupportAgent from app.state."""
    agent: SupportAgent | None = getattr(request.app.state, "support_agent", None)
    if agent is None:
        raise HTTPException(
            status_code=503,
            detail="OPENROUTER_API_KEY and OPENROUTER_MODEL must be configured.",
        )
    return agent


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    cfg = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if not cfg.masai_api_key:
            raise RuntimeError("MASAI_API_KEY is not set.")

        masai_client = MasaiClient(
            api_key=cfg.masai_api_key, base_url=cfg.masai_base_url
        )
        conversation_store = ConversationStore(
            max_turns=cfg.max_history_turns,
            ttl_seconds=cfg.conversation_ttl_seconds,
        )
        support_agent: SupportAgent | None = None
        if cfg.openrouter_api_key and cfg.openrouter_model:
            support_agent = SupportAgent(
                masai_client=masai_client,
                openrouter_api_key=cfg.openrouter_api_key,
                model=cfg.openrouter_model,
                openrouter_base_url=cfg.openrouter_base_url,
                conversation_store=conversation_store,
                max_tool_rounds=cfg.max_tool_rounds,
            )

        app.state.settings = cfg
        app.state.masai_client = masai_client
        app.state.support_agent = support_agent

        try:
            yield
        finally:
            await masai_client.close()

    application = FastAPI(title="Samadhan Student Support Bot", lifespan=lifespan)
    application.add_middleware(RequestLoggingMiddleware)

    @application.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(STATIC_INDEX)

    @application.get("/health", response_model=HealthResponse)
    async def health(request: Request) -> HealthResponse:
        agent = getattr(request.app.state, "support_agent", None)
        return HealthResponse(
            status="ok",
            agent_configured=agent is not None,
            model=cfg.openrouter_model or None,
        )

    @application.post("/ask", response_model=AskResponse)
    async def ask(
        req: AskRequest,
        agent: SupportAgent = Depends(get_support_agent),
    ) -> AskResponse:
        if not req.message.strip():
            raise HTTPException(status_code=400, detail="Message must not be empty.")
        try:
            result = await asyncio.wait_for(
                agent.ask(
                    student_token=req.student_token,
                    conversation_id=req.conversation_id,
                    message=req.message,
                ),
                timeout=cfg.request_timeout_seconds,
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

    return application


app = create_app()
