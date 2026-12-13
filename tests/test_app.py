"""Unit tests for domain analytics, bounded memory, sanitization, JSON parsing, and API contracts."""

from __future__ import annotations

import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from app.agent.support_agent import parse_agent_json
from app.clients.masai_client import MasaiClient
from app.domain.analytics import (
    resolve_policies,
    summarize_attendance,
    summarize_evaluations,
)
from app.main import app
from app.memory.conversation_store import ConversationStore


class PolicyResolutionTests(unittest.TestCase):
    def test_splits_active_and_upcoming_policies(self) -> None:
        now = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
        policies = [
            {
                "policy_key": "certificate_min_attendance_pct",
                "value": "80",
                "effective_from": "2026-09-13T09:00:00Z",
                "note": None,
            },
            {
                "policy_key": "certificate_min_attendance_pct",
                "value": "75",
                "effective_from": "2026-11-22T18:00:00Z",
                "note": "Revised",
            },
            {
                "policy_key": "evaluation_retake_fee_inr",
                "value": "499",
                "effective_from": "2026-10-11T09:00:00Z",
                "note": None,
            },
            {
                "policy_key": "evaluation_retake_fee_inr",
                "value": "799",
                "effective_from": "2026-12-22T00:00:00Z",
                "note": "Future",
            },
        ]
        resolved = resolve_policies(policies, now_utc=now)
        self.assertEqual(resolved["active"]["certificate_min_attendance_pct"]["value"], "75")
        self.assertEqual(resolved["active"]["evaluation_retake_fee_inr"]["value"], "499")
        self.assertEqual(len(resolved["upcoming"]), 1)
        self.assertEqual(resolved["upcoming"][0]["value"], "799")


class ConversationStoreTests(unittest.TestCase):
    def test_isolates_students_and_bounds_history(self) -> None:
        store = ConversationStore(max_turns=2, ttl_seconds=60)
        store.append_turn("tok_a", "c1", "u1", "a1")
        store.append_turn("tok_a", "c1", "u2", "a2")
        store.append_turn("tok_a", "c1", "u3", "a3")
        store.append_turn("tok_b", "c1", "other", "other_reply")

        turns_a = store.get_turns("tok_a", "c1")
        turns_b = store.get_turns("tok_b", "c1")
        self.assertEqual(len(turns_a), 4)
        self.assertEqual(turns_a[0]["content"], "u2")
        self.assertEqual(len(turns_b), 2)
        self.assertEqual(turns_b[0]["content"], "other")


class AttendanceSummaryTests(unittest.TestCase):
    def test_counts_p_l_r_e_and_ignores_optional_or_cancelled(self) -> None:
        records = [
            {"is_mandatory": True, "lecture_status": "completed", "status": "P"},
            {"is_mandatory": True, "lecture_status": "completed", "status": "L"},
            {"is_mandatory": True, "lecture_status": "completed", "status": "R"},
            {"is_mandatory": True, "lecture_status": "completed", "status": "E"},
            {"is_mandatory": True, "lecture_status": "completed", "status": "A"},
            {"is_mandatory": False, "lecture_status": "completed", "status": "P"},
            {"is_mandatory": True, "lecture_status": "cancelled", "status": "A"},
        ]
        summary = summarize_attendance(records)
        self.assertEqual(summary["mandatory_completed_lectures"], 5)
        self.assertEqual(summary["attended_count_including_late_recording_and_excused"], 4)
        self.assertEqual(summary["absent_count"], 1)
        self.assertEqual(summary["attendance_pct"], 80.0)


class EvaluationSummaryTests(unittest.TestCase):
    def test_ignores_unreleased_evaluations(self) -> None:
        subs = [
            {"kind": "evaluation", "scores_released": True, "score": 40, "max_score": 50},
            {"kind": "evaluation", "scores_released": False, "score": None, "max_score": 50},
            {"kind": "assignment", "scores_released": True, "score": 10, "max_score": 10},
        ]
        summary = summarize_evaluations(subs)
        self.assertEqual(summary["total_evaluations_in_submissions"], 2)
        self.assertEqual(summary["released_evaluations_count"], 1)
        self.assertEqual(summary["released_average_pct"], 80.0)


