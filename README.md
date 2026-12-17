# Postiz for Wormation

This standalone integration is in development. There is no installable release yet.

`postiz.schedule` schedules one text post per invocation. Use the protocol
0.3.0 host (server and workers v0.28.0 or later with activation complete)
and SDK 0.2.0 from crates.io. Run `cargo test
--locked` and `sh build.sh` with `wasm32-unknown-unknown` and `wasm-tools`.

Approve the exact destination and Postiz credential type. Save your API key
and `https://api.postiz.com/public/v1` (or your approved instance's public API
base URL) in Credentials. Select the connection and a fixed integration ID.
Match the node's API base URL to that credential. For private HTTPS instances,
approve the exact authority including any non-default port and ask the
installation administrator to allow the destination network for this tenant.
Pass one item with `text` and `scheduledAt` including a UTC offset. The host
supplies authentication and the current time. Provider settings must be a JSON
object. The account lookup determines the provider.

Keep the Approval node upstream. Automatic retries are disabled. If a reply
is lost, check the Postiz calendar before resubmitting.

For local parity checks build the debug server, then run
`python3 crates/plugin-host/fixtures/mock_worker.py` in the core checkout.
Run `python3 parity.py` here after building the guest. The fixture uses
disposable PostgreSQL and routes both implementations to the same loopback
mock. No live post is scheduled.

Import `smoke.json` with the matching release enabled. Bind a test credential,
replace the reviewer address and channel ID, and supply one item with `text`
and a future `scheduledAt`. Rejection skips scheduling. Approval schedules
a real post when connected to a live account.

For release verification, use `python3 parity.py --bundle PATH --migration
--marketplace` with the matching core replacement catalog. This compares
the downloaded bundle to the Marketplace preview, then exercises draft
replacement and rollback in the disposable tenant.

Releases use the [Wormation release action](https://github.com/wormation/plugin-release-action) on version tags matching the package manifest.
