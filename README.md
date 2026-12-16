# Postiz for Wormation

This standalone integration is in development. There is no installable release yet.

`postiz.schedule` schedules one text post per invocation. Use the protocol
0.3.0 host and SDK 0.2.0 candidate at `../../plugin-sdk`. Run `cargo test
--locked` and `sh build.sh` with `wasm32-unknown-unknown` and `wasm-tools`.

Approve the exact destination and Postiz credential type. Save your API key
and `https://api.postiz.com/public/v1` (or your approved instance's public API
base URL) in Credentials. Select the connection and a fixed integration ID.
Pass one item with `text` and `scheduledAt` including a UTC offset. The host
supplies authentication and the current time. Provider settings must be a JSON
object. The account lookup determines the provider.

Keep the Approval node upstream. Automatic retries are disabled. If a reply
is lost, check the Postiz calendar before resubmitting.

Releases use the [Wormation release action](https://github.com/wormation/plugin-release-action) on version tags matching the package manifest.
