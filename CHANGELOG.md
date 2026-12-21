# Changelog

## [1.1.0] - 2026-12-21

### Added
- **Project Directory Switching**:
  - Added `GET /v1/projects`, `GET /v1/project`, and `POST /v1/project` endpoints on the Sidecar, backed by persistent `data/bridge_config.json`.
  - Discovers local Antigravity Desktop projects from `~/.gemini/config/projects/*.json` (supporting Windows percent-encoded `file:///` URIs, Unicode paths, and `gitFolder.folderUri`).
  - Routes conversations into the selected `projectId` via `ConversationService/CreateConversation` (with graceful fallback to `agentapi new-conversation`).
  - Added `projects`, `current-project`, `use-project` subcommands and `--project`, `--cwd`, `--cwd-mode`, `--workspace` flags to `agy-desktop-shim.py` (plus `MULTICA_BRIDGE_PROJECT` / `MULTICA_BRIDGE_CWD_MODE` env overrides).
  - Supports per-workspace mappings (`workspace_mappings[MULTICA_WORKSPACE_ID]`) and `cwd_mode` (`daemon` vs `project`).
  - Added `ProjectInfo`, `RunRequest.project_id`, and `RunRequest.cwd_mode` to `adapters/base.py`.
  - Added unit tests in `tests/test_projects.py` and integrated them into GitHub Actions CI.

## [1.0.0] - 2026-12-21

### Added
- **Multi-Desktop Adapter Architecture**:
  - `adapters/base.py`: Shared stdlib-only `DesktopBackend` contract (`ModelInfo`, `HealthStatus`, `RunRequest`, NDJSON event builders).
  - `docs/DESKTOP_ADAPTERS.md` & `adapters/README.md`: Compatibility matrix and honest blueprints for adding **Codex Desktop** and **Claude Desktop** backends.
- **Antigravity Desktop Backend (Verified E2E)**:
  - `sidecar/server.py`: Antigravity Desktop Sidecar exposing loopback HTTP + NDJSON API (`/healthz`, `/v1/models`, `/v1/logs`, `/v1/run`).
  - `sidecar/agy-desktop-shim.py`: Full CLI protocol shim implementing the Multica `antigravity` runtime protocol (`--version`, `models`, `login --status`, `--print`, `--output-format`, `--input-format`, `--conversation`, `--print-timeout`).
  - `sidecar/shim_launcher.cs`: Native Windows launcher compiled via built-in .NET Framework 4.0 `csc.exe` with portable Python auto-discovery (`MULTICA_BRIDGE_PYTHON` → `sidecar.json` → `PATH`).
  - Ephemeral `task_env.ps1` mechanism to pass task-scoped `MULTICA_*` credentials safely without leaking them into prompts or transcripts, automatically cleaned up on run completion.
  - Conversation tagging (`["multica"]`), automatic `[Multica] <ISSUE-KEY>` titles, UUID disambiguation, model fallback, and subagent wakeup grace handling.
- Open-source packaging with `install.ps1`, `uninstall.ps1`, `build.ps1`, bilingual READMEs, architecture docs, config snippets, MIT License, and GitHub Actions CI.
