# Multica Desktop Bridge

English | [简体中文](README.md)

Bridge the **Multica** local daemon (`multica daemon`) to local **AI Desktop apps** — reusing your desktop login session, GUI sidebar conversation history, models, skills, MCP/plugins, and permissions without maintaining a separate headless CLI login.

Built with a **3-layer decoupled architecture** (Native Launcher → Protocol Shim → Desktop Backend contract). **Antigravity Desktop** ships verified out of the box, alongside a clean [`DesktopBackend`](adapters/base.py) contract and an experimental macOS Codex Desktop adapter and a Claude Desktop blueprint.

---

## Compatibility Matrix

| Desktop App | Status | Multica `protocol_family` | Notes |
|---|---|---|---|
| **Antigravity Desktop** | ✅ Verified (`v1.0.0`) | `antigravity` | Built-in Sidecar (`sidecar/server.py`) + `agy-desktop-shim` |
| **Codex Desktop (macOS)** | Experimental | `codex` | [Native queue adapter and validation scope](adapters/codex_desktop/README.md) · [Optional DM and Vanish preview (Vanish requires a custom CLI with vanishagentbot)](adapters/codex_desktop/README.md#optional-communication-preview) |
| **Claude Desktop** | 📋 Adapter blueprint / PRs welcome | `claude` | See [docs/DESKTOP_ADAPTERS.md](docs/DESKTOP_ADAPTERS.md#claude-desktop-adapter-blueprint) |

> Only verified implementations ship in this repository—no mocked Codex/Claude desktop adapters. See [docs/DESKTOP_ADAPTERS.md](docs/DESKTOP_ADAPTERS.md) for full adapter blueprints and PR requirements.

---

## Screenshots

> Captured from a real environment with sensitive information redacted (issue keys, local paths, ports, session UUIDs, and unrelated projects removed).

### 1. Antigravity Desktop Sidebar (auto-created & resumed tasks)
![Antigravity Desktop Sidebar](docs/images/01-desktop-sidebar.png)

### 2. CLI Health Check & Project Switching (`v1.1.0`)
![CLI Project Switching Demo](docs/images/02-cli-project-switching.png)

### 3. Sidecar Multi-Turn Lifecycle Log
![Sidecar Lifecycle Log](docs/images/03-bridge-lifecycle-log.png)

---

## Key Features

- **Native Desktop Session Reuse**: Tasks appear directly in the desktop sidebar (Antigravity auto-titles `[Multica] <ISSUE-KEY>` and tags `multica`), supporting multi-turn resume across comments.
- **Extensible Multi-Desktop Contract**: Shared `DesktopBackend` contract (`GET /healthz`, `GET /v1/models`, `GET /v1/logs`, `POST /v1/run` NDJSON) cleanly separates Multica protocols from target desktop apps.
- **Zero External Dependencies**: Sidecar, shim, and adapter contract use Python standard library only; the native launcher (`agy-desktop-shim.exe`) compiles with Windows' built-in `.NET Framework 4.0 csc.exe`.
- **No Windows `.cmd` Escaping Bugs**: Native `.exe` launcher safely forwards multiline prompts, quotes, `&`, `|`, and `>` while forcing `PYTHONUTF8=1`.
- **Safe Task Credential Passthrough**: Daemon-injected `MULTICA_*` environment variables (including task-scoped `mat_*` tokens) are written to `<workdir>\.multica\task_env.ps1` for PowerShell dot-sourcing—**never embedded in prompts or transcripts**—and deleted in `finally`.
- **Portable**: No hardcoded usernames or Python paths. Automatically discovers Python via `MULTICA_BRIDGE_PYTHON` → `sidecar.json` → `PATH` (skipping `Microsoft\WindowsApps` stubs).
- **Project Directory Switching**: Discover local Antigravity projects (`projects`), persist default or per-workspace project bindings (`use-project`, stored in `data/bridge_config.json`), and route new conversations directly into the chosen project via `ConversationService/CreateConversation(projectId=...)` (with `--project` / `--cwd` / `--cwd-mode` overrides).

---

## Architecture

```mermaid
flowchart LR
    M["Multica Server"] --> D["multica daemon"]
    D -->|"Native *.exe Launcher"| S["Protocol Shim"]
    S -->|"HTTP + Bearer Token (127.0.0.1)"| B["Desktop Backend (/v1/run NDJSON)"]
    B --> A["Antigravity Desktop (✅ v1.0.0)"]
    B -.-> C["Codex Desktop (macOS preview)"]
    B -.-> L["Claude Desktop (📋 Blueprint)"]
    A -->|"transcript_full.jsonl"| B
    B -->|"NDJSON stream"| S
    S -->|"stream-json / json / text"| D
    D -->|"updates run & issue"| M
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/DESKTOP_ADAPTERS.md](docs/DESKTOP_ADAPTERS.md).

---

## Quick Start (Antigravity Desktop)

### Option 1: One-Command Install (Recommended)

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1
```

Optional flags: `-PythonPath <path>`, `-TargetDir <path>`, `-SkipBuild`, `-SkipConfig`.

### Option 2: Manual Install

1. Copy `sidecar/sidecar.json`, `sidecar/server.py`, `sidecar/agy-desktop-shim.py`, and `sidecar/shim_launcher.cs` to `%USERPROFILE%\.gemini\config\sidecars\multica-bridge\`.
2. Set `"command"` in `sidecar.json` to your real `python.exe` path (UTF-8 **without BOM**).
3. Build `agy-desktop-shim.exe` via `.\scripts\build.ps1`.
4. Merge [examples/antigravity-config.snippet.json](examples/antigravity-config.snippet.json) into `%USERPROFILE%\.gemini\config\config.json`.

---

## Connect Multica

1. **Restart Antigravity Desktop** so it launches the `multica-bridge` Sidecar.
2. **Verify readiness**:
   ```powershell
   & "$env:USERPROFILE\.gemini\config\sidecars\multica-bridge\agy-desktop-shim.exe" login --status
   & "$env:USERPROFILE\.gemini\config\sidecars\multica-bridge\agy-desktop-shim.exe" models
   ```
3. **Register a Custom Runtime Profile & pin the local shim path**:
   ```powershell
   multica runtime profile create `
     --display-name "Antigravity Desktop" `
     --command-name "agy-desktop-shim" `
     --protocol-family "antigravity" `
     --description "Bridge Multica daemon to local Antigravity Desktop app"

   multica runtime profile set-path <PROFILE_ID> --path "$env:USERPROFILE\.gemini\config\sidecars\multica-bridge\agy-desktop-shim.exe"
   ```
4. **Restart the Multica daemon**:
   ```powershell
   multica daemon restart
   # Optional: auto-start at login
   multica daemon autostart enable
   ```

> **Note**: Moving an issue to *In Progress* alone does not trigger execution in Multica—make sure the agent is set as the issue's **Assignee**.

---

## Switching Project Directories

```powershell
# List local Antigravity Desktop projects
agy-desktop-shim.exe projects

# Switch default project by name, ID, or directory path
agy-desktop-shim.exe use-project my-service
agy-desktop-shim.exe use-project "D:\Code\my-service" --cwd-mode project

# Bind a specific Multica workspace to a different Antigravity project
agy-desktop-shim.exe use-project my-frontend --workspace <MULTICA_WORKSPACE_ID>

# Inspect or clear current binding
agy-desktop-shim.exe current-project
agy-desktop-shim.exe use-project --clear
```

Resolution priority: explicit `--project` → `cwd` matching a registered project folder → `workspace_mappings[MULTICA_WORKSPACE_ID]` → `default_project_id` / `default_cwd` → `ANTIGRAVITY_PROJECT_ID`.

---

## Extending to Codex Desktop & Claude Desktop

See [docs/DESKTOP_ADAPTERS.md](docs/DESKTOP_ADAPTERS.md) and [`adapters/base.py`](adapters/base.py) for the backend contract, protocol-family registration steps, and PR acceptance checklist.

---

## Logs, Security & Uninstall

- Sidecar log: `%USERPROFILE%\.gemini\antigravity\sidecar_data\multica-bridge\data\server.log`
- Shim log: `%USERPROFILE%\.gemini\antigravity\sidecar_data\multica-bridge\data\shim.log`
- Runtime state: `%USERPROFILE%\.gemini\antigravity\sidecar_data\multica-bridge\data\runtime.json`

Security: loopback-only (`127.0.0.1`), random per-start Bearer token, ephemeral `task_env.ps1` cleanup. Never share `runtime.json`, `task_env.ps1`, `*.log`, `events/`, `~/.multica/config.json`, or `~/.gemini/config/config.json`.

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\uninstall.ps1
# Or include logs/runtime data:
powershell -ExecutionPolicy Bypass -File .\scripts\uninstall.ps1 -RemoveData
multica runtime profile unset-path <PROFILE_ID>
```

---

## License

[MIT License](LICENSE) © 2026 Faiyong
