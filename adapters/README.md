# Desktop Adapters

This directory holds the shared adapter contract ([base.py](base.py)) that lets **Multica Desktop Bridge** support multiple GUI AI desktop apps behind a single architecture.

## Current Backends

| Desktop App | Implementation | Status |
|---|---|---|
| **Antigravity Desktop** | [`../sidecar/server.py`](../sidecar/server.py) + [`../sidecar/agy-desktop-shim.py`](../sidecar/agy-desktop-shim.py) | ✅ Built-in & E2E verified (`v1.0.0`) |
| **Codex Desktop** | Planned (see [`../docs/DESKTOP_ADAPTERS.md`](../docs/DESKTOP_ADAPTERS.md#codex-desktop-adapter-blueprint)) | 📋 Blueprint / PRs welcome |
| **Claude Desktop** | Planned (see [`../docs/DESKTOP_ADAPTERS.md`](../docs/DESKTOP_ADAPTERS.md#claude-desktop-adapter-blueprint)) | 📋 Blueprint / PRs welcome |

## Adding a New Desktop Backend

1. Implement a loopback-only HTTP server conforming to `DesktopBackend` in [base.py](base.py) (or write an equivalent server in Node/Go/Rust exposing `/healthz`, `/v1/models`, `/v1/logs`, and `/v1/run` NDJSON).
2. Write `runtime.json` (`host`, `port`, `token`, `pid`, `version`) atomically into a per-backend data directory under `~/.gemini/antigravity/sidecar_data/...` or your backend's own app-data folder.
3. Reuse `sidecar/shim_launcher.cs` and the `task_env.ps1` credential isolation pattern from `sidecar/agy-desktop-shim.py`.
4. Pair it with a protocol shim matching the Multica `--protocol-family` for your target runtime (`antigravity`, `codex`, `claude`, etc.).

Full step-by-step blueprints are documented in [docs/DESKTOP_ADAPTERS.md](../docs/DESKTOP_ADAPTERS.md).
