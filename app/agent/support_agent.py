"""OpenRouter-powered student support agent with tool calling and bounded memory."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from openai import AsyncOpenAI

from app.agent.prompts import SYSTEM_PROMPT, TOOLS
from app.clients.masai_client import MasaiClient
from app.domain.analytics import summarize_attendance, summarize_evaluations
from app.memory.conversation_store import ConversationStore


def parse_agent_json(raw: str) -> dict[str, str]:
    """Parse and normalize the LLM's structured JSON response."""
    text = raw.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence_match:
        text = fence_match.group(1).strip()
    else:
        brace_match = re.search(r"\{.*\}", text, re.DOTALL)
        if brace_match:
            text = brace_match.group(0).strip()

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return {
            "reply": raw.strip()
            or "I'm sorry, I couldn't process that request. Let me pass this to our team.",
            "action": "handoff",
            "handoff_summary": "Assistant failed to produce structured JSON response; staff review needed.",
        }

    action = parsed.get("action", "answered")
    if action not in ("answered", "clarify", "handoff"):
        action = "answered"

    reply = str(parsed.get("reply", "")).strip()
    handoff_summary = str(parsed.get("handoff_summary", "")).strip()
    if action != "handoff":
        handoff_summary = ""
    elif not handoff_summary:
        handoff_summary = "Staff intervention requested by student."

    return {
        "reply": reply,
        "action": action,
        "handoff_summary": handoff_summary,
    }


class SupportAgent:
    """Orchestrates multi-turn student support conversations via OpenRouter."""

    def __init__(
        self,
        masai_client: MasaiClient,
        openrouter_api_key: str,
        model: str,
        openrouter_base_url: str = "https://openrouter.ai/api/v1",
        conversation_store: ConversationStore | None = None,
        max_tool_rounds: int = 8,
    ) -> None:
        self.masai = masai_client
        self.model = model
        self.max_tool_rounds = max_tool_rounds
        self.store = conversation_store or ConversationStore()
        self.llm = AsyncOpenAI(
            api_key=openrouter_api_key,
            base_url=openrouter_base_url.rstrip("/"),
        )

    async def _execute_tool(
        self,
        name: str,
        args: dict[str, Any],
        student_id: int,
        batch_id: int,
        student_token: str,
    ) -> str:
        if name == "get_fees":
            res = await self.masai.get_fees(student_id, student_token)
        elif name == "get_attendance":
            res = await self.masai.get_attendance(student_id, student_token)
            if "data" in res and isinstance(res["data"], list):
                res = {
                    "summary": summarize_attendance(res["data"]),
                    "records": res["data"],
                }
        elif name == "get_submissions_and_assignments":
            subs, assigns, excs = await asyncio.gather(
                self.masai.get_submissions(student_id, student_token),
                self.masai.get_assignments(batch_id, student_token),
                self.masai.get_exceptions(student_id, student_token),
            )
            sub_list = subs.get("data", []) if isinstance(subs, dict) else []
            res = {
                "evaluation_summary": summarize_evaluations(sub_list),
                "submissions": sub_list,
                "batch_assignments": (
                    assigns.get("data", assigns) if isinstance(assigns, dict) else assigns
                ),
                "student_exceptions": (
                    excs.get("data", excs) if isinstance(excs, dict) else excs
                ),
            }
        elif name == "get_lectures":
            res = await self.masai.get_lectures(batch_id, student_token)
        elif name == "get_progress":
            res = await self.masai.get_progress(student_id, student_token)
        elif name == "get_tickets_and_exceptions":
            tix, excs = await asyncio.gather(
                self.masai.get_tickets(student_id, student_token),
                self.masai.get_exceptions(student_id, student_token),
            )
            res = {"tickets": tix, "exceptions": excs}
        elif name == "get_handbook_article":
            slug = str(args.get("slug", "")).strip()
            res = await self.masai.get_handbook_article(slug)
        else:
            res = {"error": f"Unknown tool: {name}"}

        return json.dumps(res, ensure_ascii=False)

    async def ask(
        self, student_token: str, conversation_id: str, message: str
    ) -> dict[str, str]:
        core_ctx = await self.masai.get_core_context(student_token)
        sid = core_ctx["session"]["student_id"]
        bid = core_ctx["session"]["batch_id"]

        turns = self.store.get_turns(student_token, conversation_id)
        safe_message = message[:4000]

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "system",
                "content": "AUTHENTICATED STUDENT CONTEXT:\n"
                + json.dumps(core_ctx, ensure_ascii=False),
            },
            *turns,
            {"role": "user", "content": safe_message},
        ]

        final_text = ""
        for _ in range(self.max_tool_rounds):
            completion = await self.llm.chat.completions.create(
                model=self.model,
                messages=messages,
                tools=TOOLS,
                tool_choice="auto",
                temperature=0.1,
                max_tokens=1500,
            )
            choice = completion.choices[0].message

            if choice.tool_calls:
                assistant_msg: dict[str, Any] = {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.function.name,
                                "arguments": tc.function.arguments or "{}",
                            },
                        }
                        for tc in choice.tool_calls
                    ],
                }
                if choice.content:
                    assistant_msg["content"] = choice.content
                messages.append(assistant_msg)

                tool_tasks = []
                for tc in choice.tool_calls:
                    try:
                        parsed_args = json.loads(tc.function.arguments or "{}")
                    except json.JSONDecodeError:
                        parsed_args = {}
                    tool_tasks.append(
                        self._execute_tool(
                            tc.function.name, parsed_args, sid, bid, student_token
                        )
                    )
                tool_results = await asyncio.gather(*tool_tasks)
                for tc, result_str in zip(choice.tool_calls, tool_results):
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "content": result_str,
                        }
                    )
            else:
                final_text = choice.content or ""
                break

        if not final_text.strip():
            completion = await self.llm.chat.completions.create(
                model=self.model,
                messages=messages
                + [
                    {
                        "role": "user",
                        "content": "Provide the final JSON response now using the information gathered.",
                    }
                ],
                temperature=0.1,
                max_tokens=1500,
                response_format={"type": "json_object"},
            )
            final_text = completion.choices[0].message.content or ""

        result = parse_agent_json(final_text)
        if (
            result["action"] == "handoff"
            and result["handoff_summary"]
            == "Assistant failed to produce structured JSON response; staff review needed."
        ):
            repair = await self.llm.chat.completions.create(
                model=self.model,
                messages=[
                    {
                        "role": "system",
                        "content": "Convert the assistant's response into a valid JSON object with keys: reply (string), action ('answered'|'clarify'|'handoff'), handoff_summary (string).",
                    },
                    {"role": "user", "content": final_text},
                ],
                temperature=0.0,
                max_tokens=1500,
                response_format={"type": "json_object"},
            )
            result = parse_agent_json(repair.choices[0].message.content or "")

        self.store.append_turn(
            student_token, conversation_id, safe_message, result["reply"]
        )
        return result
