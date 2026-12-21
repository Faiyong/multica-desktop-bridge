"""Antigravity Desktop <-> Multica Bridge Sidecar (v1.0).

Runs inside the Antigravity Desktop App as a managed Sidecar so it receives:
- ANTIGRAVITY_LS_ADDRESS
- ANTIGRAVITY_CSRF_TOKEN
- ANTIGRAVITY_AGENTAPI_EXE

Exposes a loopback-only HTTP + NDJSON streaming API for `agy-desktop-shim`,
allowing the Multica daemon to execute tasks directly inside Antigravity Desktop
conversations (visible in the Desktop sidebar with full Desktop auth, models,
skills, plugins, and permissions).
"""

from __future__ import annotations

import collections
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

VERSION = "1.0.0"

UUID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.I,
)

POLL_INTERVAL_S = 0.6
CHILD_WAKEUP_GRACE_S = 6.0
HEARTBEAT_INTERVAL_S = 15.0

APP_DATA_DIR = Path(
    os.environ.get("ANTIGRAVITY_APP_DATA_DIR")
    or (Path.home() / ".gemini" / "antigravity")
)
DATA_DIR = Path(
    os.environ.get("ANTIGRAVITY_EXECUTABLE_DATA_DIR")
    or (APP_DATA_DIR / "sidecar_data" / "multica-bridge" / "data")
)
RUNTIME_FILE = DATA_DIR / "runtime.json"
LOG_FILE = DATA_DIR / "server.log"

DEFAULT_MODELS = [
    {"id": "default", "label": "Antigravity Desktop Default", "default": True},
    {"id": "pro", "label": "Antigravity Pro", "default": False},
    {"id": "flash", "label": "Antigravity Flash", "default": False},
    {"id": "flash_lite", "label": "Antigravity Flash Lite", "default": False},
    {"id": "gemini-4-neon-high", "label": "Gemini 4 Neon (High)", "default": False},
    {"id": "gemini-4-carbon-high", "label": "Gemini 4 Carbon (High)", "default": False},
    {"id": "gemini-4-hydrogen-medium", "label": "Gemini 4 Hydrogen (Medium)", "default": False},
]

_log_lock = threading.Lock()
_recent_logs: collections.deque[str] = collections.deque(maxlen=200)
_create_lock = threading.Lock()


def log(msg: str) -> None:
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    with _log_lock:
        _recent_logs.append(line)
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            with LOG_FILE.open("a", encoding="utf-8", errors="replace") as f:
                f.write(line + "\n")
        except OSError:
            pass


def atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _ls_base_url() -> str:
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    if not addr:
        raise RuntimeError("ANTIGRAVITY_LS_ADDRESS 未设置（请在 Antigravity Sidecar 中运行）")
    if addr.startswith("localhost:"):
        addr = "127.0.0.1:" + addr.split(":", 1)[1]
    return f"http://{addr}"


def call_conversation_service(method: str, body: dict[str, Any], timeout: float = 10.0) -> dict[str, Any]:
    url = f"{_ls_base_url()}/product.v1.ConversationService/{method}"
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "")
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            pass
        if e.code == 404:
            raise FileNotFoundError(f"{method} returned 404: {detail}") from e
        raise RuntimeError(f"{method} HTTP {e.code}: {detail}") from e


def _agentapi_cmd_prefix() -> list[str]:
    exe = os.environ.get("ANTIGRAVITY_AGENTAPI_EXE", "").strip()
    if exe and Path(exe).exists():
        return [exe, "agentapi"]
    return ["agentapi"]


def is_model_unavailable_error(err_text: str) -> bool:
    low = (err_text or "").lower()
    markers = (
        "no available model",
        "available model catalog",
        "model not found",
        "unknown model",
        "invalid model",
        "unsupported model",
        "unavailable",
    )
    return any(k in low for k in markers)


def normalize_model(model: Optional[str]) -> Optional[str]:
    if not model:
        return None
    m = model.strip()
    if not m or m.lower() in ("default", "auto", "desktop", "desktop-default"):
        return None
    return m


