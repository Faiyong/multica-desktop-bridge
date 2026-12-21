# Architecture & Protocol Reference

`multica-desktop-bridge` connects the **Multica** local daemon to local **AI Desktop apps** without requiring a separate headless CLI login session. Its reference implementation targets **Antigravity Desktop** (`sidecar/`), and [`adapters/base.py`](../adapters/base.py) + [DESKTOP_ADAPTERS.md](DESKTOP_ADAPTERS.md) define the shared contract for extending to **Codex Desktop** and **Claude Desktop**.

## High-Level Data Flow

```mermaid
flowchart LR
    M["Multica Server"] --> D["multica daemon"]
    D -->|"spawns agy-desktop-shim.exe"| S["agy-desktop-shim.py"]
    S -->|"HTTP + Bearer Token (127.0.0.1)"| B["multica-bridge Sidecar (server.py)"]
    B -->|"agentapi + ConversationService"| A["Antigravity Desktop App"]
    A -->|"writes transcript_full.jsonl"| T["Desktop Transcript"]
    T -->|"incremental tail"| B
    B -->|"NDJSON stream"| S
    S -->|"stdout stream-json / json / text"| D
    D -->|"updates run & issue"| M
```

## Components

### 1. Native Windows Launcher (`sidecar/shim_launcher.cs` → `agy-desktop-shim.exe`)
- Compiles with Windows' built-in .NET Framework 4.0 `csc.exe` (no extra SDK or Go/Rust toolchain needed).
- Avoids Windows `.cmd` / batch wrapper escaping bugs with newlines, quotes, `&`, `|`, and `>` inside long Multica prompts.
- Forces `PYTHONUTF8=1` and `PYTHONIOENCODING=utf-8` on the spawned Python process.
- Resolves Python in order:
  1. `MULTICA_BRIDGE_PYTHON` environment variable (if set and exists)
  2. `"command"` field in `sidecar.json` located next to the executable (if it points to an existing file and is not a `WindowsApps` Store stub)
  3. First real `python.exe` on `PATH` (skipping `Microsoft\WindowsApps` stubs)
  4. Fallback: `"python.exe"`

### 2. CLI Protocol Shim (`sidecar/agy-desktop-shim.py`)
Implements the Antigravity CLI (`agy`) protocol family expected by `multica daemon`:

| Invocation | Behavior |
|---|---|
| `--version` / `-v` / `version` | Prints compatible version (`1.5.29`) |
| `--help` / `-h` / `help` | Prints CLI usage |
| `models` | Queries `GET /v1/models` on Sidecar; falls back to built-in catalog if offline |
| `login --status` | Checks `GET /healthz` (`ok && ls_ready`) |
| `-p/--print <prompt>` | Single-turn execution |
| `--input-format stream-json` | Multi-turn NDJSON stdin loop (`event: "user"`) |
| `--output-format stream-json\|json\|text` | Streams NDJSON events, prints final JSON result, or prints plain text reply |
| `--conversation` / `-r` / `--resume <id>` | Resumes an existing Antigravity Desktop conversation |
| `--model <slug>` | Requests a model override (`default` / `auto` / `desktop` keeps Desktop default) |
| `--print-timeout <go-duration>` | Go-style timeout (`30s`, `5m`, `0s` = unlimited) |

Unrecognized flags are safely ignored for forward compatibility with newer Multica daemon builds.

### 3. Antigravity Desktop Sidecar (`sidecar/server.py`)
Managed by Antigravity Desktop (`restart_policy: always`), so it inherits:
- `ANTIGRAVITY_LS_ADDRESS`
- `ANTIGRAVITY_CSRF_TOKEN`
- `ANTIGRAVITY_AGENTAPI_EXE`
- `ANTIGRAVITY_APP_DATA_DIR`
- `ANTIGRAVITY_EXECUTABLE_DATA_DIR`
- `ANTIGRAVITY_PROJECT_ID` (optional)

On startup it binds `127.0.0.1:0` (or `MULTICA_BRIDGE_PORT`), generates a fresh 48-hex-char random Bearer token (`secrets.token_hex(24)`), and atomically writes `runtime.json` into:
`%USERPROFILE%\.gemini\antigravity\sidecar_data\multica-bridge\data\runtime.json`.

## Sidecar HTTP API

All endpoints except `/healthz` require `Authorization: Bearer <token>`.

### `GET /healthz`
Returns Sidecar status:
```json
{
  "ok": true,
  "version": "1.0.0",
  "pid": 12345,
  "ls_ready": true
}
```

### `GET /v1/models`
Returns available model entries:
```json
{
  "models": [
    { "id": "default", "label": "Antigravity Desktop Default", "default": true }
  ]
}
```

