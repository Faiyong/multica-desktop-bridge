import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


from adapters.codex_desktop import vanish


@unittest.skipUnless(os.name == "posix", "POSIX attachment handling")
class VanishTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.exports = self.root / "exports"
        self.exports.mkdir()
        self.policy = dict(enabled=True, groups=["group"], recipients=["a@example.org"],
                           queries=True, attachments=str(self.exports))
        env = patch.dict(os.environ, MULTICA_TOKEN="mat_dummy", MULTICA_TASK_ID="test")
        env.start()
        self.addCleanup(env.stop)
        mock = patch.object(vanish.subprocess, "run")
        self.run = mock.start()
        self.addCleanup(mock.stop)
        self.run.return_value.returncode = 0
        self.run.return_value.stdout = b'{"message_id":"123","extra":"mat_dummy"}'

    def call(self, *args):
        return vanish.call(list(args), cli="/multica", state=self.root, policy=self.policy)

    def test_disabled_and_invalid(self):
        for args in (["send", "body", "--receiver-email", "b@example.org"],
                     ["send", "body", "--group-id", "group", "--create-conv"],
                     ["send", "--help", "--group-id", "group"],
                     ["members", "--group-id", "other"], ["--help"]):
            with self.assertRaises(ValueError):
                self.call(*args)
        self.policy["queries"] = False
        with self.assertRaises(ValueError):
            self.call("groups")
        self.policy["enabled"] = False
        with self.assertRaises(ValueError):
            self.call("send", "body", "--group-id", "group")
        self.policy["enabled"] = True
        del os.environ["MULTICA_TOKEN"]
        with self.assertRaises(ValueError):
            self.call("info")
        self.run.assert_not_called()

    def test_queries(self):
        for args in (["info"], ["groups"], ["members", "--group-id", "group"]):
            self.assertNotIn(b"mat_dummy", self.call(*args))
            self.assertEqual(self.run.call_args.args[0], ["/multica", "vanishagentbot", *args])

    def test_send_once(self):
        args = ["send", "private text", "--receiver-email", "a@example.org"]
        self.assertEqual(json.loads(self.call(*args)), {"status":"sent", "message_ids":["123"]})
        with self.assertRaises(ValueError):
            self.call(*args)
        self.run.assert_called_once()
        self.assertNotIn("private text", next(self.root.glob("*.jsonl")).read_text())

    def test_timeout_blocks_retry(self):
        self.run.side_effect = subprocess.TimeoutExpired("mock", 90)
        args = ["send", "text", "--group-id", "group"]
        with self.assertRaises(subprocess.TimeoutExpired):
            self.call(*args)
        with self.assertRaises(ValueError):
            self.call(*args)
        self.run.assert_called_once()

    def test_file(self):
        data = self.exports / "report.txt"
        data.write_bytes(b"sample")
        (self.exports / "link").symlink_to(data)
        for name in ["link", "../report.txt", ".env", str(data), "file.pem"]:
            with self.assertRaises((OSError, ValueError)):
                self.call("send-file", name, "--group-id", "group")
        self.run.assert_not_called()
        self.call("send-file", "report.txt", "--group-id", "group")
        copy = Path(self.run.call_args.args[0][3])
        self.assertFalse(copy.exists())
        self.assertTrue(data.exists())