def make_conversation_title(
    prompt: str,
    cwd: str = "",
    explicit_title: Optional[str] = None,
) -> str:
    if explicit_title and explicit_title.strip():
        return explicit_title.strip()[:80]
    # Extract Multica issue key from cwd like ...\proj-2-24837cab69af\workdir
    if cwd:
        parts = [p for p in Path(cwd).parts if p]
        for seg in reversed(parts):
            m = re.match(r"^([a-zA-Z]{2,10}-\d+)-[0-9a-f]{8,}$", seg)
            if m:
                return f"[Multica] {m.group(1).upper()}"
    for raw_line in (prompt or "").splitlines():
        line = raw_line.strip().lstrip("#*- ").strip()
        if not line:
            continue
        if (
            line.startswith("[Multica")
            or line.startswith("Working Directory:")
            or line.startswith("You are running as a local coding agent")
        ):
            continue
        clean = re.sub(r"\s+", " ", line)
        return f"[Multica] {clean[:54]}"
    return "[Multica] Task"


def build_prompt_with_cwd(
    prompt: str,
    cwd: str,
    is_new: bool,
    multica_ctx: Optional[dict[str, str]] = None,
) -> str:
    cwd = (cwd or "").strip()
    ctx = multica_ctx or {}
    ws_id = (ctx.get("MULTICA_WORKSPACE_ID") or "").strip()
    task_env_ps1 = (ctx.get("TASK_ENV_PS1") or "").strip()

    header_lines: list[str] = []
    if is_new:
        header_lines.append("[Multica Workspace Context]")
        if cwd and cwd not in prompt:
            header_lines.append(f"Working Directory: {cwd}")
        if ws_id:
            header_lines.append(f"MULTICA_WORKSPACE_ID: {ws_id}")
        if task_env_ps1:
            header_lines.append(f"Task Env Script: {task_env_ps1}")
        tips: list[str] = []
        if cwd:
            tips.append(f"以 `{cwd}` 作为当前工作目录执行文件读写、Git 与终端命令")
        if task_env_ps1:
            tips.append(
                f"在 PowerShell 中调用任何 `multica` 命令前，务必在同一条命令开头先加载任务凭据：`. '{task_env_ps1}'; multica ...`（该脚本包含本任务的 `MULTICA_TOKEN` 与 `MULTICA_WORKSPACE_ID`，请勿打印其内容）"
            )
        elif ws_id:
            tips.append(
                f"执行 `multica` 命令时务必带上 `--workspace-id {ws_id}`"
            )
        if tips:
            header_lines.append("请" + "；".join(tips) + "。")
    else:
        if cwd and cwd not in prompt:
            header_lines.append(f"[Working Directory: {cwd}]")
        if task_env_ps1:
            header_lines.append(
                f"[Multica CLI Env: 执行 multica 命令前先在同一条 PowerShell 命令中运行 `. '{task_env_ps1}'`]"
            )
        elif ws_id:
            header_lines.append(f"[MULTICA_WORKSPACE_ID: {ws_id}]")

    if not header_lines:
        return prompt
    return "\n".join(header_lines) + "\n\n" + prompt


