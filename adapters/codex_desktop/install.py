"""Create a dedicated Multica runtime executable without replacing codex."""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import sys
import uuid

if sys.platform != "darwin":
    sys.exit("This adapter requires macOS")
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--root", type=Path, required=True)
parser.add_argument("--workspace", type=uuid.UUID, required=True)
parser.add_argument("--agent", type=uuid.UUID, required=True)
parser.add_argument("--codex", type=Path, required=True, help="Original CLI for non-bridge calls")
parser.add_argument("--app", type=Path, default=Path("/Applications/ChatGPT.app"))
parser.add_argument("--binary", type=Path, help="Bundled app-server executable")
parser.add_argument("--issue-cli", type=Path, help="Enable issue proxy with this Multica executable")
args = parser.parse_args()
app = args.app.resolve()
binary = args.binary or app / "Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
if not args.root.is_dir() or not app.is_dir():
    parser.error("Project and desktop app directories must exist")
for path in (args.codex, binary, args.issue_cli):
    if path and not (path.is_file() and os.access(path, os.X_OK)):
        parser.error(f"Missing executable: {path}")
os.umask(0o077)
state = Path.home()/".local/share/multica-codex"
state.mkdir(parents=True, exist_ok=True)
launcher = state/"codex-desktop"
if args.codex.resolve() == launcher.resolve():
    parser.error("Choose the original CLI to avoid recursion")
config = dict(root=str(args.root.resolve()), workspace=str(args.workspace),
              agent=str(args.agent), app=str(app), binary=str(binary.resolve()),
              issue_cli=str(args.issue_cli.resolve()) if args.issue_cli else None)
(state/"config.json").write_text(json.dumps(config))
adapter = state/"adapter.py"
shutil.copyfile(Path(__file__).with_name("adapter.py"), adapter)
command = shlex.join([sys.executable, "-I", str(adapter), str(args.codex.absolute())])
launcher.write_text('#!/bin/sh\nexec ' + command + ' "$@"\n')
launcher.chmod(0o700)
print(launcher)