class JsonParsingTests(unittest.TestCase):
    def test_strips_markdown_fences_and_normalizes_handoff_summary(self) -> None:
        raw = '```json\n{"reply": "Done.", "action": "answered", "handoff_summary": "ignored"}\n```'
        parsed = parse_agent_json(raw)
        self.assertEqual(parsed, {"reply": "Done.", "action": "answered", "handoff_summary": ""})

    def test_handoff_requires_non_empty_summary(self) -> None:
        raw = '{"reply": "Passing to staff.", "action": "handoff", "handoff_summary": ""}'
        parsed = parse_agent_json(raw)
        self.assertEqual(parsed["action"], "handoff")
        self.assertTrue(len(parsed["handoff_summary"]) > 0)


class SanitizationTests(unittest.IsolatedAsyncioTestCase):
    async def test_strips_staff_only_and_unreleased_fields(self) -> None:
        client = MasaiClient(api_key="test")
        client._get = AsyncMock(
            side_effect=[
                (
                    200,
                    {
                        "id": 1,
                        "name": "Test",
                        "internal_flags": {"risk": "high"},
                        "status_reason": "secret",
                    },
                ),
                (
                    200,
                    {
                        "plan": "emi",
                        "internal_waiver_reason": "staff secret",
                    },
                ),
                (
                    200,
                    {
                        "data": [
                            {
                                "id": 10,
                                "scores_released": False,
                                "score": 45,
                                "grader_comment": "hidden",
                                "internal_note": "staff note",
                            }
                        ]
                    },
                ),
                (
                    200,
                    {
                        "data": [
                            {
                                "id": 20,
                                "messages": [
                                    {"body": "public", "is_internal": False},
                                    {"body": "secret", "is_internal": True},
                                ],
                            }
                        ]
                    },
                ),
                (
                    200,
                    {
                        "data": [
                            {"id": 30, "kind": "deadline_extension", "internal_reason": "secret"}
                        ]
                    },
                ),
            ]
        )
        try:
            prof = await client.get_student_profile(1, "tok")
            self.assertNotIn("internal_flags", prof)
            self.assertNotIn("status_reason", prof)

            fees = await client.get_fees(1, "tok")
            self.assertNotIn("internal_waiver_reason", fees)

            subs = await client.get_submissions(1, "tok")
            self.assertIsNone(subs["data"][0]["score"])
            self.assertIsNone(subs["data"][0]["grader_comment"])
            self.assertNotIn("internal_note", subs["data"][0])

            tix = await client.get_tickets(1, "tok")
            self.assertEqual(len(tix["data"][0]["messages"]), 1)
            self.assertEqual(tix["data"][0]["messages"][0]["body"], "public")

            excs = await client.get_exceptions(1, "tok")
            self.assertNotIn("internal_reason", excs["data"][0])
        finally:
            await client.close()


class HttpContractTests(unittest.TestCase):
    def test_frontend_health_request_id_and_validation(self) -> None:
        with TestClient(app) as client:
            r_home = client.get("/")
            self.assertEqual(r_home.status_code, 200)
            self.assertIn("Samadhan", r_home.text)
            self.assertIn("X-Request-ID", r_home.headers)

            r_health = client.get("/health")
            self.assertEqual(r_health.status_code, 200)
            self.assertEqual(r_health.json()["status"], "ok")

            r_empty = client.post(
                "/ask",
                json={"student_token": "stu_123", "conversation_id": "c1", "message": "   "},
            )
            self.assertEqual(r_empty.status_code, 400)


if __name__ == "__main__":
    unittest.main()