def run_agentapi_new_conversation(
    prompt: str,
    model: Optional[str] = None,
    title: Optional[str] = None,
) -> tuple[str, str]:
    """Create a new Desktop conversation and send the initial prompt."""
    prompt_uuids = {u.lower() for u in UUID_RE.findall(prompt or "")}

    with _create_lock:
        existing_ids: set[str] = set()
        try:
            listed = call_conversation_service("ListConversations", {"pageSize": 30})
            for c in listed.get("conversations", []):
                if c.get("id"):
                    existing_ids.add(c["id"].lower())
        except Exception:
            pass

        def _invoke(use_model: Optional[str]) -> subprocess.CompletedProcess[str]:
            cmd = _agentapi_cmd_prefix() + ["new-conversation"]
            if use_model:
                cmd.append(f"--model={use_model}")
            if title:
                cmd.append(f"--title={title}")
            cmd.extend(["--", prompt])
            return subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=45,
            )

        norm_model = normalize_model(model)
        proc = _invoke(norm_model)
        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
        if proc.returncode != 0 and norm_model and is_model_unavailable_error(combined):
            log(f"Model '{norm_model}' rejected by agentapi, falling back to Desktop default model")
            proc = _invoke(None)
            combined = (proc.stdout or "") + "\n" + (proc.stderr or "")

        if proc.returncode != 0:
            raise RuntimeError(
                f"agentapi new-conversation 失败 (rc={proc.returncode}): {combined.strip()[:500]}"
            )

        conv_id: Optional[str] = None
        # 1. Check UUIDs emitted by agentapi that did NOT come from the prompt text,
        #    and confirm via GetConversation so an issue UUID is never mistaken for conv_id.
        for raw_u in UUID_RE.findall(combined):
            cand = raw_u.lower()
            if cand in prompt_uuids or cand in existing_ids:
                continue
            info = get_conversation_info(cand)
            if info and info.get("id"):
                conv_id = str(info["id"]).lower()
                break

        # 2. Fallback: diff ListConversations against pre-creation snapshot.
        if not conv_id:
            project_id = os.environ.get("ANTIGRAVITY_PROJECT_ID", "")
            for _ in range(15):
                time.sleep(0.35)
                try:
                    req_body: dict[str, Any] = {"pageSize": 20}
                    if project_id:
                        req_body["projectId"] = project_id
                    listed = call_conversation_service("ListConversations", req_body)
                    for c in listed.get("conversations", []):
                        cid = (c.get("id") or "").strip().lower()
                        if cid and cid not in existing_ids:
                            conv_id = cid
                            break
                    if conv_id:
                        break
                except Exception:
                    pass

        if not conv_id:
            raise RuntimeError(
                f"agentapi new-conversation 成功但未能解析 conversation_id: {combined.strip()[:400]}"
            )

    # Best-effort tag so Multica conversations are easy to identify in Desktop UI.
    try:
        call_conversation_service(
            "UpdateConversation",
            {"conversationId": conv_id, "annotations": {"tags": ["multica"]}},
        )
    except Exception:
        pass

    return conv_id, combined.strip()


def run_agentapi_send_message(
    conv_id: str,
    prompt: str,
    model: Optional[str] = None,
) -> str:
    def _invoke(use_model: Optional[str]) -> subprocess.CompletedProcess[str]:
        cmd = _agentapi_cmd_prefix() + ["send-message", "--as-user"]
        if use_model:
            cmd.append(f"--model={use_model}")
        cmd.extend(["--", conv_id, prompt])
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
        )

    norm_model = normalize_model(model)
    proc = _invoke(norm_model)
    combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if proc.returncode != 0 and norm_model and is_model_unavailable_error(combined):
        log(f"Model '{norm_model}' rejected on send-message, retrying with Desktop default model")
        proc = _invoke(None)
        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")

    if proc.returncode != 0:
        raise RuntimeError(
            f"agentapi send-message 失败 (rc={proc.returncode}): {combined.strip()[:500]}"
        )
    return combined.strip()


def get_conversation_info(conv_id: str) -> Optional[dict[str, Any]]:
    try:
        return call_conversation_service("GetConversation", {"conversationId": conv_id})
    except Exception:
        return None


def has_running_child_conversations(conv_id: str) -> bool:
    try:
        res = call_conversation_service(
            "ListConversations",
            {"parentConversationId": conv_id, "pageSize": 50},
        )
        for c in res.get("conversations", []):
            rstate = ((c.get("state") or {}).get("runState") or "").strip()
            if rstate in ("RUN_STATE_RUNNING", "RUN_STATE_CANCELLING"):
                return True
    except Exception:
        pass
    return False


