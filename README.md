# Postiz for Wormation

`postiz.schedule` schedules one text post per invocation. The published
[v0.1.0 package](https://github.com/wormation/plugin-postiz/releases/tag/v0.1.0)
uses SDK 0.2.0. This checkout builds **0.1.1** with the crates.io SDK pinned
to `=0.3.0` and `guest-v3`. Both use protocol 0.3.0 and require the server
and workers at v0.28.0 or later with protocol activation complete.

## Configure and approve a post

Approve the exact destination and Postiz credential type. Save your API key
and `https://api.postiz.com/public/v1` (or your approved instance's public API
base URL) in Credentials. Select the connection and a fixed integration ID.
Match the node's API base URL to that credential. For private HTTPS instances,
approve the exact authority including any non-default port and ask the
installation administrator to allow the destination network for this tenant.
Pass one item with `text` and `scheduledAt` including a UTC offset. The host
supplies authentication and the current time. Provider settings must be a JSON
object. The account lookup determines the provider.

Connect only the **approved** output of the upstream Approval node to Postiz.
Rejection skips both the account lookup and scheduling. Approval looks up the
account and sends one schedule request if the integration is enabled and the
date is in the future. Automatic retries are disabled. If the reply is lost
or does not identify exactly one matching post, check the Postiz calendar
before resubmitting.

The node returns one item on `main`. For example, an input timestamp of
`2099-12-13T12:00:00+02:00` produces a UTC timestamp:

```json
{"postId":"post-example","integrationId":"channel-a","status":"scheduled","scheduledAt":"2099-12-13T10:00:00.000Z"}
```

Use `{{ $json.postId }}` and `{{ $json.scheduledAt }}` directly in the next
node. `status` is the scheduling state. The lookup and HTTP metadata stay
internal. These expressions and item counts are unchanged from 0.1.0.

## Upgrade and rollback

Install, approve and enable 0.1.1 separately. Keep 0.1.0, its credentials
and grants available for pinned flows and queued runs. Review the upgrade
in a draft, select a connection approved for the new version and verify
the Approval branches and receipt before publishing. To roll back, restore
and publish the previous revision without replaying any scheduling runs.
The native replacement catalog still targets the released 0.1.0 artifact.

## Local checks

With `wasm32-unknown-unknown` and `wasm-tools` installed, run:

```sh
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
sh build.sh
wasm-tools component wit plugin.wasm
```

For local parity checks build the debug server, then run
`python3 crates/plugin-host/fixtures/mock_worker.py` in the core checkout.
Run `python3 -B parity.py` here after building the guest. The fixture uses
disposable PostgreSQL and routes the native and installed implementations
to the same loopback mock. It imports, saves and reopens the Approval draft,
then verifies rejection, approval and the downstream expressions. No live
post is scheduled.

The checked-in `smoke.json` pins the tested 0.1.1 component. Local builds
can have different digests; the default check substitutes local pins in memory.
Use `python3 -B parity.py --bundle PATH --export-smoke smoke.json` to refresh
the pins for a verified candidate, then `python3 -B parity.py --bundle PATH`
to check the exact file. Add `--previous PATH_TO_RELEASED_0.1.0` to exercise
a reviewed draft upgrade and rollback.

For manual import, enable the matching package, bind a test credential,
replace the reviewer address and channel ID, and supply one item with `text`
and a future `scheduledAt`. Rejection skips scheduling. Approval schedules
a real post when connected to a live account.

For a published bundle, `--marketplace` also compares the download to the
Marketplace preview. Use `--migration` only with the original 0.1.0 release
to check native replacement and rollback in the disposable tenant.

Releases use the [Wormation release action](https://github.com/wormation/plugin-release-action) on version tags matching the package manifest.
