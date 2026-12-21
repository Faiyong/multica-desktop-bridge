# Contributing

Thank you for your interest in improving **Multica Desktop Bridge**!

## Development Setup

1. Ensure you have Python 3.9+ and Windows (for compiling `shim_launcher.cs` via `.NET Framework 4.0 csc.exe`).
2. Core Antigravity implementation lives under `sidecar/`; shared adapter contract lives under `adapters/`; installer scripts live under `scripts/`; docs live under `docs/`.
3. Verify locally:
   ```powershell
   python -m py_compile adapters/base.py sidecar/server.py sidecar/agy-desktop-shim.py
   ./scripts/build.ps1
   ./sidecar/agy-desktop-shim.exe --version
   ./sidecar/agy-desktop-shim.exe models
   ```
4. Never commit local runtime files, logs, credentials, tokens, or personal absolute paths (`runtime.json`, `task_env.ps1`, `*.log`, `events/`, `config.json`).

## Contributing a Codex Desktop / Claude Desktop Adapter

We warmly welcome PRs implementing verified adapters for **Codex Desktop** or **Claude Desktop**.
Follow the contract in [`adapters/base.py`](adapters/base.py) and the acceptance checklist in [`docs/DESKTOP_ADAPTERS.md`](docs/DESKTOP_ADAPTERS.md).

## Pull Request Checklist

- Keep Python modules dependency-free (standard library only) whenever possible.
- Keep `sidecar/shim_launcher.cs` compatible with .NET Framework 4.0 `csc.exe` (C# 5 syntax).
- Keep PowerShell scripts compatible with Windows PowerShell 5.1 (avoid `&&`/`||`, write JSON as UTF-8 without BOM).
- Update `README.md` / `README_EN.md` and `docs/DESKTOP_ADAPTERS.md` when adding or changing a backend.
- Ensure CI checks pass on both Ubuntu and Windows runners.
