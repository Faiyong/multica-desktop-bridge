"""Unified Desktop Backend adapter contract for Multica Desktop Bridge.

This module defines the minimal, dependency-free Python contract shared by all
desktop backends (Antigravity Desktop today; Codex Desktop, Claude Desktop, or
other GUI agent apps via community adapters).

A backend adapter exposes (or backs) the loopback HTTP + NDJSON API consumed by
a protocol shim:
  - GET  /healthz   -> HealthStatus
  - GET  /v1/models -> {"models": [ModelInfo, ...]}
  - GET  /v1/logs   -> {"logs": [str, ...]}
  - POST /v1/run    -> NDJSON stream of BridgeEvent ("init", "step_update", "result")
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterator, Protocol, runtime_checkable


@dataclass(frozen=True)
class ModelInfo:
    """Model entry advertised by GET /v1/models."""

    id: str
    label: str
    default: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "label": self.label, "default": self.default}


@dataclass(frozen=True)
class HealthStatus:
    """Readiness payload returned by GET /healthz."""

    ok: bool
    backend: str
    version: str
    pid: int
    ready: bool
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": self.ok,
            "backend": self.backend,
            "version": self.version,
            "pid": self.pid,
            "ls_ready": self.ready,
            "ready": self.ready,
        }
        if self.details:
            payload["details"] = self.details
        return payload


@dataclass(frozen=True)
class ProjectInfo:
    """Local desktop project/workspace entry advertised by GET /v1/projects."""

    id: str
    name: str
    folders: list[str] = field(default_factory=list)
    is_sidecar: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "folders": list(self.folders),
            "is_sidecar": self.is_sidecar,
        }


@dataclass(frozen=True)
class RunRequest:
    """Normalized execution request accepted by POST /v1/run."""

    prompt: str
    conversation_id: str = ""
    cwd: str = ""
    project_id: str = ""
    cwd_mode: str = "daemon"
    model: str = ""
    title: str = ""
    timeout_seconds: float = 0.0
    multica_context: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, body: dict[str, Any]) -> "RunRequest":
        raw_ctx = body.get("multica_context")
        ctx = (
            {str(k): str(v) for k, v in raw_ctx.items() if v}
            if isinstance(raw_ctx, dict)
            else {}
        )
        mode = str(body.get("cwd_mode") or "daemon").strip().lower()
        return cls(
            prompt=str(body.get("prompt") or ""),
            conversation_id=str(body.get("conversation_id") or "").strip(),
            cwd=str(body.get("cwd") or "").strip(),
            project_id=str(body.get("project") or body.get("project_id") or "").strip(),
            cwd_mode=mode if mode in ("daemon", "project") else "daemon",
            model=str(body.get("model") or "").strip(),
            title=str(body.get("title") or "").strip(),
            timeout_seconds=float(body.get("timeout_seconds") or 0.0),
            multica_context=ctx,
        )


def make_init_event(
    conversation_id: str,
    cwd: str,
    tools: list[str],
    model: str = "",
    permission_mode: str = "always-proceed",
) -> dict[str, Any]:
    """Build the initial NDJSON event emitted when a desktop session starts."""
    init_payload: dict[str, Any] = {
        "cwd": cwd,
        "permission_mode": permission_mode,
        "tools": tools,
    }
    if model:
        init_payload["model"] = model
    return {
        "event": "init",
        "conversation_id": conversation_id,
        "init": init_payload,
    }


def make_step_event(
    conversation_id: str,
    step_index: int,
    step_type: str,
    *,
    state: str = "DONE",
    tool_name: str = "",
    tool_parameters: dict[str, Any] | None = None,
    text_delta: str = "",
    usage: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Build an incremental NDJSON step_update event."""
    step: dict[str, Any] = {
        "conversation_id": conversation_id,
        "step_index": step_index,
        "state": state,
        "step_type": step_type,
    }
    if tool_name:
        step["tool_name"] = tool_name
        step["tool_info"] = {
            "name": tool_name,
            "parameters": tool_parameters or {},
        }
    if text_delta:
        step["text_delta"] = text_delta
    if usage:
        step["usage"] = usage
    return {
        "event": "step_update",
        "conversation_id": conversation_id,
        "step_update": step,
    }


def make_result_event(
    conversation_id: str,
    status: str,
    response: str,
    duration_seconds: float,
    *,
    error: str = "",
    num_turns: int = 1,
    usage: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Build the terminal NDJSON result event."""
    result: dict[str, Any] = {
        "conversation_id": conversation_id,
        "status": status,
        "response": response,
        "duration_seconds": round(duration_seconds, 2),
        "num_turns": num_turns,
    }
    if error:
        result["error"] = error
    if usage:
        result["usage"] = usage
    return {
        "event": "result",
        "conversation_id": conversation_id,
        "result": result,
    }


@runtime_checkable
class DesktopBackend(Protocol):
    """Contract that every Desktop App bridge backend should satisfy."""

    name: str
    version: str

    def health(self) -> HealthStatus:
        """Report whether the desktop app IPC/session is ready."""
        ...

    def list_models(self) -> list[ModelInfo]:
        """Return models exposed by the desktop app."""
        ...

    def run(self, request: RunRequest) -> Iterator[dict[str, Any]]:
        """Create or resume a desktop session and yield NDJSON events.

        Implementations MUST emit:
          1. Exactly one `init` event with the resolved `conversation_id`.
          2. Zero or more `step_update` events while the turn executes.
          3. Exactly one terminal `result` event (`status`: "SUCCESS" | "ERROR").
        """
        ...