def pick_transcript_path(conv_id: str) -> Optional[Path]:
    logs_dir = APP_DATA_DIR / "brain" / conv_id / ".system_generated" / "logs"
    full_p = logs_dir / "transcript_full.jsonl"
    if full_p.exists():
        return full_p
    compact_p = logs_dir / "transcript.jsonl"
    if compact_p.exists():
        return compact_p
    return None


def count_transcript_lines(conv_id: str) -> int:
    p = pick_transcript_path(conv_id)
    if not p:
        return 0
    try:
        with p.open("r", encoding="utf-8", errors="replace") as f:
            return sum(1 for _ in f)
    except OSError:
        return 0


def read_transcript_entries_from(conv_id: str, start_line: int) -> tuple[list[dict[str, Any]], int]:
    """Read complete JSONL entries from `start_line` onward."""
    p = pick_transcript_path(conv_id)
    if not p:
        return [], start_line
    entries: list[dict[str, Any]] = []
    next_line = start_line
    try:
        with p.open("r", encoding="utf-8", errors="replace") as f:
            for idx, raw in enumerate(f):
                if idx < start_line:
                    continue
                stripped = raw.strip()
                if not stripped:
                    next_line = idx + 1
                    continue
                try:
                    entry = json.loads(stripped)
                except json.JSONDecodeError:
                    # Possibly a partially-flushed line at EOF; retry on next poll.
                    break
                entries.append(entry)
                next_line = idx + 1
    except OSError:
        pass
    return entries, next_line


def make_usage_dict(
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int,
    thinking_tokens: int = 0,
) -> dict[str, int]:
    total = input_tokens + output_tokens
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "thinking_tokens": thinking_tokens,
        "cache_read_tokens": cache_read_tokens,
        "total_tokens": total,
    }


