"""Multica <-> Antigravity Desktop CLI Shim (`agy-desktop-shim`).

Implements the Antigravity CLI (`agy`) headless protocol (`--version`, `models`,
`--print`, `--output-format stream-json|json|text`, `--input-format stream-json`,
`--conversation`, `--model`, `--print-timeout`, etc.) and forwards runs over
loopback HTTP to the `multica-bridge` Antigravity Desktop Sidecar.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Optional

SHIM_VERSION = "1.5.29"

APP_DATA_DIR = Path(
    os.environ.get("ANTIGRAVITY_APP_DATA_DIR")
    or (Path.home() / ".gemini" / "antigravity")
)
DATA_DIR = APP_DATA_DIR / "sidecar_data" / "multica-bridge" / "data"
RUNTIME_FILE = DATA_DIR / "runtime.json"
SHIM_LOG_FILE = DATA_DIR / "shim.log"

FALLBACK_MODELS = [
    {"id": "default", "label": "Antigravity Desktop Default", "default": True},
    {"id": "pro", "label": "Antigravity Pro", "default": False},
    {"id": "flash", "label": "Antigravity Flash", "default": False},
    {"id": "flash_lite", "label": "Antigravity Flash Lite", "default": False},
    {"id": "gemini-4-neon-high", "label": "Gemini 4 Neon (High)", "default": False},
    {"id": "gemini-4-carbon-high", "label": "Gemini 4 Carbon (High)", "default": False},
    {"id": "gemini-4-hydrogen-medium", "label": "Gemini 4 Hydrogen (Medium)", "default": False},
]

DURATION_PART_RE = re.compile(r"(\d+(?:\.\d+)?)(ns|us|µs|ms|s|m|h)")


def log_shim(msg: str) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        # Keep log file bounded (~512 KB)
        if SHIM_LOG_FILE.exists() and SHIM_LOG_FILE.stat().st_size > 512 * 1024:
            lines = SHIM_LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()[-300:]
            SHIM_LOG_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with SHIM_LOG_FILE.open("a", encoding="utf-8", errors="replace") as f:
            f.write(f"[{ts}] {msg}\n")
    except OSError:
        pass


def parse_go_duration(raw: str) -> float:
    s = (raw or "").strip()
    if not s or s == "0":
        return 0.0
    try:
        return float(s)
    except ValueError:
        pass
    total = 0.0
    matched = False
    units = {
        "ns": 1e-9,
        "us": 1e-6,
        "µs": 1e-6,
        "ms": 1e-3,
        "s": 1.0,
        "m": 60.0,
        "h": 3600.0,
    }
    for m in DURATION_PART_RE.finditer(s):
        matched = True
        total += float(m.group(1)) * units[m.group(2)]
    return total if matched else 0.0


def load_runtime() -> Optional[dict[str, Any]]:
    if not RUNTIME_FILE.exists():
        return None
    try:
        data = json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))
        if data.get("host") and data.get("port") and data.get("token"):
            return data
    except Exception:
        pass
    return None


def check_health(rt: dict[str, Any], timeout: float = 3.0) -> Optional[dict[str, Any]]:
    conn: Optional[http.client.HTTPConnection] = None
    try:
        conn = http.client.HTTPConnection(str(rt["host"]), int(rt["port"]), timeout=timeout)
        conn.request("GET", "/healthz")
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        if resp.status == 200:
            return json.loads(raw)
    except Exception:
        return None
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass
    return None


def _sidecar_json_request(
    rt: dict[str, Any],
    method: str,
    path: str,
    body: Optional[dict[str, Any]] = None,
    timeout: float = 5.0,
) -> tuple[int, dict[str, Any]]:
    conn: Optional[http.client.HTTPConnection] = None
    try:
        conn = http.client.HTTPConnection(str(rt["host"]), int(rt["port"]), timeout=timeout)
        headers = {"Authorization": f"Bearer {rt['token']}"}
        payload: Optional[bytes] = None
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
            headers["Content-Length"] = str(len(payload))
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        try:
            data = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            data = {"raw": raw[:400]}
        return resp.status, data
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def fetch_models() -> list[dict[str, Any]]:
    rt = load_runtime()
    if rt:
        try:
            status, data = _sidecar_json_request(rt, "GET", "/v1/models", timeout=3.0)
            if status == 200:
                models = data.get("models")
                if isinstance(models, list) and models:
                    return models
        except Exception:
            pass
    return FALLBACK_MODELS


def emit_error(output_format: str, message: str, conv_id: str = "") -> int:
    if output_format == "stream-json":
        obj = {
            "event": "result",
            "conversation_id": conv_id,
            "result": {
                "conversation_id": conv_id,
                "status": "ERROR",
                "response": "",
                "error": message,
                "duration_seconds": 0.0,
                "num_turns": 1,
            },
        }
        print(json.dumps(obj, ensure_ascii=False), flush=True)
    elif output_format == "json":
        obj = {
            "conversation_id": conv_id,
            "status": "ERROR",
            "response": "",
            "error": message,
            "duration_seconds": 0.0,
            "num_turns": 1,
        }
        print(json.dumps(obj, ensure_ascii=False), flush=True)
    else:
        print(f"Error: {message}", file=sys.stderr, flush=True)
    return 1


def _ps_single_quote(val: str) -> str:
    return "'" + val.replace("'", "''") + "'"


def write_task_env_script(cwd: str) -> Optional[Path]:
    """Write daemon-injected MULTICA_* env vars (including task-scoped mat_ token)
    into <cwd>/.multica/task_env.ps1 so Desktop shell commands can dot-source them
    without ever exposing the token in the prompt or transcript.
    """
    multica_vars = {k: v for k, v in os.environ.items() if k.startswith("MULTICA_") and v}
    if not multica_vars:
        return None
    try:
        env_dir = Path(cwd) / ".multica"
        env_dir.mkdir(parents=True, exist_ok=True)
        env_file = env_dir / "task_env.ps1"
        lines = [f"$env:{k} = {_ps_single_quote(v)}" for k, v in sorted(multica_vars.items())]
        env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return env_file
    except OSError:
        return None


def run_single_turn(
    rt: dict[str, Any],
    prompt: str,
    conversation_id: str,
    cwd: str,
    model: str,
    timeout_s: float,
    output_format: str,
    suppress_init: bool = False,
    project: str = "",
    cwd_mode: str = "",
) -> tuple[int, str]:
    """Forward one prompt turn to the Sidecar and stream events to stdout.

    Returns (exit_code, resolved_conversation_id).
    """
    safe_ctx_keys = (
        "MULTICA_WORKSPACE_ID",
        "MULTICA_AGENT_ID",
        "MULTICA_TASK_ID",
        "MULTICA_ISSUE_ID",
        "MULTICA_RUN_ID",
        "MULTICA_SERVER_URL",
    )
    multica_ctx = {k: os.environ[k] for k in safe_ctx_keys if os.environ.get(k)}
    task_env_file = write_task_env_script(cwd)
    if task_env_file:
        multica_ctx["TASK_ENV_PS1"] = str(task_env_file)

    body_dict: dict[str, Any] = {
        "prompt": prompt,
        "conversation_id": conversation_id,
        "cwd": cwd,
        "model": model,
        "timeout_seconds": timeout_s,
        "multica_context": multica_ctx,
    }
    if project:
        body_dict["project"] = project
    if cwd_mode:
        body_dict["cwd_mode"] = cwd_mode

    payload = json.dumps(body_dict, ensure_ascii=False).encode("utf-8")

    conn = http.client.HTTPConnection(str(rt["host"]), int(rt["port"]), timeout=10.0)
    try:
        conn.connect()
        # Once connected, remove socket read timeout (or honor timeout_s + slack)
        if conn.sock is not None:
            conn.sock.settimeout(timeout_s + 30.0 if timeout_s > 0 else None)

        conn.request(
            "POST",
            "/v1/run",
            body=payload,
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "Authorization": f"Bearer {rt['token']}",
                "Content-Length": str(len(payload)),
            },
        )
        resp = conn.getresponse()
        if resp.status != 200:
            err_body = resp.read().decode("utf-8", errors="replace")[:400]
            return emit_error(output_format, f"Sidecar HTTP {resp.status}: {err_body}", conversation_id), conversation_id

        final_result: Optional[dict[str, Any]] = None
        resolved_conv_id = conversation_id

        while True:
            raw_line = resp.readline()
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                evt = json.loads(line)
            except json.JSONDecodeError:
                continue

            cid = str(evt.get("conversation_id") or "").strip()
            if cid:
                resolved_conv_id = cid

            ev_type = evt.get("event")
            if ev_type == "init" and suppress_init:
                continue
            if ev_type == "result":
                final_result = evt.get("result") or {}
                if final_result.get("conversation_id"):
                    resolved_conv_id = str(final_result["conversation_id"])

            if output_format == "stream-json":
                print(json.dumps(evt, ensure_ascii=False), flush=True)

        if final_result is None:
            return emit_error(output_format, "Sidecar 流提前结束，未收到 result 事件", resolved_conv_id), resolved_conv_id

        status = str(final_result.get("status") or "").upper()
        if output_format == "json":
            print(json.dumps(final_result, ensure_ascii=False), flush=True)
        elif output_format == "text":
            if status == "SUCCESS":
                print(final_result.get("response") or "", flush=True)
            else:
                print(f"Error: {final_result.get('error') or 'unknown error'}", file=sys.stderr, flush=True)

        return (0 if status == "SUCCESS" else 1), resolved_conv_id
    except Exception as e:
        return emit_error(output_format, f"连接 Antigravity Desktop Bridge 失败: {e}", conversation_id), conversation_id
    finally:
        try:
            conn.close()
        except Exception:
            pass
        if task_env_file:
            try:
                task_env_file.unlink(missing_ok=True)
            except OSError:
                pass


def parse_args(argv: list[str]) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "subcommand": None,
        "print_mode": False,
        "prompt": None,
        "output_format": "text",
        "input_format": "text",
        "conversation_id": "",
        "project": "",
        "cwd": "",
        "cwd_mode": "",
        "workspace_id": "",
        "clear": False,
        "model": "",
        "effort": "",
        "print_timeout": 0.0,
        "show_version": False,
        "show_help": False,
        "login_status": False,
        "positionals": [],
    }

    value_flags = {
        "--output-format": "output_format",
        "--input-format": "input_format",
        "--conversation": "conversation_id",
        "-r": "conversation_id",
        "--resume": "conversation_id",
        "--project": "project",
        "--cwd": "cwd",
        "--cwd-mode": "cwd_mode",
        "--workspace": "workspace_id",
        "--workspace-id": "workspace_id",
        "--model": "model",
        "--effort": "effort",
        "--print-timeout": "print_timeout",
    }
    ignored_value_flags = {
        "--add-dir",
        "--agent",
        "--mode",
        "--settings",
        "--json-schema",
        "--log-file",
    }
    bool_flags = {
        "--dangerously-skip-permissions",
        "--disable-slash-commands",
        "--sandbox",
        "--continue",
        "-c",
        "--new-project",
        "--remote-agent",
        "--remote-control",
    }

    i = 0
    n = len(argv)
    if n > 0 and argv[0] in (
        "models",
        "projects",
        "current-project",
        "use-project",
        "version",
        "help",
        "login",
        "agent",
        "agents",
    ):
        opts["subcommand"] = argv[0]
        i = 1

    while i < n:
        arg = argv[i]
        if arg == "--":
            opts["positionals"].extend(argv[i + 1 :])
            break
        if arg in ("--version", "-v"):
            opts["show_version"] = True
            i += 1
            continue
        if arg in ("--help", "-h"):
            opts["show_help"] = True
            i += 1
            continue
        if arg == "--status" and opts["subcommand"] == "login":
            opts["login_status"] = True
            i += 1
            continue
        if arg == "--clear" and opts["subcommand"] == "use-project":
            opts["clear"] = True
            i += 1
            continue

        # Handle --flag=value syntax
        if arg.startswith("-") and "=" in arg:
            k, v = arg.split("=", 1)
            if k in ("-p", "--print", "--prompt"):
                opts["print_mode"] = True
                opts["prompt"] = v
            elif k in value_flags:
                field = value_flags[k]
                opts[field] = parse_go_duration(v) if field == "print_timeout" else v
            # All other --k=v flags are accepted silently
            i += 1
            continue

        if arg in ("-p", "--print", "--prompt"):
            opts["print_mode"] = True
            if i + 1 < n and not argv[i + 1].startswith("-"):
                opts["prompt"] = argv[i + 1]
                i += 2
            else:
                i += 1
            continue

        if arg in value_flags:
            field = value_flags[arg]
            if i + 1 < n:
                v = argv[i + 1]
                opts[field] = parse_go_duration(v) if field == "print_timeout" else v
                i += 2
            else:
                i += 1
            continue

        if arg in ignored_value_flags:
            i += 2 if i + 1 < n else 1
            continue

        if arg in bool_flags:
            i += 1
            continue

        if arg.startswith("-"):
            i += 1
            continue

        opts["positionals"].append(arg)
        i += 1

    if opts["prompt"] is None and opts["positionals"]:
        opts["prompt"] = " ".join(opts["positionals"])

    return opts


def extract_stream_user_text(msg_obj: dict[str, Any]) -> str:
    content = (msg_obj.get("message") or {}).get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for blk in content:
            if isinstance(blk, dict) and blk.get("type") == "text":
                parts.append(str(blk.get("text") or ""))
        return "\n".join(parts)
    return ""


def main(argv: list[str]) -> int:
    # Force UTF-8 stdio on Windows
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    opts = parse_args(argv)

    if opts["show_version"] or opts["subcommand"] == "version":
        print(SHIM_VERSION, flush=True)
        return 0

    if opts["show_help"] or opts["subcommand"] == "help":
        print(
            "Usage of agy-desktop-shim (Antigravity Desktop Bridge):\n"
            "  -p, --print <prompt>          Run prompt in Antigravity Desktop App\n"
            "  --output-format <fmt>         text | json | stream-json\n"
            "  --input-format <fmt>          text | stream-json\n"
            "  --conversation, -r <id>       Resume Desktop conversation by ID\n"
            "  --project <id|name|path>      Target Antigravity project / directory\n"
            "  --cwd <path>                  Override working directory for this run\n"
            "  --cwd-mode <daemon|project>   Prefer Multica workdir or project directory\n"
            "  --model <slug>                Model override (default uses Desktop model)\n"
            "  --print-timeout <dur>         Optional timeout (0s = unlimited)\n"
            "  --version                     Print compatible agy version\n"
            "  models                        List available models\n"
            "  projects                      List local Antigravity projects\n"
            "  current-project               Show active default project mapping\n"
            "  use-project <id|name|path>    Switch default project (--clear, --cwd-mode, --workspace)",
            flush=True,
        )
        return 0

    if opts["subcommand"] == "models":
        models = fetch_models()
        print("Available models:", flush=True)
        for m in models:
            mid = str(m.get("id") or "")
            label = str(m.get("label") or mid)
            suffix = " (default)" if m.get("default") else ""
            print(f"  {mid}    {label}{suffix}", flush=True)
        return 0

    if opts["subcommand"] in ("projects", "current-project", "use-project"):
        rt = load_runtime()
        health = check_health(rt) if rt else None
        if not rt or not health or not health.get("ok"):
            print(
                "Error: multica-bridge Sidecar 未运行，无法查询或切换项目目录。",
                file=sys.stderr,
                flush=True,
            )
            return 1

        if opts["subcommand"] == "projects":
            status, data = _sidecar_json_request(rt, "GET", "/v1/projects", timeout=5.0)
            if status != 200:
                print(f"Error: HTTP {status}: {data}", file=sys.stderr, flush=True)
                return 1
            active_id = str(data.get("active_project_id") or "")
            print("Available Antigravity projects:", flush=True)
            for p in data.get("projects") or []:
                mark = "*" if p.get("id") == active_id else " "
                folders = ", ".join(p.get("folders") or []) or "(no folder)"
                tag = " [sidecar]" if p.get("is_sidecar") else ""
                print(f"  {mark} {p.get('name')}  ({p.get('id')}){tag}", flush=True)
                print(f"      {folders}", flush=True)
            print(f"cwd_mode: {data.get('cwd_mode') or 'daemon'}", flush=True)
            mappings = data.get("workspace_mappings") or {}
            if mappings:
                print("workspace_mappings:", flush=True)
                for ws, mv in mappings.items():
                    print(f"  {ws} -> {json.dumps(mv, ensure_ascii=False)}", flush=True)
            return 0

        if opts["subcommand"] == "current-project":
            status, data = _sidecar_json_request(rt, "GET", "/v1/project", timeout=5.0)
            if status != 200:
                print(f"Error: HTTP {status}: {data}", file=sys.stderr, flush=True)
                return 1
            print(json.dumps(data, ensure_ascii=False, indent=2), flush=True)
            return 0

        # use-project
        target = str(opts["project"] or (" ".join(opts["positionals"])).strip()).strip()
        payload: dict[str, Any] = {}
        if opts["clear"]:
            payload["clear"] = True
        elif target:
            payload["project"] = target
        if opts["cwd"]:
            payload["cwd"] = str(opts["cwd"])
        if opts["cwd_mode"]:
            payload["cwd_mode"] = str(opts["cwd_mode"])
        if opts["workspace_id"]:
            payload["workspace_id"] = str(opts["workspace_id"])
        if not payload:
            print(
                "Usage: agy-desktop-shim use-project <id|name|path> [--cwd-mode daemon|project] [--workspace <ws_id>] | --clear",
                file=sys.stderr,
                flush=True,
            )
            return 1
        status, data = _sidecar_json_request(rt, "POST", "/v1/project", body=payload, timeout=5.0)
        if status != 200:
            print(f"Error: HTTP {status}: {data.get('error') or data}", file=sys.stderr, flush=True)
            return 1
        if data.get("warning"):
            print(f"Warning: {data['warning']}", file=sys.stderr, flush=True)
        print(json.dumps(data, ensure_ascii=False, indent=2), flush=True)
        return 0

    if opts["subcommand"] == "login":
        rt = load_runtime()
        health = check_health(rt) if rt else None
        if health and health.get("ok") and health.get("ls_ready"):
            print("Signed in via Antigravity Desktop Bridge.", flush=True)
            return 0
        print("Antigravity Desktop Bridge Sidecar is not running.", file=sys.stderr, flush=True)
        return 1

    log_shim(f"invoke cwd={os.getcwd()} argv={argv!r}")

    output_format = str(opts["output_format"] or "text").lower()
    input_format = str(opts["input_format"] or "text").lower()

    rt = load_runtime()
    health = check_health(rt) if rt else None
    if not rt or not health or not health.get("ok"):
        msg = (
            "Antigravity Desktop Bridge Sidecar (multica-bridge) 未运行。"
            "请确认 Antigravity 桌面端已打开，并在 Plugins/Automations (Sidecars) 中启用了 Multica Desktop Bridge。"
        )
        log_shim(f"ERROR: {msg}")
        return emit_error(output_format, msg, opts["conversation_id"])

    if not health.get("ls_ready"):
        msg = "multica-bridge Sidecar 未获取到 ANTIGRAVITY_LS_ADDRESS，请通过 Antigravity 桌面端 Sidecar 启动。"
        log_shim(f"ERROR: {msg}")
        return emit_error(output_format, msg, opts["conversation_id"])

    cwd = str(opts["cwd"] or os.getcwd())
    conv_id = str(opts["conversation_id"] or "")
    project = str(opts["project"] or os.environ.get("MULTICA_BRIDGE_PROJECT", "") or "")
    cwd_mode = str(opts["cwd_mode"] or os.environ.get("MULTICA_BRIDGE_CWD_MODE", "") or "")
    model = str(opts["model"] or "")
    timeout_s = float(opts["print_timeout"] or 0.0)

    # Multi-turn NDJSON stdin mode
    if input_format == "stream-json":
        last_rc = 0
        first_turn = True
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if obj.get("event") != "user":
                continue
            prompt_text = extract_stream_user_text(obj)
            if not prompt_text.strip():
                continue
            rc, conv_id = run_single_turn(
                rt=rt,
                prompt=prompt_text,
                conversation_id=conv_id,
                cwd=cwd,
                model=model,
                timeout_s=timeout_s,
                output_format=output_format,
                suppress_init=not first_turn,
                project=project,
                cwd_mode=cwd_mode,
            )
            first_turn = False
            last_rc = rc
            if rc != 0:
                break
        return last_rc

    # Single-turn print mode
    prompt_text = opts["prompt"]
    if prompt_text is None:
        if not sys.stdin.isatty():
            prompt_text = sys.stdin.read()
        else:
            prompt_text = ""

    if not str(prompt_text).strip():
        return emit_error(output_format, "Empty prompt provided to agy-desktop-shim", conv_id)

    rc, resolved_conv = run_single_turn(
        rt=rt,
        prompt=str(prompt_text),
        conversation_id=conv_id,
        cwd=cwd,
        model=model,
        timeout_s=timeout_s,
        output_format=output_format,
        project=project,
        cwd_mode=cwd_mode,
    )
    log_shim(f"done rc={rc} conv={resolved_conv}")
    return rc


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
