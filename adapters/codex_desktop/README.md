# Codex Desktop on macOS (experimental)

This adapter speaks the Multica Codex runtime's app-server stdio protocol
directly. The desktop owns execution and approval prompts. The adapter uses
short-lived app-server clients for thread metadata and queue submission.
It checks the desktop writer lock, matches the submitted client ID and reads
only the matching turn's assistant messages from the local rollout for relay.
Other desktop turns can share context but are not independently forwarded.

## Setup

Use Python 3.9+, a signed-in, running desktop app, a separate Codex CLI for
fallback and a trusted private Multica agent. This targets the macOS ChatGPT
bundle with CodexCLI, native thread queues, codex://threads links and writer
locks. These interfaces are version-sensitive. Other builds are unverified.

From the checkout, set PROJECT to the absolute project directory containing
the daemon-managed task folders. Set WORKSPACE_ID and AGENT_ID to the
corresponding UUIDs. Run as your desktop user.

```sh
python3 adapters/codex_desktop/install.py --root "$PROJECT" \
  --workspace "$WORKSPACE_ID" --agent "$AGENT_ID" --codex "$(command -v codex)"
```

Set the executable path of a dedicated Multica runtime (protocol family
`codex`) to the printed launcher. The installer stores one configuration in
`~/.local/share/multica-codex`. Reinstalling replaces that configuration.
Use --app and --binary together for a different bundle layout.
The original CLI handles calls outside the configured project, unmatched
managed task markers and other CLI commands. To disable, restore the original
runtime path. Keep the local state if you need the thread bindings.

## Permissions and limits

Only connect trusted tasks. They run with the desktop's tools, permissions
and access to project files. Multica environment variables are stripped from
desktop control clients. Never include credentials in task text.
By default, the desktop has no issue CLI access through this adapter.

Optionally pass `--issue-cli "$(command -v multica)"` at installation.
For a daemon-issued task credential the bridge offers a local Unix socket
and a temporary invocation handle in the queued instructions. The handle
is visible in local history and to processes with access to the command.
Treat it as sensitive during the turn. The bridge accepts requests after
matching the queued turn and closes the socket on exit. The CLI operates
only on the current issue. Supported actions are get, recent comments,
comment/reply and status (in_progress, in_review, blocked or done).
The CLI retains the task environment. Failed writes are not retried.
Desktop sandbox rules may require approval for socket access.

Opening a task can switch the active tab. Cancel running work in the desktop.
A daemon interrupt may only stop relay after dispatch. Relay times out after
one hour. Model selection, tool event streaming, shared HTTP DesktopBackend
endpoints and importing old unbound CLI sessions are outside this preview.

## Validation

Run `python3 -m unittest discover -s tests -v` on macOS or Linux.
The [sanitized live run](VALIDATION.md) records desktop dispatch, two
follow-ups, issue writes and socket expiry.

## Compatibility notes

The launcher accepts a single explicit stdio listener after app-server,
including the equals form and intervening flags. Other transports use the
original CLI. The adapter waits up to ten seconds for a new rollout before
submission. Resume is scoped to workspace, agent, resolved root and issue
or chat. In the absence of a chat ID the managed directory must remain
stable. Start a fresh thread for unscoped bindings from older previews.

The pinned CLI must enforce daemon task authentication. When no explicit
task token exists, the adapter also requires matching daemon task metadata.
Metadata is only a routing check. CLI calls use a fresh HOME and XDG config
directory to keep personal default logins out of the fallback path.

## Optional communication preview

Communication features are off by default. Use a private JSON file outside
the checkout. Pass its path with `--communications` when running the installer.
Omit either section to leave that feature off. Reinstall without this flag to
disable both for future turns. Do not add credentials to the policy.

```json
{
  "dialog": {
    "server": "https://multica.example.org",
    "session": "REPLACE_WITH_EXISTING_DM_UUID",
    "owner": "REPLACE_WITH_CREATOR_UUID"
  },
  "vanish": {
    "enabled": true,
    "queries": false,
    "recipients": ["person@example.org"],
    "groups": [],
    "attachments": "/absolute/path/to/dedicated-export-directory"
  }
}
```

### Ordinary desktop user to an existing agent DM

This client checks the configured HTTPS origin against the signed-in user's
local Multica configuration. It verifies the active DM, workspace, agent,
creator and invocation permission before a network submission. Redirects
are disabled. Run from an ordinary terminal or an unbound desktop thread.
Managed environments and known bound thread IDs are rejected. These are
guardrails for a trusted local account, not process isolation.

```sh
client="$HOME/.local/share/multica-codex/dialog.py"
python3 -I "$client" dm-check
printf '%s' 'Example question' | python3 -I "$client" dm-send
# Only after reviewing the preview and authorizing delivery:
printf '%s' 'Example question' | python3 -I "$client" dm-send --submit
python3 -I "$client" dm-result "$TASK_UUID"
```

Preview is local. Submission can trigger real work in the configured DM.
It does not create an issue. Identical text to that session is deduplicated
in dialog.sqlite across runs. An ambiguous result blocks repeat submission.
Result lookup searches the latest 100 messages.

### Task-scoped Vanish

This requires --issue-cli and a Multica build with the custom
`vanishagentbot` command. Stock upstream CLI installations may lack it.
Run `multica vanishagentbot send --help` and check for JSON receipts before
enabling delivery. Authentication requires an explicit task token or the
daemon-managed context matching the current issue or chat. The CLI runs
with a temporary empty home and configuration directory. The task bridge
adds a temporary command prefix to the desktop turn. Supported suffixes:

- `vanish info`, `vanish groups`, `vanish members --group-id ID` if queries
  are enabled. Listing groups can expose all groups visible to this binding.
- `vanish send TEXT --receiver-email ADDRESS` or `vanish send-file NAME --group-id ID`.
  Either operation accepts one allowlisted email or group. A send is a real
  side effect. Use only trusted agents and explicitly authorized destinations.
  Text and destinations can appear in local command history.
- Files must be single names inside a dedicated export directory. The bridge
  rejects hidden files, symlinks, hard links and files over 20 MiB, and sends
  a temporary snapshot. Only put approved non-sensitive exports there.

The socket caps UTF-8 JSON at 128 KiB. Text is limited to 16,000 characters.
An export directory alias is resolved before opening the directory. Use a
trusted directory and protect all parent directories from untrusted changes.

The local reservation includes task, operation, destination and content digest.
When the daemon supplies no task ID in managed mode, the issue or chat scope
is used instead. Identical sends remain blocked across turns in that scope.
Timeouts remain unconfirmed. Inspect receipts before taking further action.
A distinct task ID can send the same content again. A valid JSON receipt must
contain message_id or a nonempty message_ids array. Never assume delivery
from a successful exit code alone. See [validation details](VALIDATION.md).
