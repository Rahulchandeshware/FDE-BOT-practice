"""Async client for the Masai Student Support read-only API."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

import httpx

from app.domain.analytics import resolve_policies


class StudentAuthError(Exception):
    """Raised when a student_token is invalid or unauthorized."""


class MasaiClient:
    """Scoped, read-only client for the Masai Student Support API.

    Acts as the single source of truth for:
    - Resolving X-Student-Token via GET /session
    - Stripping staff-only and unreleased fields before LLM/MCP consumption
    - Paginating list endpoints and handling upstream errors gracefully
    """

    def __init__(self, api_key: str, base_url: str = "https://fde.iasam.dev/v1") -> None:
        self.base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers={"X-API-Key": api_key},
            timeout=10.0,
        )
        self._handbook_index_cache: list[dict[str, Any]] | None = None
        self._handbook_article_cache: dict[str, dict[str, Any]] = {}

    async def close(self) -> None:
        await self._client.aclose()

    async def _get(
        self, path: str, student_token: str | None = None, params: dict[str, Any] | None = None
    ) -> tuple[int, Any]:
        headers = {"X-Student-Token": student_token} if student_token else {}
        try:
            resp = await self._client.get(path, headers=headers, params=params)
        except httpx.HTTPError as exc:
            return 503, {"error": "network_error", "message": str(exc)}

        try:
            data = resp.json()
        except Exception:
            data = {"raw": resp.text}
        return resp.status_code, data

    async def _get_paginated(
        self, path: str, student_token: str, max_pages: int = 10
    ) -> dict[str, Any]:
        all_items: list[Any] = []
        for page in range(1, max_pages + 1):
            params = {"page": page} if page > 1 else None
            status, data = await self._get(path, student_token=student_token, params=params)
            if status != 200:
                if page == 1:
                    return {
                        "error": "unavailable",
                        "status": status,
                        "message": f"Endpoint {path} returned HTTP {status}.",
                    }
                break
            if isinstance(data, dict) and "data" in data:
                items = data.get("data") or []
                all_items.extend(items)
                if not data.get("has_more"):
                    break
            elif isinstance(data, list):
                all_items.extend(data)
                break
            else:
                return data
        return {"data": all_items}

    async def resolve_session(self, student_token: str) -> dict[str, Any]:
        """Resolve a student_token to the authenticated student's session."""
        status, data = await self._get("/session", student_token=student_token)
        if status in (401, 403, 404):
            raise StudentAuthError(
                data.get("message", "Invalid or unauthorized student token.")
                if isinstance(data, dict)
                else "Invalid student token."
            )
        if status != 200 or not isinstance(data, dict) or "student_id" not in data:
            raise RuntimeError(f"Failed to resolve session (HTTP {status}): {data}")
        return data

    async def get_student_profile(self, student_id: int, student_token: str) -> dict[str, Any]:
        status, data = await self._get(f"/students/{student_id}", student_token=student_token)
        if status != 200 or not isinstance(data, dict):
            return {"error": "unavailable", "status": status}
        sanitized = dict(data)
        sanitized.pop("internal_flags", None)
        sanitized.pop("status_reason", None)
        return sanitized

    async def get_batch(self, batch_id: int, student_token: str) -> dict[str, Any]:
        status, data = await self._get(f"/batches/{batch_id}", student_token=student_token)
        if status != 200:
            return {"error": "unavailable", "status": status}
        return data

    async def get_batch_policies(self, batch_id: int, student_token: str) -> dict[str, Any]:
        status, data = await self._get(
            f"/batches/{batch_id}/policies", student_token=student_token
        )
        if status != 200 or not isinstance(data, dict):
            return {"error": "unavailable", "status": status}
        return data

    async def get_batch_announcements(self, batch_id: int, student_token: str) -> dict[str, Any]:
        return await self._get_paginated(f"/batches/{batch_id}/announcements", student_token)

    async def get_fees(self, student_id: int, student_token: str) -> dict[str, Any]:
        status, data = await self._get(f"/students/{student_id}/fees", student_token=student_token)
        if status != 200 or not isinstance(data, dict):
            return {
                "error": "unavailable",
                "status": status,
                "message": "Fee records are temporarily unavailable from the student system.",
            }
        sanitized = dict(data)
        sanitized.pop("internal_waiver_reason", None)
        return sanitized

    async def get_attendance(self, student_id: int, student_token: str) -> dict[str, Any]:
        return await self._get_paginated(f"/students/{student_id}/attendance", student_token)

    async def get_progress(self, student_id: int, student_token: str) -> dict[str, Any]:
        return await self._get_paginated(f"/students/{student_id}/progress", student_token)

    async def get_submissions(self, student_id: int, student_token: str) -> dict[str, Any]:
        res = await self._get_paginated(f"/students/{student_id}/submissions", student_token)
        if "data" not in res:
            return res
        cleaned = []
        for sub in res["data"]:
            item = dict(sub)
            item.pop("internal_note", None)
            if not item.get("scores_released", False):
                item["score"] = None
                item["grader_comment"] = None
            cleaned.append(item)
        return {"data": cleaned}

    async def get_assignments(self, batch_id: int, student_token: str) -> dict[str, Any]:
        return await self._get_paginated(f"/batches/{batch_id}/assignments", student_token)

    async def get_lectures(self, batch_id: int, student_token: str) -> dict[str, Any]:
        return await self._get_paginated(f"/batches/{batch_id}/lectures", student_token)

    async def get_tickets(self, student_id: int, student_token: str) -> dict[str, Any]:
        res = await self._get_paginated(f"/students/{student_id}/tickets", student_token)
        if "data" not in res:
            return res
        cleaned = []
        for t in res["data"]:
            item = dict(t)
            item["messages"] = [
                m for m in (item.get("messages") or []) if not m.get("is_internal", False)
            ]
            cleaned.append(item)
        return {"data": cleaned}

    async def get_exceptions(self, student_id: int, student_token: str) -> dict[str, Any]:
        res = await self._get_paginated(f"/students/{student_id}/exceptions", student_token)
        if "data" not in res:
            return res
        cleaned = []
        for exc in res["data"]:
            item = dict(exc)
            item.pop("internal_reason", None)
            cleaned.append(item)
        return {"data": cleaned}

    async def get_handbook_index(self) -> list[dict[str, Any]]:
        if self._handbook_index_cache is not None:
            return self._handbook_index_cache
        status, data = await self._get("/handbook")
        if status == 200 and isinstance(data, dict):
            self._handbook_index_cache = data.get("data") or []
            return self._handbook_index_cache
        return []

    async def get_handbook_article(self, slug: str) -> dict[str, Any]:
        if slug in self._handbook_article_cache:
            return self._handbook_article_cache[slug]
        status, data = await self._get(f"/handbook/{slug}")
        if status == 200 and isinstance(data, dict):
            self._handbook_article_cache[slug] = data
            return data
        return {"error": "not_found", "status": status, "slug": slug}

    async def get_core_context(self, student_token: str) -> dict[str, Any]:
        """Fetch session, profile, batch, resolved policies, announcements, and handbook index."""
        session = await self.resolve_session(student_token)
        sid = session["student_id"]
        bid = session["batch_id"]
        now = datetime.now(timezone.utc)
        profile, batch, policies_raw, announcements, handbook_index = await asyncio.gather(
            self.get_student_profile(sid, student_token),
            self.get_batch(bid, student_token),
            self.get_batch_policies(bid, student_token),
            self.get_batch_announcements(bid, student_token),
            self.get_handbook_index(),
        )
        raw_policy_list = policies_raw.get("data", []) if isinstance(policies_raw, dict) else []
        resolved_policies = (
            resolve_policies(raw_policy_list, now)
            if isinstance(raw_policy_list, list)
            else {"active": {}, "upcoming": []}
        )
        return {
            "current_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "session": session,
            "student": profile,
            "batch": batch,
            "resolved_policies": resolved_policies,
            "announcements": announcements.get("data", announcements),
            "handbook_topics": [
                {"slug": h.get("slug"), "title": h.get("title")} for h in handbook_index
            ],
        }
