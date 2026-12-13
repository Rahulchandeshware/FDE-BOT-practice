"""Deterministic policy versioning and attendance/evaluation analytics."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

PRESENT_ATTENDANCE_STATUSES = frozenset({"P", "L", "R", "E"})


def _parse_iso_utc(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def resolve_policies(
    policies: list[dict[str, Any]], now_utc: datetime | None = None
) -> dict[str, Any]:
    """Resolve time-versioned batch policies into active (effective_from <= now) and upcoming."""
    now = now_utc or datetime.now(timezone.utc)
    active_by_key: dict[str, tuple[datetime, dict[str, Any]]] = {}
    upcoming: list[dict[str, Any]] = []

    for policy in policies:
        key = policy.get("policy_key")
        eff = _parse_iso_utc(policy.get("effective_from"))
        if not key or eff is None:
            continue
        if eff <= now:
            prev = active_by_key.get(key)
            if prev is None or eff >= prev[0]:
                active_by_key[key] = (eff, policy)
        else:
            upcoming.append(policy)

    upcoming.sort(key=lambda p: p.get("effective_from") or "")
    return {
        "active": {
            key: {
                "value": item["value"],
                "effective_from": item["effective_from"],
                "note": item.get("note"),
            }
            for key, (_, item) in sorted(active_by_key.items())
        },
        "upcoming": upcoming,
    }


def summarize_attendance(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute attendance % across mandatory completed lectures (P, L, R, E count as present)."""
    mandatory_completed = [
        r
        for r in records
        if r.get("is_mandatory") and r.get("lecture_status") == "completed"
    ]
    present_count = sum(
        1 for r in mandatory_completed if r.get("status") in PRESENT_ATTENDANCE_STATUSES
    )
    total = len(mandatory_completed)
    pct = round((present_count / total) * 100, 2) if total > 0 else None
    return {
        "mandatory_completed_lectures": total,
        "attended_count_including_late_recording_and_excused": present_count,
        "absent_count": total - present_count,
        "attendance_pct": pct,
    }


def summarize_evaluations(submissions: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute released evaluation count and average percentage."""
    evals = [s for s in submissions if s.get("kind") == "evaluation"]
    released = [
        s for s in evals if s.get("scores_released") and s.get("score") is not None
    ]
    pcts = [
        (s["score"] / s["max_score"]) * 100
        for s in released
        if s.get("max_score")
    ]
    avg_pct = round(sum(pcts) / len(pcts), 2) if pcts else None
    return {
        "total_evaluations_in_submissions": len(evals),
        "released_evaluations_count": len(released),
        "released_average_pct": avg_pct,
    }
