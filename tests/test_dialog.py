import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from adapters.codex_desktop import dialog


class DialogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        for ctx in (patch.object(dialog, "STATE", self.root), patch.object(Path, "home", return_value=self.root),
                    patch.dict(os.environ, {}, clear=True), patch.object(dialog.request, "build_opener")):
            self.opener = ctx.start()
            self.addCleanup(ctx.stop)
        self.session = str(uuid4())
        self.agent = str(uuid4())
        self.config = dict(workspace=str(uuid4()), agent=self.agent, dialog=dict(
            session=self.session, owner=str(uuid4()), server="https://example.invalid"))
        (self.root / "config.json").write_text(json.dumps(self.config))
        (self.root / ".multica").mkdir()
        (self.root / ".multica/config.json").write_text(json.dumps(
            dict(server_url="https://example.invalid", token="test-login")))

    def test_user_only(self):
        dialog.require_user()
        with patch.dict(os.environ, CODEX_THREAD_ID=""):
            dialog.require_user()
        with patch.dict(os.environ, MULTICA_TASK_ID="managed"), self.assertRaises(SystemExit):
            dialog.require_user()
        db = sqlite3.connect(self.root / "threads.sqlite")
        db.execute("CREATE TABLE bindings(thread TEXT PRIMARY KEY)")
        db.execute("INSERT INTO bindings VALUES (?)", (self.session,))
        db.commit()
        db.close()
        with patch.dict(os.environ, CODEX_THREAD_ID=self.session), self.assertRaises(SystemExit):
            dialog.require_user()
        with patch.dict(os.environ, CODEX_THREAD_ID=str(uuid4())):
            dialog.require_user()

    def test_identity_and_server(self):
        client = dialog.Dialog()
        self.assertIsInstance(self.opener.call_args.args[0], dialog.NoRedirect)
        self.assertIsNone(dialog.NoRedirect().redirect_request())
        with patch.object(client, "api", return_value=client.identity):
            client.check()
        for key in client.identity:
            with patch.object(client, "api", return_value={**client.identity, key: None}):
                with self.assertRaises(SystemExit):
                    client.check()
        for url in ("http://example.invalid", "https://other.invalid", "https://example.invalid@other.invalid"):
            self.config["dialog"]["server"] = url
            (self.root / "config.json").write_text(json.dumps(self.config))
            with self.assertRaises(SystemExit):
                dialog.Dialog()

    def test_preview(self):
        with patch.object(sys, "argv", ["dialog", "dm-send"]), patch.object(sys, "stdin", io.StringIO("hello")), \
                patch.object(sys, "stdout", io.StringIO()) as out:
            dialog.main()
            self.assertEqual(json.loads(out.getvalue()), {"preview_only": "hello"})
        self.opener.assert_not_called()

    def test_deduplicate(self):
        client = dialog.Dialog()
        response = dict(message_id=str(uuid4()), task_id=str(uuid4()))
        with patch.object(client, "api", return_value=response) as api:
            receipt = client.submit("hello")
            self.assertEqual(receipt["task_id"], response["task_id"])
            self.assertEqual(client.submit("hello"), dict(receipt, duplicate=True))
            api.assert_called_once_with("/messages", {"content": "hello"})
        with patch.object(client, "api", side_effect=TimeoutError) as api:
            for _ in range(2):
                with self.assertRaises(SystemExit):
                    client.submit("timeout")
            api.assert_called_once()

    def test_result(self):
        client = dialog.Dialog()
        task = str(uuid4())
        msg = dict(chat_session_id=self.session, task_id=task, speaker_agent_id=self.agent,
                   role="assistant", content="answer")
        rows = [msg] + [{**msg, key: "wrong"} for key in msg if key != "content"]
        with patch.object(client, "api", return_value={"messages": rows}):
            self.assertEqual(client.result(task)["replies"], ["answer"])
