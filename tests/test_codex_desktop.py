import json
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch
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
            c.sendall(json.dumps([nonce or self.proxy.nonce, args, body]).encode())
            c.shutdown(a.socket.SHUT_WR)
            self.proxy.serve()
            return c.recv(65536)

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
            self.assertFalse(self.send(args,"x"))
        self.assertFalse(self.send(["get"],nonce="bad"))
        os.environ.pop("MULTICA_TOKEN")
        self.assertFalse(self.send(["get"]))
        run.assert_not_called()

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
