---
trigger: always_on
---

# Samadhan Project Rules

- Keep all student lookups strictly scoped to the `student_id` and `batch_id` returned by `GET /session` for the request's `student_token`.
- Keep `masai_client.py` as the single source of truth for API sanitization (stripping internal/unreleased fields) so both `main.py` (`SupportAgent`) and `mcp_server.py` share identical privacy and error-handling guarantees.
- Never hardcode OpenRouter secrets in source files; load them from `.env`.
- Ensure `POST /ask` always responds within 30 seconds and returns `{ "reply", "action", "handoff_summary" }`.