def make_handler(auth_token: str) -> type[BaseHTTPRequestHandler]:
    class BridgeHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            # Keep stdout/log concise; log meaningful request lines explicitly.
            pass

        def _check_auth(self) -> bool:
            header = self.headers.get("Authorization", "")
            if header == f"Bearer {auth_token}":
                return True
            self._send_json({"error": "unauthorized"}, status=401)
            return False

        def _send_json(self, obj: dict[str, Any], status: int = 200) -> None:
            raw = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            raw = self.rfile.read(length).decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}

        def _write_ndjson_event(self, event_obj: dict[str, Any]) -> None:
            line = (json.dumps(event_obj, ensure_ascii=False) + "\n").encode("utf-8")
            self.wfile.write(line)
            self.wfile.flush()

        def do_GET(self) -> None:
            path = urlparse(self.path).path
            if path == "/healthz":
                ls_ok = bool(os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip())
                self._send_json(
                    {
                        "ok": True,
                        "version": VERSION,
                        "pid": os.getpid(),
                        "ls_ready": ls_ok,
                    }
                )
                return
            if not self._check_auth():
                return
            if path == "/v1/models":
                self._send_json({"models": DEFAULT_MODELS})
                return
            if path == "/v1/logs":
                with _log_lock:
                    logs_copy = list(_recent_logs)
                self._send_json({"logs": logs_copy})
                return
            self._send_json({"error": "not found"}, status=404)

        def do_POST(self) -> None:
            if not self._check_auth():
                return
            path = urlparse(self.path).path
            if path != "/v1/run":
                self._send_json({"error": "not found"}, status=404)
                return

            try:
                body = self._read_json()
            except Exception as e:
                self._send_json({"error": f"invalid json: {e}"}, status=400)
                return

            prompt = str(body.get("prompt") or "")
            if not prompt.strip():
                self._send_json({"error": "prompt is required"}, status=400)
                return

            req_conv_id = str(body.get("conversation_id") or "").strip()
            cwd = str(body.get("cwd") or "").strip()
            model = str(body.get("model") or "").strip()
            explicit_title = str(body.get("title") or "").strip()
            timeout_s = float(body.get("timeout_seconds") or 0.0)
            raw_mctx = body.get("multica_context")
            multica_ctx: dict[str, str] = (
                {str(k): str(v) for k, v in raw_mctx.items() if v}
                if isinstance(raw_mctx, dict)
                else {}
            )

            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()

            started = time.monotonic()
            conv_id = ""
            try:
                resumed = False
                start_line = 0
                if req_conv_id:
                    info = get_conversation_info(req_conv_id)
                    if info and info.get("id"):
                        conv_id = req_conv_id
                        resumed = True
                        start_line = count_transcript_lines(conv_id)
                        full_prompt = build_prompt_with_cwd(
                            prompt, cwd, is_new=False, multica_ctx=multica_ctx
                        )
                        log(f"Resuming conversation {conv_id[:8]} (start_line={start_line}, model={model or 'default'})")
                        run_agentapi_send_message(conv_id, full_prompt, model=model or None)
                    else:
                        log(f"Requested conversation {req_conv_id} not found; creating new conversation")

                if not resumed:
                    full_prompt = build_prompt_with_cwd(
                        prompt, cwd, is_new=True, multica_ctx=multica_ctx
                    )
                    title = make_conversation_title(
                        prompt, cwd=cwd, explicit_title=explicit_title or None
                    )
                    log(f"Creating conversation '{title}' (cwd={cwd or '-'}, model={model or 'default'})")
                    conv_id, _ = run_agentapi_new_conversation(
                        full_prompt,
                        model=model or None,
                        title=title,
                    )
                    start_line = 0
                    log(f"Created conversation {conv_id}")

                # 1. Emit init event
                init_payload: dict[str, Any] = {
                    "cwd": cwd or os.getcwd(),
                    "permission_mode": "always-proceed",
                    "tools": [
                        "run_command",
                        "read_file",
                        "edit_file",
                        "write_file",
                        "search_web",
                        "invoke_subagent",
                    ],
                }
                if normalize_model(model):
                    init_payload["model"] = normalize_model(model)
                self._write_ndjson_event(
                    {
                        "event": "init",
                        "conversation_id": conv_id,
                        "init": init_payload,
                    }
                )

                # 2. Stream transcript updates until Desktop conversation finishes
                cursor = start_line
                saw_running = False
                saw_child_running = False
                saw_system_wakeup = False
                saw_reply_after_system = False
                child_idle_since: Optional[float] = None
                idle_streak = 0

                emitted_step_seq = 0
                last_reply = ""
                last_error = ""
                detected_model = normalize_model(model) or ""

                tot_in = 0
                tot_out = 0
                tot_cache_read = 0

                while True:
                    elapsed = time.monotonic() - started
                    if timeout_s > 0 and elapsed >= timeout_s:
                        log(f"Conversation {conv_id[:8]} timed out after {elapsed:.1f}s")
                        self._write_ndjson_event(
                            {
                                "event": "result",
                                "conversation_id": conv_id,
                                "result": {
                                    "conversation_id": conv_id,
                                    "status": "ERROR",
                                    "response": last_reply,
                                    "error": f"Timed out after {int(timeout_s)}s waiting for Antigravity Desktop response",
                                    "duration_seconds": round(elapsed, 2),
                                    "num_turns": 1,
                                    "usage": make_usage_dict(tot_in, tot_out, tot_cache_read),
                                },
                            }
                        )
                        return

                    # Drain new transcript entries incrementally
                    new_entries, cursor = read_transcript_entries_from(conv_id, cursor)
                    for entry in new_entries:
                        etype = entry.get("type", "")
                        if etype == "USER_INPUT":
                            last_reply = ""
                            last_error = ""
                            saw_system_wakeup = False
                            saw_reply_after_system = False
                            self._write_ndjson_event(
                                {
                                    "event": "step_update",
                                    "conversation_id": conv_id,
                                    "step_update": {
                                        "conversation_id": conv_id,
                                        "step_index": emitted_step_seq,
                                        "state": "DONE",
                                        "step_type": "user_input",
                                    },
                                }
                            )
                            emitted_step_seq += 1

                        elif etype == "SYSTEM_MESSAGE":
                            saw_system_wakeup = True

                        elif etype == "PLANNER_RESPONSE":
                            if entry.get("model"):
                                detected_model = str(entry["model"])
                            step_in = int(entry.get("input_tokens") or 0)
                            step_out = int(entry.get("output_tokens") or 0)
                            step_cache = int(entry.get("cache_read_tokens") or 0)
                            tot_in += step_in
                            tot_out += step_out
                            tot_cache_read += step_cache

                            # Emit tool calls so Multica live UI shows tool progress
                            for tc in entry.get("tool_calls") or []:
                                if not isinstance(tc, dict):
                                    continue
                                tname = str(tc.get("name") or "tool")
                                targs = tc.get("args")
                                if not isinstance(targs, dict):
                                    targs = {"raw": targs} if targs is not None else {}
                                self._write_ndjson_event(
                                    {
                                        "event": "step_update",
                                        "conversation_id": conv_id,
                                        "step_update": {
                                            "conversation_id": conv_id,
                                            "step_index": emitted_step_seq,
                                            "state": "DONE",
                                            "step_type": "tool",
                                            "tool_name": tname,
                                            "tool_info": {
                                                "name": tname,
                                                "parameters": targs,
                                            },
                                        },
                                    }
                                )
                                emitted_step_seq += 1

                            content = entry.get("content")
                            if entry.get("status") == "DONE" and isinstance(content, str) and content.strip():
                                last_reply = content.strip()
                                if saw_system_wakeup:
                                    saw_reply_after_system = True
                                self._write_ndjson_event(
                                    {
                                        "event": "step_update",
                                        "conversation_id": conv_id,
                                        "step_update": {
                                            "conversation_id": conv_id,
                                            "step_index": emitted_step_seq,
                                            "state": "DONE",
                                            "step_type": "agent_response",
                                            "text_delta": last_reply,
                                            "usage": make_usage_dict(step_in, step_out, step_cache),
                                        },
                                    }
                                )
                                emitted_step_seq += 1

                        elif etype == "ERROR_MESSAGE":
                            err = entry.get("error") or entry.get("content") or entry.get("error_code")
                            if err:
                                last_error = str(err)

                    # Check runState and active child subagents
                    info = get_conversation_info(conv_id)
                    run_state = ((info or {}).get("state") or {}).get("runState", "")
                    child_running = has_running_child_conversations(conv_id)

                    if child_running:
                        saw_child_running = True
                        child_idle_since = None

                    if run_state == "RUN_STATE_RUNNING":
                        saw_running = True
                        idle_streak = 0
                        if saw_child_running and not child_running:
                            saw_child_running = False
                            child_idle_since = None
                    elif run_state == "RUN_STATE_IDLE" and not child_running:
                        idle_streak += 1

                    # Completion check
                    if run_state == "RUN_STATE_IDLE" and not child_running:
                        if saw_child_running and not saw_reply_after_system:
                            if child_idle_since is None:
                                child_idle_since = time.monotonic()
                            if time.monotonic() - child_idle_since < CHILD_WAKEUP_GRACE_S:
                                time.sleep(POLL_INTERVAL_S)
                                continue

                        # Do one final transcript drain right before emitting terminal result
                        if last_reply or (saw_running and idle_streak >= 2) or (last_error and idle_streak >= 3) or (not saw_running and elapsed > 20.0):
                            extra_entries, cursor = read_transcript_entries_from(conv_id, cursor)
                            for entry in extra_entries:
                                if entry.get("type") == "PLANNER_RESPONSE" and entry.get("status") == "DONE":
                                    c = entry.get("content")
                                    if isinstance(c, str) and c.strip():
                                        last_reply = c.strip()
                                        tot_in += int(entry.get("input_tokens") or 0)
                                        tot_out += int(entry.get("output_tokens") or 0)
                                        tot_cache_read += int(entry.get("cache_read_tokens") or 0)
                                elif entry.get("type") == "ERROR_MESSAGE":
                                    err = entry.get("error") or entry.get("content") or entry.get("error_code")
                                    if err:
                                        last_error = str(err)

                            dur = round(time.monotonic() - started, 2)
                            usage = make_usage_dict(tot_in, tot_out, tot_cache_read)
                            if last_reply:
                                log(f"Conversation {conv_id[:8]} completed in {dur}s (model={detected_model or 'default'}, reply={len(last_reply)} chars)")
                                self._write_ndjson_event(
                                    {
                                        "event": "result",
                                        "conversation_id": conv_id,
                                        "result": {
                                            "conversation_id": conv_id,
                                            "status": "SUCCESS",
                                            "response": last_reply,
                                            "duration_seconds": dur,
                                            "num_turns": 1,
                                            "usage": usage,
                                        },
                                    }
                                )
                                return
                            if last_error:
                                log(f"Conversation {conv_id[:8]} failed in {dur}s: {last_error[:200]}")
                                self._write_ndjson_event(
                                    {
                                        "event": "result",
                                        "conversation_id": conv_id,
                                        "result": {
                                            "conversation_id": conv_id,
                                            "status": "ERROR",
                                            "response": "",
                                            "error": last_error,
                                            "duration_seconds": dur,
                                            "num_turns": 1,
                                            "usage": usage,
                                        },
                                    }
                                )
                                return
                            log(f"Conversation {conv_id[:8]} finished with empty reply in {dur}s")
                            self._write_ndjson_event(
                                {
                                    "event": "result",
                                    "conversation_id": conv_id,
                                    "result": {
                                        "conversation_id": conv_id,
                                        "status": "SUCCESS",
                                        "response": "(Antigravity 桌面端已完成执行，无文本输出)",
                                        "duration_seconds": dur,
                                        "num_turns": 1,
                                        "usage": usage,
                                    },
                                }
                            )
                            return

                    time.sleep(POLL_INTERVAL_S)

            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                log(f"Client disconnected while streaming conversation {conv_id[:8] if conv_id else '?'}")
            except Exception as e:
                dur = round(time.monotonic() - started, 2)
                log(f"Error handling /v1/run: {e}")
                try:
                    self._write_ndjson_event(
                        {
                            "event": "result",
                            "conversation_id": conv_id,
                            "result": {
                                "conversation_id": conv_id,
                                "status": "ERROR",
                                "response": "",
                                "error": str(e),
                                "duration_seconds": dur,
                                "num_turns": 1,
                            },
                        }
                    )
                except Exception:
                    pass

    return BridgeHandler


def main() -> int:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    auth_token = secrets.token_hex(24)
    desired_port = int(os.environ.get("MULTICA_BRIDGE_PORT", "0") or "0")

    server = ThreadingHTTPServer(("127.0.0.1", desired_port), make_handler(auth_token))
    server.daemon_threads = True
    actual_port = server.server_address[1]

    runtime_info = {
        "host": "127.0.0.1",
        "port": actual_port,
        "token": auth_token,
        "pid": os.getpid(),
        "version": VERSION,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "ls_address": os.environ.get("ANTIGRAVITY_LS_ADDRESS", ""),
    }
    atomic_write_json(RUNTIME_FILE, runtime_info)
    log(
        f"Multica Desktop Bridge v{VERSION} listening at http://127.0.0.1:{actual_port} "
        f"(pid={os.getpid()}, ls_ready={bool(runtime_info['ls_address'])})"
    )

    def _shutdown(signum: int, _frame: Any) -> None:
        log(f"Received signal {signum}, shutting down...")
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()
        try:
            if RUNTIME_FILE.exists():
                cur = json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))
                if cur.get("pid") == os.getpid():
                    RUNTIME_FILE.unlink()
        except Exception:
            pass
        log("Multica Desktop Bridge stopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
