# macOS desktop validation

Sanitized event log from one disposable issue on macOS. The configurable
installer was run with the issue CLI enabled. The local launcher delegated
only this issue to the generated executable. All identifiers, machine paths,
temporary handles and private task data are omitted.

| Step | Observation |
| --- | --- |
| Dispatch | Assigned the issue, moved backlog to todo. Daemon reported thread start. The desktop listed a visible Multica thread with the test title. |
| Initial failure | The explicit-token check missed a daemon-managed context. The first turn reported unavailable access. No proxy write occurred. |
| First follow-up | After supporting managed task metadata, daemon logged thread resume. The desktop ran get, comment and status. The API returned an agent reply DESKTOP-ONE under the member comment and status in_review. |
| Permission boundary | The operator authorized this test issue. Desktop commands ran under existing local permissions without an interactive prompt. No approval dialog is claimed. The CLI made the writes as the agent. |
| Second follow-up | Reinstalled with stricter metadata checks and an isolated CLI home. DESKTOP-TWO resumed the same desktop thread. The API returned DESKTOP-RESUMED as an agent reply under that comment and status done. |
| Expiry | After completion, connection attempts to both actual per-turn socket paths returned file not found. No command was sent. The test binding database contained one desktop thread. |

The local routing change was reverted after testing. Separate unit tests
cover unauthorized operations, nonce rejection, delayed rollout creation,
binding scope and filtering of unrelated desktop messages.

## Optional communication validation on macOS

An existing private agent DM invoked the configurable preview proxy for
one authorized self-delivery. The tested CLI build provided vanishagentbot.
The proxy used matching daemon-managed chat metadata without an explicit
task token in its environment. The destination allowlist contained only
the tester. The temporary route was removed after dispatch.

| Check | Observed result |
| --- | --- |
| Text | One confirmed direct message. |
| File | One confirmed plain-text attachment. The reported SHA-256 matched the preview. |
| Receipt format | Both CLI responses parsed as JSON. Each normalized receipt had status sent and one message ID. The IDs were distinct and matched the DM reply. |
| Duplicate guard | With the CLI transport mocked to forbid sending, both actual reservation files rejected a second exclusive create before the CLI ran. No second message or file was sent. |

The live run used the existing local DM entry point and the preview task
proxy. The standalone dialog.py submission path and group delivery were
tested with mocks only. These observations do not guarantee the output
format of other CLI builds. Missing IDs or invalid JSON remain unconfirmed.