### `GET /v1/projects`
Discovers local Antigravity Desktop projects from `~/.gemini/config/projects/*.json` (decoding `file:///` URIs, including Windows percent-encoded drive letters and `gitFolder.folderUri`), along with active defaults and `workspace_mappings`.

### `GET /v1/project` & `POST /v1/project`
Reads or persists the active project configuration in `data/bridge_config.json`:
```json
{
  "project": "my-service",
  "cwd_mode": "project",
  "workspace_id": ""
}
```
Pass `{"clear": true}` (optionally scoped by `"workspace_id"`) to revert to the Sidecar fallback project.

### `GET /v1/logs`
Returns up to the last 200 log lines from memory.

### `POST /v1/run`
Request body:
```json
{
  "prompt": "...",
  "conversation_id": "",
  "cwd": "C:\\path\\to\\workdir",
  "project": "",
  "cwd_mode": "daemon",
  "model": "",
  "timeout_seconds": 0,
  "title": "",
  "multica_context": {
    "MULTICA_WORKSPACE_ID": "...",
    "MULTICA_ISSUE_ID": "...",
    "MULTICA_TASK_ID": "...",
    "MULTICA_RUN_ID": "...",
    "MULTICA_AGENT_ID": "...",
    "MULTICA_SERVER_URL": "...",
    "TASK_ENV_PS1": "C:\\path\\to\\workdir\\.multica\\task_env.ps1"
  }
}
```

Response: `Content-Type: application/x-ndjson; charset=utf-8` streaming events:
- `init`: emitted immediately once the conversation ID is known.
- `step_update`: emitted incrementally as `transcript_full.jsonl` (or `transcript.jsonl`) appends `USER_INPUT`, `PLANNER_RESPONSE` tool calls, and completed assistant text responses.
- `result`: terminal event with `status` (`SUCCESS` or `ERROR`), `response`, `error`, `duration_seconds`, `num_turns`, and token `usage`.

## Conversation Lifecycle Details

1. **Title derivation**:
   - Uses explicit `title` if supplied.
   - Otherwise extracts issue keys like `PROJ-123` from workdir path segments (`^([a-zA-Z]{2,10}-\d+)-[0-9a-f]{8,}$`) → `[Multica] PROJ-123`.
   - Otherwise derives a concise title from the first meaningful prompt line.
2. **UUID disambiguation on creation**:
   - Filters out UUIDs already present in the prompt text or pre-creation `ListConversations` snapshot.
   - Confirms candidate UUIDs with `GetConversation` so issue/task UUIDs are never confused with the new conversation ID.
   - Falls back to diffing `ListConversations` against the pre-creation snapshot.
3. **Tagging**:
   - Best-effort `UpdateConversation` call tags created conversations with `["multica"]` for easy filtering in Desktop.
4. **Model fallback**:
   - If `agentapi` rejects a requested `--model` slug (e.g., unavailable in the Desktop catalog), the Sidecar logs the event and retries using the Desktop default model.
5. **Subagent wakeup grace window**:
   - Polls both the parent conversation `runState` and child conversations (`parentConversationId`).
   - When child subagents finish, waits up to `CHILD_WAKEUP_GRACE_S` (`6.0s`) for the parent agent's wakeup reply before declaring the turn complete.

- `ANTIGRAVITY_CONFIG_DIR` (optional override for `~/.gemini/config` when discovering projects)
- `MULTICA_BRIDGE_PROJECT` / `MULTICA_BRIDGE_CWD_MODE` (optional per-process overrides for `agy-desktop-shim`)
- **Creation path**: When a target `projectId` is resolved, `server.py` prefers `ConversationService/CreateConversation` (which accepts `projectId` directly and returns the exact conversation ID), falling back gracefully to `agentapi new-conversation` if needed.

## Security & Credential Isolation

- **Loopback only**: Binds strictly to `127.0.0.1`.
- **Ephemeral auth**: Random Bearer token regenerated every Sidecar restart; stored locally in `runtime.json`.
- **Task credential passthrough (`task_env.ps1`)**:
  - Multica daemon injects task-scoped `MULTICA_*` environment variables (including `mat_*` tokens) into `agy-desktop-shim.exe`.
  - The shim writes them to `<cwd>\.multica\task_env.ps1` instead of embedding tokens inside the prompt or conversation transcript.
  - The injected context instructs the Desktop agent to dot-source `. '<task_env.ps1>'` in PowerShell before calling `multica` CLI commands without printing the file's contents.
  - The shim removes `task_env.ps1` inside a `finally` block as soon as the run finishes.
