import threading
import io
import json
import os
import socket
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

# Skip before importing the macOS adapter, which depends on pwd.
if os.name != "posix" or not hasattr(socket, "AF_UNIX"):
    raise unittest.SkipTest("Codex desktop tests need POSIX and Unix sockets")

from adapters.codex_desktop import adapter as a


class ProxyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, MULTICA_TOKEN="mat_test_only")
        env.start()
        self.addCleanup(env.stop)
        state = patch.object(a, "STATE", Path(tmp.name))
        state.start()
        self.addCleanup(state.stop)
        cli = patch.object(a, "ISSUE_CLI", "multica")
        cli.start()
        self.addCleanup(cli.stop)
        self.issue = str(uuid.uuid4())
        self.proxy = a.IssueProxy(self.issue)
        self.addCleanup(self.proxy.close)

    def send(self, args, body="", nonce=None):
        with a.socket.socket(a.socket.AF_UNIX) as c:
            c.connect(str(self.proxy.path))
            c.settimeout(5)
            worker = threading.Thread(target=self.proxy.serve, daemon=True)
            worker.start()
            c.sendall(json.dumps([nonce or self.proxy.nonce, args, body], ensure_ascii=False).encode())
            c.shutdown(a.socket.SHUT_WR)
            result = c.makefile("rb").read()
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive())
            return result

    @patch.object(a.subprocess, "run")
    def test_requests(self, run):
        run.return_value.returncode = 0
        run.return_value.stdout = b"test mat_test_only"
        self.assertNotIn("mat_test_only", str(self.proxy.instructions()))
        self.assertFalse(any(k.startswith("MULTICA_") for k in a.desktop_env()))
        for args in [["get"], ["comments"]]:
            self.assertEqual(self.send(args), b"OK test [redacted]")
            self.assertIn(self.issue, run.call_args.args[0])
        self.assertEqual(self.send(["status","done"]), b"OK OK")
        self.assertIn("--no-start", run.call_args.args[0])
        self.assertEqual(self.send(["comment",str(uuid.uuid4())],"--attachment"), b"OK OK")
        self.assertEqual(run.call_args.kwargs["input"], b"--attachment")
        self.assertNotIn("--attachment", run.call_args.args[0])
        self.proxy.close()
        with self.assertRaises(FileNotFoundError):
            self.send(["get"])

    @patch.object(a.subprocess, "run")
    def test_denied(self, run):
        for args in [["get",str(uuid.uuid4())],["status","cancelled"],["delete"],["comment","--help"]]:
            self.assertEqual(self.send(args,"x"), b"ERR invalid")
        self.assertEqual(self.send(["get"],nonce="bad"), b"ERR invalid")
        os.environ.pop("MULTICA_TOKEN")
        self.assertEqual(self.send(["get"]), b"ERR invalid")
        run.assert_not_called()


    @patch.object(a, "vanish_call", return_value=b"receipt")
    def test_vanish_routing(self, call):
        self.assertEqual(self.send(["vanish", "info"]), b"ERR invalid")
        call.assert_not_called()
        self.proxy.issue = None
        with patch.dict(a.VANISH, enabled=True):
            self.assertEqual(self.send(["get"]), b"ERR invalid")
            self.assertEqual(self.send(["vanish", "info"]), b"OK receipt")
            call.assert_called_once_with(["info"], None, None)


    @patch.object(a, "vanish_call", return_value=b"sent")
    def test_large_request(self, call):
        with patch.dict(a.VANISH, enabled=True):
            for char in ("\x01", "界", "😀"):
                args = ["vanish", "send", char * 16000, "--group-id", "test"]
                self.assertEqual(self.send(args), b"OK sent")
            with patch.object(a, "FRAME_LIMIT", 32):
                self.assertEqual(self.send(["vanish", "info"]), b"ERR size")
            call.side_effect = RuntimeError("sensitive detail")
            self.assertEqual(self.send(["vanish", "info"]), b"ERR unconfirmed")


class DesktopTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        settings = patch.multiple(a, STATE=root, ROOT=root, AGENT="agent", WORKSPACE="workspace")
        settings.start()
        self.addCleanup(settings.stop)
        self.issue = str(uuid.uuid4())

    def test_managed_chat(self):
        cwd = a.STATE/"task"/"workdir"
        ctx = cwd/".multica"/"daemon_task_context.json"
        ctx.parent.mkdir(parents=True)
        marker = cwd.parent/".managed_env.json"
        marker.write_text(json.dumps(dict(chat_session_id="chat", agent_id="agent",
            workspace_id="workspace", managed_by="multica-daemon-managed-env")))
        ctx.write_text(json.dumps(dict(chat_session_id="chat", agent_id="agent",
            managed_by="multica-daemon-task")))
        with patch.object(a.Path, "cwd", return_value=cwd), patch.dict(os.environ, {}, clear=True):
            self.assertTrue(a.task_context(None, "chat"))
            self.assertFalse(a.task_context(None, "other"))
            self.assertFalse(a.task_context(None, None))
            ctx.unlink()
            self.assertFalse(a.task_context(None, "chat"))

    def test_routing(self):
        root = a.STATE
        cwd = root/"task"/"workdir"
        cwd.mkdir(parents=True)
        marker = cwd.parent/".managed_env.json"
        with patch.multiple(a, ROOT=root, AGENT="agent", WORKSPACE="workspace"):
            self.assertFalse(a.target(cwd, {}))
            for key in ("issue_id", "chat_session_id"):
                marker.write_text(json.dumps({key: self.issue, "agent_id": "agent",
                    "workspace_id": "workspace", "managed_by": "multica-daemon-managed-env"}))
                self.assertTrue(a.target(cwd, {}))
                self.assertFalse(a.target(cwd, {"MULTICA_AGENT_ID":"other"}))
                self.assertFalse(a.target(cwd, {"MULTICA_WORKSPACE_ID":"other"}))

    def test_managed_context(self):
        cwd = a.STATE/"task"/"workdir"
        ctx = cwd/".multica"/"daemon_task_context.json"
        ctx.parent.mkdir(parents=True)
        marker = cwd.parent/".managed_env.json"
        marker.write_text(json.dumps(dict(issue_id=self.issue, agent_id="agent",
            workspace_id="workspace", managed_by="multica-daemon-managed-env")))
        ctx.write_text(json.dumps(dict(issue_id=self.issue, agent_id="agent",
            managed_by="multica-daemon-task")))
        with patch.object(a.Path, "cwd", return_value=cwd), patch.dict(os.environ, {}, clear=True):
            self.assertTrue(a.task_context(self.issue))
            self.assertFalse(a.task_context("other"))
            with patch.dict(os.environ, MULTICA_ISSUE_ID="other"):
                self.assertFalse(a.task_context(self.issue))
            with patch.dict(os.environ, MULTICA_TOKEN="personal"):
                self.assertFalse(a.task_context(self.issue))
            ctx.rename(ctx.with_suffix(".old"))
            ctx.symlink_to(ctx.with_suffix(".old"))
            self.assertFalse(a.task_context(self.issue))

    def test_stdio_server(self):
        for args in (["--listen", "stdio://"], ["--flag", "--listen=stdio://"]):
            self.assertTrue(a.is_stdio_server(["app-server", *args]))
        for args in ([], ["exec", "--listen", "stdio://"], ["app-server", "--listen"],
                     ["app-server", "--", "--listen", "stdio://"],
                     ["app-server", "--listen=ws://localhost"],
                     ["app-server", "--listen=stdio://", "--listen", "stdio://"]):
            self.assertFalse(a.is_stdio_server(args), args)

    def test_binding_scope(self):
        cwd = a.ROOT / "task" / "workdir"
        other = a.ROOT / "other" / "workdir"
        with patch.dict(os.environ, {"MULTICA_TASK_ID": "first"}, clear=True):
            scope = a.binding_scope({}, cwd)
            os.environ["MULTICA_TASK_ID"] = "second"
            self.assertEqual(scope, a.binding_scope({}, cwd))
            self.assertNotEqual(scope, a.binding_scope({}, other))
            identity = {"chat_session_id": "chat"}
            chat = a.binding_scope(identity, cwd)
            self.assertEqual(chat, a.binding_scope(identity, other))
            self.assertNotEqual(chat, a.binding_scope({"issue_id": "chat"}, cwd))
            with patch.object(a, "WORKSPACE", "other"):
                self.assertNotEqual(chat, a.binding_scope(identity, cwd))

    def test_delayed_rollout(self):
        path = a.ROOT / "rollout.jsonl"
        with patch.object(a.time, "sleep", side_effect=lambda _: path.write_bytes(b"ready")):
            with a.open_rollout(path, timeout=1) as stream:
                self.assertEqual(stream.read(), b"ready")
        path.unlink()
        with self.assertRaises(TimeoutError):
            a.open_rollout(path, timeout=0)

    @patch.object(a, "event")
    @patch.object(a, "answer")
    def test_relay_ignores_local_turn(self, answer, event):
        bridge = object.__new__(a.Bridge)
        bridge.tid = "thread"
        turn = {"id": "queued"}
        stream = io.BytesIO()
        for tid, kind, item in [
            ("remote", "item_completed", {"type": "UserMessage", "client_id": "queued"}),
            ("local", "item_completed", {"type": "AgentMessage", "id": "private"}),
            ("local", "task_complete", {}),
            ("remote", "item_completed", {"type": "AgentMessage", "id": "public"}),
            ("remote", "task_complete", {}),
        ]:
            payload = dict(turn_id=tid, type=kind, item=item)
            stream.write(json.dumps(dict(type="event_msg", payload=payload)).encode() + b"\n")
        stream.seek(0)
        bridge.follow(stream, "submission", turn)
        answer.assert_called_once_with("thread", "queued", {"type": "AgentMessage", "id": "public"})
        self.assertEqual(turn["status"], "completed")
