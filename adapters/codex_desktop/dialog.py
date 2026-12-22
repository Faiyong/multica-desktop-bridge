"""User-side client for a single configured, existing Multica DM."""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from urllib import request
from uuid import UUID

STATE = Path(__file__).resolve().parent


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def require_user():
    if any(k.startswith("MULTICA_") and v for k, v in os.environ.items()):
        sys.exit("Run outside the managed Multica environment.")
    thread = os.getenv("CODEX_THREAD_ID")
    if thread is not None:
        uri = (STATE / "threads.sqlite").as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            if db.execute("SELECT 1 FROM bindings WHERE thread=?", (str(UUID(thread)),)).fetchone():
                sys.exit("Bound threads must use their active task bridge.")


class Dialog:
    def __init__(self):
        config = json.loads((STATE / "config.json").read_text())
        dm = config["dialog"]
        self.server = dm["server"].removesuffix("/")
        if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?", self.server):
            sys.exit("Configure a fixed HTTPS origin.")
        self.identity = dict(id=str(UUID(dm["session"])), workspace_id=str(UUID(config["workspace"])),
                             kind="dm", creator_id=str(UUID(dm["owner"])), agent_id=str(UUID(config["agent"])),
                             status="active", can_invoke=True)
        login = json.loads((Path.home() / ".multica/config.json").read_text())
        token = login["token"]
        if (login["server_url"].removesuffix("/") != self.server or not isinstance(token, str)
                or not token or token.startswith("mat_") or not token.isprintable()):
            sys.exit("Check your Multica user login and server.")
        self.headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json",
                        "X-Workspace-ID": self.identity["workspace_id"]}
        self.opener = request.build_opener(NoRedirect())

    def api(self, path="", payload=None):
        url = self.server + "/api/chat/sessions/" + self.identity["id"] + path
        data = json.dumps(payload).encode() if payload else None
        with self.opener.open(request.Request(url, data, self.headers), timeout=25) as response:
            return json.load(response)

    def check(self):
        info = self.api()
        if any(info.get(k) != v for k, v in self.identity.items()) or info["can_invoke"] is not True:
            sys.exit("Session identity or permission mismatch.")

    def submit(self, content):
        # Reserve before POST. An ambiguous failure must never trigger an automatic retry.
        key = hashlib.sha256(json.dumps([self.server, self.identity["id"], content]).encode()).hexdigest()
        with closing(sqlite3.connect(STATE / "dialog.sqlite")) as db:
            with db:
                db.execute("CREATE TABLE IF NOT EXISTS sent (digest TEXT PRIMARY KEY, receipt TEXT)")
                row = db.execute("SELECT receipt FROM sent WHERE digest=?", (key,)).fetchone()
                if row:
                    if not row[0]:
                        sys.exit("Submission pending or unknown. Inspect the existing DM before proceeding.")
                    return dict(json.loads(row[0]), duplicate=True)
                db.execute("INSERT INTO sent(digest) VALUES (?)", (key,))
            try:
                result = self.api("/messages", {"content": content})
                receipt = dict(task_id=str(UUID(result["task_id"])),
                               chat_message_id=str(UUID(result["message_id"])))
                with db:
                    db.execute("UPDATE sent SET receipt=? WHERE digest=?", (json.dumps(receipt), key))
                return receipt
            except Exception:
                sys.exit("Submission unconfirmed. Check the existing DM. Do not resend.")

    def result(self, task):
        messages = self.api("/messages/page?limit=100")["messages"]
        replies = [m["content"] for m in messages if m.get("chat_session_id") == self.identity["id"]
                   and m.get("task_id") == str(task) and m.get("role") == "assistant"
                   and m.get("speaker_agent_id") == self.identity["agent_id"] and m.get("content")]
        return dict(task_id=str(task), replies=replies)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="op", required=True)
    subs.add_parser("dm-check")
    subs.add_parser("dm-result").add_argument("task", type=UUID)
    subs.add_parser("dm-send", allow_abbrev=False).add_argument("--submit", action="store_true")
    args = parser.parse_args()
    require_user()
    if args.op == "dm-send":
        content = sys.stdin.read(16001)
        if not content.strip() or len(content) > 16000 or "\x00" in content:
            parser.error("Provide 1–16000 characters of plain text on stdin.")
        if not args.submit:
            print(json.dumps({"preview_only": content}, ensure_ascii=False))
            return
    dialog = Dialog()
    dialog.check()
    if args.op == "dm-check":
        print("Configured DM is available.")
    elif args.op == "dm-send":
        print(json.dumps(dialog.submit(content)))
    else:
        print(json.dumps(dialog.result(args.task), ensure_ascii=False))


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error):
        sys.exit("Check the local configuration, thread database, login and connection.")
