# Multi-Desktop Adapter Guide (Antigravity / Codex / Claude)

**Multica Desktop Bridge** separates **Multica protocol translation** from **Desktop App control** so the same architecture can bridge multiple GUI AI desktop apps:

```text
Multica Server
  └─ multica daemon
       └─ Native Windows Launcher (shim_launcher.cs -> *.exe)
            └─ Protocol Shim (matches Multica protocol_family)
                 └─ Loopback HTTP + Bearer Token + NDJSON (/healthz, /v1/models, /v1/run)
                      ├─ Antigravity Desktop Backend  [✅ Verified v1.0.0]
                      ├─ Codex Desktop Backend        [📋 Blueprint]
                      └─ Claude Desktop Backend       [📋 Blueprint]
```

> **Transparency note**: This repository ships a **battle-tested, end-to-end verified** backend for **Antigravity Desktop** (`sidecar/`). We intentionally do **not** ship unverified mocks or fragile hacks for Codex Desktop or Claude Desktop. Instead, this document captures the exact contract and blueprint for adding verified Codex Desktop and Claude Desktop adapters via PRs.

---

## Compatibility Matrix

| Target Desktop App | Status | Multica `protocol_family` | Local Backend Location |
|---|---|---|---|
| **Antigravity Desktop** | ✅ Verified (`v1.0.0`) | `antigravity` | Managed Sidecar (`sidecar/server.py`) |
| **Codex Desktop** | 📋 Blueprint / PRs welcome | `codex` | Companion service / bridge implementing `DesktopBackend` |
| **Claude Desktop** | 📋 Blueprint / PRs welcome | `claude` | Companion service / bridge implementing `DesktopBackend` |

---

## Shared Backend Contract

Every desktop backend satisfies [`adapters/base.py`](../adapters/base.py) and exposes four loopback-only endpoints on `127.0.0.1`:

| Endpoint | Auth | Purpose |
|---|---|---|
| `GET /healthz` | None | Reports `{ ok, version, pid, ls_ready }` (new adapters may also include `backend` and `ready`). |
| `GET /v1/models` | `Bearer <token>` | Lists models available in the desktop app. |
| `GET /v1/logs` | `Bearer <token>` | Returns recent diagnostic lines (in-memory ring buffer). |
| `POST /v1/run` | `Bearer <token>` | Accepts `RunRequest` JSON and streams NDJSON events (`init` → `step_update`* → `result`). |

### Shared Security & Windows Launcher Layer (Reuse As-Is)
Any new desktop adapter should reuse:
1. **`sidecar/shim_launcher.cs`**: Compiles with built-in `.NET Framework 4.0 csc.exe`, avoids `.cmd` escaping bugs on multiline prompts / `&` / `|` / `>`, sets `PYTHONUTF8=1`, and resolves Python without hardcoded user paths.
2. **Ephemeral `task_env.ps1` isolation**: Write daemon-injected `MULTICA_*` variables (including task-scoped `mat_*` tokens) to `<cwd>\.multica\task_env.ps1`, never put secrets in prompts or chat transcripts, and delete the file inside a `finally` block.
3. **Loopback + random Bearer token**: Bind strictly to `127.0.0.1` and regenerate a fresh `secrets.token_hex(24)` token on every backend restart, published atomically via `runtime.json`.

---

## Antigravity Desktop Adapter (Reference Implementation)

- **Server**: [`sidecar/server.py`](../sidecar/server.py)
- **Shim**: [`sidecar/agy-desktop-shim.py`](../sidecar/agy-desktop-shim.py)
- **How it bridges**:
  - Runs as a managed Antigravity Desktop Sidecar (`restart_policy: always`), receiving `ANTIGRAVITY_LS_ADDRESS`, `ANTIGRAVITY_CSRF_TOKEN`, and `ANTIGRAVITY_AGENTAPI_EXE`.
  - Creates/resumes real GUI conversations via `agentapi` + `ConversationService`.
  - Tags conversations with `["multica"]` and titles them `[Multica] <ISSUE-KEY>`.
  - Tails `transcript_full.jsonl` incrementally to emit `step_update` tool calls, text responses, and token usage.
  - Handles model-unavailable fallback and waits for child subagent wakeup replies before emitting `result`.

---

## Codex Desktop Adapter Blueprint

An [experimental macOS implementation](../adapters/codex_desktop/README.md)
uses the Codex stdio protocol directly. It exercises the native desktop queue
without a listening HTTP server. The shared HTTP backend below remains a
separate design target. See [live issue resume evidence](../adapters/codex_desktop/VALIDATION.md).

