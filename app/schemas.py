"""Pydantic request and response contracts for the HTTP API."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class AskRequest(BaseModel):
    student_token: str = Field(..., min_length=1, description="Authenticated student token")
    conversation_id: str = Field(..., min_length=1, description="Client conversation identifier")
    message: str = Field(..., min_length=1, description="Student message")


class AskResponse(BaseModel):
    reply: str
    action: Literal["answered", "clarify", "handoff"]
    handoff_summary: str = ""


class HealthResponse(BaseModel):
    status: str
    agent_configured: bool
    model: Optional[str] = None
