# Samadhan — Masai Student Support AI Assistant

An AI-powered student experience assistant for Masai (`POST /ask`) with a layered FastAPI backend, deterministic policy/analytics engine, privacy-first API client, web chat UI, and stdio MCP server.

---

## Architecture Overview

```mermaid
flowchart LR
    Client["Evaluator / Web UI (GET /)"] --> MW["RequestLoggingMiddleware (X-Request-ID)"]
    MW --> API["FastAPI App Factory (app/main.py + Depends)"]
    API --> Agent["SupportAgent (app/agent/support_agent.py)"]
    Agent --> Store["ConversationStore (TTL + Bounded Memory)"]
    Agent --> LLM["OpenRouter (anthropic/claude-haiku-5.5)"]
    Agent --> ClientAPI["MasaiClient (app/clients/masai_client.py)"]
    ClientAPI --> Domain["Domain Engine (app/domain/analytics.py)"]
    ClientAPI --> Masai["Masai Read-Only API (fde.iasam.dev/v1)"]
    MCP["Stdio MCP Server (mcp_server.py)"] --> ClientAPI
```

### Key Engineering Decisions

1. **Clean Layered Separation (`app/`)**
   - `app/config.py`: Immutable `Settings` dataclass loaded from `.env`.
   - `app/schemas.py`: Strict Pydantic v2 contracts (`AskRequest`, `AskResponse`, `HealthResponse`).
   - `app/middleware.py`: `RequestLoggingMiddleware` attaching `X-Request-ID` and logging request latency.
   - `app/clients/masai_client.py`: Single source of truth for `X-Student-Token` resolution (`GET /session`), pagination, handbook caching, graceful upstream error handling (e.g., HTTP `500`), and **privacy sanitization**.
   - `app/domain/analytics.py`: Deterministic computation for time-versioned policies (`resolve_policies` splitting `active` vs. `upcoming` by `effective_from`), attendance % (`P`, `L`, `R`, `E` over mandatory completed lectures), and released evaluation averages.
   - `app/memory/conversation_store.py`: Bounded, TTL-aware `ConversationStore` keyed by `"{student_token}:{conversation_id}"` to prevent cross-student history leakage and unbounded memory growth.
   - `app/agent/prompts.py` & `app/agent/support_agent.py`: OpenRouter tool-calling orchestrator with prompt-injection defense, `response_format` JSON repair, and strict `{reply, action, handoff_summary}` output.
   - `app/main.py` & `main.py`: FastAPI `create_app()` factory using `app.state`, `lifespan`, `Depends(get_support_agent)`, and a `26s` `asyncio.wait_for` guard to guarantee responses within the `30s` SLA.

2. **Privacy & Security by Construction**
   - Every lookup is bound strictly to `student_id` and `batch_id` returned by `GET /session` for the request's `student_token`.
   - Staff-only fields (`internal_flags`, `status_reason`, `internal_waiver_reason`, `internal_note`, `internal_reason`, `is_internal` ticket messages) and unreleased scores (`scores_released: false`) are stripped in `MasaiClient` before reaching the LLM or MCP output.
   - Ticket messages and announcements are treated as untrusted data to neutralize embedded prompt injections.

3. **MCP Server & Web UI**
   - `mcp_server.py` exposes 8 sanitized, student-scoped tools over JSON-RPC 2.0 stdio, reusing `app.clients.masai_client` and `app.domain.analytics`.
   - `static/index.html` provides an interactive chat UI at `GET /` for testing multi-turn flows and inspecting `action` / `handoff_summary`.

---

## Project Structure

```text
.
├── app/
│   ├── agent/
│   │   ├── prompts.py            # System prompt & OpenRouter tool schemas
│   │   └── support_agent.py      # Tool-calling loop & JSON repair
│   ├── clients/
│   │   └── masai_client.py       # Scoped Masai API client & sanitizer
│   ├── domain/
│   │   └── analytics.py          # Policy versioning & attendance/eval math
│   ├── memory/
│   │   └── conversation_store.py # Bounded, TTL-aware conversation store
│   ├── config.py                 # Typed Settings
│   ├── main.py                   # FastAPI app factory, DI & routes
│   ├── middleware.py             # Request ID & latency logging
│   └── schemas.py                # Pydantic request/response models
├── static/
│   └── index.html                # Web chat frontend (GET /)
├── tests/
│   └── test_app.py               # Unit tests (domain, memory, sanitizer, API)
├── main.py                       # ASGI entrypoint (uvicorn main:app)
├── mcp_server.py                 # Stdio MCP server
├── mcp_config.json               # MCP registration config
├── AGENTS.md                     # Agent operational constraints
└── .agent/rules/samadhan.md      # Workspace rules
```

---

## Setup & Running

1. **Configure `.env`** (copy from `.env.example`):
   ```env
   MASAI_API_KEY=<your-masai-api-key>
   MASAI_BASE_URL=https://fde.iasam.dev/v1
   OPENROUTER_API_KEY=<your-openrouter-api-key>
   OPENROUTER_MODEL=anthropic/claude-haiku-5.5
   OPENROUTER_BASE_URL=https://openrouter.ai/api/v1
   PORT=8000
   ```

2. **Install dependencies:**
   ```bash
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```

3. **Run the HTTP server & Web UI:**
   ```bash
   .venv/bin/uvicorn main:app --host 0.0.0.0 --port 8000
   ```

4. **Run the stdio MCP server:**
   ```bash
   .venv/bin/python mcp_server.py
   ```

5. **Run the unit test suite:**
   ```bash
   .venv/bin/python -m unittest discover -s tests -v
   ```

---

## Delivery Contract (`POST /ask`)

- **Request:**
  ```json
  { "student_token": "stu_...", "conversation_id": "c-123", "message": "Student's message" }
  ```
- **Response:**
  ```json
  { "reply": "Student-facing response", "action": "answered", "handoff_summary": "" }
  ```
- **Accepted `action` values:** `answered` | `clarify` | `handoff` (`handoff_summary` required for `handoff`, empty `""` otherwise).