> Note: Multica already supports the **Codex CLI** (`codex app-server`) natively. A **Codex Desktop** adapter is specifically for routing Multica tasks into the **Codex Desktop GUI** so tasks reuse the desktop app's login state, visible thread history, permissions, and workspace settings.

### What to implement
1. **Desktop backend (`adapters/codex_desktop/server.py`)** implementing `DesktopBackend`:
   - **Session create/resume**: Open or send a turn to an existing Codex Desktop thread using the desktop app's supported local IPC/app-server/extension hook (avoid fragile UI pixel scraping when a structured IPC channel is available).
   - **Workspace binding**: Pass `request.cwd` and inject the `task_env.ps1` dot-source instruction for `multica` CLI calls.
   - **Event tailing**: Map thread item updates (user message, tool/command execution, assistant message delta, token usage, error) into `make_step_event(...)` and emit `make_result_event(...)` when the turn reaches idle/completed.
   - **Readiness**: Return `ready=True` in `health()` only when the Codex Desktop host process / IPC endpoint is connected and authenticated.
2. **Protocol shim (`adapters/codex_desktop/codex_desktop_shim.py`)**:
   - Accept the CLI / JSON-RPC flags expected by Multica's `codex` runtime provider (`multica runtime profile create --protocol-family codex --command-name codex-desktop-shim`).
   - Forward turns to the loopback HTTP API (`POST /v1/run`) using the same `runtime.json` discovery and `task_env.ps1` cleanup helpers.
   - Translate `init` / `step_update` / `result` NDJSON events into the output schema Multica expects for the `codex` protocol family.
3. **Launcher & packaging**:
   - Reuse `sidecar/shim_launcher.cs` (optionally parameterizing the target Python script filename so one `.cs` launcher compiles `codex-desktop-shim.exe`).
   - Register in Multica:
     ```powershell
     multica runtime profile create `
       --display-name "Codex Desktop" `
       --command-name "codex-desktop-shim" `
       --protocol-family "codex" `
       --description "Bridge Multica daemon to local Codex Desktop app"

     multica runtime profile set-path <PROFILE_ID> --path "<PATH_TO>\codex-desktop-shim.exe"
     ```

---

## Claude Desktop Adapter Blueprint

> Note: Multica supports **Claude Code CLI** natively; a **Claude Desktop** adapter targets the **Claude Desktop GUI** so tasks reuse the desktop session, MCP servers, connectors, projects, and visible chat history.

### What to implement
1. **Desktop backend (`adapters/claude_desktop/server.py`)** implementing `DesktopBackend`:
   - **Session create/resume**: Bridge via Claude Desktop's supported local extension/MCP/IPC mechanism (note: Claude Desktop exposes rich local MCP integration; verify the version-specific automation mechanism for your OS before committing).
   - **Permission & tool visibility**: Surface tool invocations and approvals clearly in `step_update` events; report timeout/approval blocks as `ERROR` results with actionable messages instead of hanging silently.
   - **Model catalog**: Populate `GET /v1/models` with the models currently enabled in the user's Claude Desktop session (falling back cleanly to a desktop default).
   - **Credential hygiene**: Keep `task_env.ps1` scoped to `<cwd>\.multica\` and clean it up in `finally` — never paste `mat_*` tokens into chat messages.
2. **Protocol shim (`adapters/claude_desktop/claude_desktop_shim.py`)**:
   - Match the CLI flags and stream output format expected by Multica's `claude` protocol family.
   - Forward requests to `POST /v1/run` and map `init` / `step_update` / `result` events back to `multica daemon`.
3. **Register in Multica**:
   ```powershell
   multica runtime profile create `
     --display-name "Claude Desktop" `
     --command-name "claude-desktop-shim" `
     --protocol-family "claude" `
     --description "Bridge Multica daemon to local Claude Desktop app"

   multica runtime profile set-path <PROFILE_ID> --path "<PATH_TO>\claude-desktop-shim.exe"
   ```

---

## PR Acceptance Checklist for New Desktop Adapters

- End-to-end test screenshot/log (sanitized, no tokens/UUIDs/personal paths) showing:
  1. Multica issue assigned to the desktop runtime agent.
  2. Visible conversation created in the target desktop app.
  3. Multi-turn resume via follow-up comment.
  4. `task_env.ps1` deleted after run completion.
- Dependency-free Python (stdlib only) or clearly documented minimal runtime.
- No hardcoded usernames, personal absolute paths, or corporate domains.
- Graceful error message when the target desktop app is closed or not signed in.
