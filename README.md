# Samadhan — Masai Student Support Bot

AI-powered student experience assistant for Masai, built with **FastAPI**, **OpenRouter (Haiku 5.5)**, and a **Model Context Protocol (MCP)** server.

## Project Structure

- `main.py` — FastAPI server exposing `GET /` (chat UI), `GET /health`, and `POST /ask` (with a 26s timeout guard).
- `agent.py` — OpenRouter tool-calling agent (`anthropic/claude-haiku-5.5`) with `(student_token, conversation_id)`-scoped memory, prompt-injection defense, attendance/evaluation summaries, and strict JSON output (`reply`, `action`, `handoff_summary`).
- `masai_client.py` — Scoped, read-only async client for `https://fde.iasam.dev/v1` with pagination, graceful error handling, and sanitization of staff-only/unreleased fields.
- `static/index.html` — Lightweight web chat frontend for interactive testing.
- `mcp_server.py` — Stdio MCP server (JSON-RPC 2.0) exposing the sanitized Masai Student Support tools.
- `mcp_config.json` — MCP server registration config.
- `tests/test_app.py` — Unit tests for sanitization, attendance/evaluation summaries, JSON parsing, and HTTP contracts.
- `AGENTS.md` & `.agent/rules/samadhan.md` — Agent workspace rules and operational constraints.

## Running Tests

```bash
/Users/quintype/FDE/.venv/bin/python -m unittest discover -s tests -v
```

## Setup

1. Configure `.env`:
   ```env
   MASAI_API_KEY=<your-masai-api-key>
   MASAI_BASE_URL=https://fde.iasam.dev/v1
   OPENROUTER_API_KEY=<your-openrouter-api-key>
   OPENROUTER_MODEL=<haiku-5.5-model-id>
   OPENROUTER_BASE_URL=https://openrouter.ai/api/v1
   PORT=8000
   ```

2. Run the HTTP server:
   ```bash
   /Users/quintype/FDE/.venv/bin/uvicorn main:app --host 0.0.0.0 --port 8000
   ```

3. Run the MCP server (stdio):
   ```bash
   /Users/quintype/FDE/.venv/bin/python /Users/quintype/FDE/mcp_server.py
   ```

## Delivery Contract (`POST /ask`)

- **Request:**
  ```json
  { "student_token": "stu_...", "conversation_id": "c-123", "message": "Student's message" }
  ```
- **Response:**
  ```json
  { "reply": "Student-facing response", "action": "answered", "handoff_summary": "" }
  ```
- **Actions:** `answered` | `clarify` | `handoff` (`handoff_summary` required when `action == "handoff"`).
