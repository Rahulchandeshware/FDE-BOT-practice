"""Stdio Model Context Protocol (MCP) server for the Masai Student Support API."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from typing import Any

from dotenv import load_dotenv

from app.clients.masai_client import MasaiClient, StudentAuthError
from app.domain.analytics import summarize_attendance, summarize_evaluations

load_dotenv()

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "samadhan-masai-support", "version": "1.0.0"}

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_student_context",
        "description": "Resolve a student_token and fetch core profile, batch info, active/upcoming policies, announcements, and handbook topics.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "student_token": {"type": "string", "description": "Authenticated student token (stu_...)"}
            },
            "required": ["student_token"],
        },
    },
    {
        "name": "get_fees",
        "description": "Fetch the authenticated student's fee plan, paid/total amounts, and EMI installments.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "student_token": {"type": "string", "description": "Authenticated student token (stu_...)"}
            },
            "required": ["student_token"],
        },
    },
    {
        "name": "get_attendance",
        "description": "Fetch the student's computed attendance summary and mandatory/optional lecture attendance records.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "student_token": {"type": "string", "description": "Authenticated student token (stu_...)"}
            },
            "required": ["student_token"],
        },
    },
    {
        "name": "get_submissions_and_assignments",
        "description": "Fetch released evaluation scores, batch assignments, and granted deadline exceptions.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "student_token": {"type": "string", "description": "Authenticated student token (stu_...)"}
            },
            "required": ["student_token"],
        },
    },
    {
        "name": "get_lectures",
        "description": "Fetch the batch lecture schedule and recording availability.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "student_token": {"type": "string", "description": "Authenticated student token (stu_...)"}
            },
            "required": ["student_token"],
        },
    },
    {
        "name": "get_progress",
        "description": "Fetch module-by-module progress and quiz scores (self-paced programs).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "student_token": {"type": "string", "description": "Authenticated student token (stu_...)"}
            },
            "required": ["student_token"],
        },
    },
    {
        "name": "get_tickets_and_exceptions",
        "description": "Fetch the student's public support tickets and granted exceptions.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "student_token": {"type": "string", "description": "Authenticated student token (stu_...)"}
            },
            "required": ["student_token"],
        },
    },
    {
        "name": "get_handbook_article",
        "description": "Fetch a Masai handbook article by slug (attendance, recordings, evaluations, assignments, certificates, fees, pause-resume, live-class-help, support-scope).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "slug": {"type": "string", "description": "Handbook article slug"}
            },
            "required": ["slug"],
        },
    },
]


async def call_tool(client: MasaiClient, name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "get_handbook_article":
        slug = str(args.get("slug", "")).strip()
        return await client.get_handbook_article(slug)

    student_token = str(args.get("student_token", "")).strip()
    if not student_token:
        raise ValueError("student_token is required.")

    if name == "get_student_context":
        return await client.get_core_context(student_token)

    session = await client.resolve_session(student_token)
    sid = session["student_id"]
    bid = session["batch_id"]

    if name == "get_fees":
        return await client.get_fees(sid, student_token)
    if name == "get_attendance":
        res = await client.get_attendance(sid, student_token)
        if "data" in res and isinstance(res["data"], list):
            return {"summary": summarize_attendance(res["data"]), "records": res["data"]}
        return res
    if name == "get_submissions_and_assignments":
        subs, assigns, excs = await asyncio.gather(
            client.get_submissions(sid, student_token),
            client.get_assignments(bid, student_token),
            client.get_exceptions(sid, student_token),
        )
        sub_list = subs.get("data", []) if isinstance(subs, dict) else []
        return {
            "evaluation_summary": summarize_evaluations(sub_list),
            "submissions": sub_list,
            "batch_assignments": assigns.get("data", assigns) if isinstance(assigns, dict) else assigns,
            "student_exceptions": excs.get("data", excs) if isinstance(excs, dict) else excs,
        }
    if name == "get_lectures":
        return await client.get_lectures(bid, student_token)
    if name == "get_progress":
        return await client.get_progress(sid, student_token)
    if name == "get_tickets_and_exceptions":
        tix, excs = await asyncio.gather(
            client.get_tickets(sid, student_token),
            client.get_exceptions(sid, student_token),
        )
        return {"tickets": tix, "exceptions": excs}

    raise ValueError(f"Unknown tool: {name}")


def _send(msg: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


async def serve() -> None:
    api_key = os.getenv("MASAI_API_KEY", "").strip()
    base_url = os.getenv("MASAI_BASE_URL", "https://fde.iasam.dev/v1").strip()
    if not api_key:
        raise RuntimeError("MASAI_API_KEY is not set.")

    client = MasaiClient(api_key=api_key, base_url=base_url)
    try:
        loop = asyncio.get_running_loop()
        while True:
            line = await loop.run_in_executor(None, sys.stdin.readline)
            if not line:
                break
            line = line.strip()
            if not line:
                continue

            try:
                req = json.loads(line)
            except json.JSONDecodeError:
                continue

            req_id = req.get("id")
            method = req.get("method")
            params = req.get("params") or {}

            # Notifications have no id
            if req_id is None:
                continue

            if method == "initialize":
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "protocolVersion": PROTOCOL_VERSION,
                            "capabilities": {"tools": {}},
                            "serverInfo": SERVER_INFO,
                        },
                    }
                )
            elif method == "ping":
                _send({"jsonrpc": "2.0", "id": req_id, "result": {}})
            elif method == "tools/list":
                _send({"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}})
            elif method == "tools/call":
                tool_name = params.get("name", "")
                tool_args = params.get("arguments") or {}
                try:
                    data = await call_tool(client, tool_name, tool_args)
                    _send(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {
                                "content": [
                                    {
                                        "type": "text",
                                        "text": json.dumps(data, ensure_ascii=False, indent=2),
                                    }
                                ],
                                "isError": False,
                            },
                        }
                    )
                except (StudentAuthError, ValueError, Exception) as exc:
                    _send(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {
                                "content": [{"type": "text", "text": str(exc)}],
                                "isError": True,
                            },
                        }
                    )
            else:
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32601, "message": f"Method not found: {method}"},
                    }
                )
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(serve())
