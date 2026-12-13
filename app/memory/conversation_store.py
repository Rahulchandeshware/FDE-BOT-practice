"""Bounded, TTL-aware conversation store scoped by (student_token, conversation_id)."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class _ConversationEntry:
    turns: list[dict[str, str]] = field(default_factory=list)
    updated_at: float = field(default_factory=time.monotonic)


class ConversationStore:
    """In-memory multi-turn conversation store with per-student isolation and TTL eviction."""

    def __init__(self, max_turns: int = 20, ttl_seconds: int = 3600) -> None:
        self._max_messages = max_turns * 2
        self._ttl_seconds = ttl_seconds
        self._store: dict[str, _ConversationEntry] = {}

    @staticmethod
    def _make_key(student_token: str, conversation_id: str) -> str:
        return f"{student_token}:{conversation_id}"

    def _evict_expired(self) -> None:
        now = time.monotonic()
        expired = [
            k for k, v in self._store.items() if now - v.updated_at > self._ttl_seconds
        ]
        for k in expired:
            del self._store[k]

    def get_turns(self, student_token: str, conversation_id: str) -> list[dict[str, str]]:
        """Return a copy of the conversation turns for the scoped student + conversation."""
        self._evict_expired()
        key = self._make_key(student_token, conversation_id)
        entry = self._store.get(key)
        if entry is None:
            return []
        entry.updated_at = time.monotonic()
        return list(entry.turns)

    def append_turn(
        self,
        student_token: str,
        conversation_id: str,
        user_message: str,
        assistant_reply: str,
    ) -> None:
        """Append a user/assistant turn pair, bounding history to max_turns."""
        key = self._make_key(student_token, conversation_id)
        entry = self._store.setdefault(key, _ConversationEntry())
        entry.turns.append({"role": "user", "content": user_message})
        entry.turns.append({"role": "assistant", "content": assistant_reply})
        if len(entry.turns) > self._max_messages:
            entry.turns = entry.turns[-self._max_messages :]
        entry.updated_at = time.monotonic()

    def clear(self) -> None:
        self._store.clear()
