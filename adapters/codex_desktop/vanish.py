"""Optional task-scoped Vanish operations. Never fall back to user credentials."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile


def _attachment(directory, name):
    if (not directory or not Path(directory).is_absolute() or name.startswith(".")
            or Path(name).name != name or "\\" in name
            or Path(name).suffix.lower() in {".env", ".key", ".pem", ".p12"}):
        raise ValueError("Use one filename in the configured export directory")
    # Pin both descriptors. Never pass a mutable source path to the CLI.
    root = os.open(Path(directory).resolve(strict=True), os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root)
    finally:
        os.close(root)
    limit = 20 * 1024 * 1024
    with os.fdopen(fd, "rb") as source:
        meta = os.fstat(fd)
        if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_size > limit:
            raise ValueError("Invalid attachment")
        data = source.read(limit + 1)
    if not data or len(data) > limit:
        raise ValueError("Invalid attachment size")
    return data


def _run(cli, args):
    with tempfile.TemporaryDirectory() as home:
        env = dict(os.environ, HOME=home, XDG_CONFIG_HOME=home)
        return subprocess.run([str(cli), "vanishagentbot", *args], capture_output=True,
                              timeout=90, stdin=subprocess.DEVNULL, env=env)


def _deliver(cli, args, receipt, token):
    # Reserve before the side effect. Crashes, timeouts and unconfirmed replies
    # leave a durable marker. No automatic retry or plaintext message storage.
    try:
        fd = os.open(receipt, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise FileExistsError("Already attempted. Verify the original receipt.") from None
    with os.fdopen(fd, "wb") as out:
        out.write(b'{"status":"unconfirmed"}\n')
        out.flush()
        os.fsync(out.fileno())
        result = _run(cli, args)
        if result.returncode:
            raise RuntimeError("Vanish delivery unconfirmed")
        try:
            reply = json.loads(result.stdout)
        except ValueError:
            raise RuntimeError("Unconfirmed receipt") from None
        if not isinstance(reply, dict):
            raise RuntimeError("Missing receipt")
        ids = reply.get("message_ids") or [reply.get("message_id")]
        if not isinstance(ids, list) or not ids or not all(
                type(i) in (int, str) and re.fullmatch(r"[a-zA-Z0-9:_-]{1,128}", str(i))
                and "mat_" not in str(i) and (not token or token not in str(i)) for i in ids):
            raise RuntimeError("Missing message ID")
        confirmed = json.dumps({"status": "sent", "message_ids": ids}).encode()
        out.write(confirmed + b"\n")
        return confirmed


def call(args, *, cli, state, policy, managed_scope=None):
    """Return filtered CLI bytes or raise. Caller supplies trusted local policy."""
    token = os.getenv("MULTICA_TOKEN", "")
    # Only the adapter supplies a scope after rechecking both daemon markers.
    task = os.getenv("MULTICA_TASK_ID") or managed_scope
    authorized = token.startswith("mat_") if token else bool(managed_scope)
    if (not isinstance(policy, dict) or policy.get("enabled") is not True
            or not cli or not Path(cli).is_absolute() or not authorized
            or not isinstance(args, list) or not args
            or not all(isinstance(v, str) and v and "\0" not in v for v in args)):
        raise ValueError("Missing task authorization or invalid command")
    op = args[0]
    query = args in (["info"], ["groups"]) or (
        len(args) == 3 and args[:2] == ["members", "--group-id"])
    if not query and (op not in ("send", "send-file") or len(args) != 4
                      or not task or args[1].startswith("-") or len(args[1]) > 16000):
        raise ValueError("Unsupported operation")
    if len(args) > 1:
        flag, target = args[-2:]
        if flag == "--receiver-email":
            allowed = policy.get("recipients")
            pattern = r"[\w.+%]+[\w.+%-]*@[\w.-]+"
        elif flag == "--group-id":
            allowed = policy.get("groups")
            pattern = r"[\w:][\w:.-]*"
        else:
            raise ValueError("Unexpected destination flag")
        if not isinstance(allowed, list) or target not in allowed or not re.fullmatch(pattern, target):
            raise ValueError("Unauthorized destination")
    if query:
        if policy.get("queries") is not True:
            raise ValueError("Queries disabled")
        result = _run(cli, args)
        if result.returncode:
            raise RuntimeError("Vanish query failed")
        return (result.stdout.replace(token.encode(), b"[redacted]") if token else result.stdout)[:64000]

    data = (_attachment(policy.get("attachments"), args[1])
            if op == "send-file" else args[1].encode())
    key = json.dumps([task, op, flag, target, hashlib.sha256(data).hexdigest()]).encode()
    receipt = Path(state) / ("vanish-" + hashlib.sha256(key).hexdigest() + ".jsonl")
    if op == "send":
        return _deliver(cli, args, receipt, token)
    with tempfile.TemporaryDirectory(dir=state) as tmp:
        copy = Path(tmp) / args[1]
        copy.write_bytes(data)
        return _deliver(cli, [op, str(copy), flag, target], receipt, token)
