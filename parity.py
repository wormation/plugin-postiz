"""Rehearse scheduling with the isolated Wormation integration fixture."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit


CLOUD = "https://api.postiz.com/public/v1"
SELF = "https://api.postiz.com:9443/team/api"
TOKEN = "fixture-postiz-sentinel"
ITEM = {"text": "Reviewed café", "scheduledAt": "2099-12-13T12:00:00+02:00"}


def compare(api, bundle, args):
    calls = []

    def respond(method, path, headers, raw):
        assert headers["Authorization"] == TOKEN
        assert headers["x-fixture-origin"] == origin
        calls.append((method, path, json.loads(raw) if raw else None))
        if method == "GET":
            assert path == urlsplit(base).path + "/integrations"
            if mode == "oversize":
                return 200, b"x" * 262145
            return 200, [{"id": "channel-a", "identifier": "mastodon", "disabled": mode == "disabled"}]
        assert method == "POST" and path == urlsplit(base).path + "/posts"
        assert calls[-1][2]["posts"][0]["settings"]["__type"] == "mastodon"
        if mode == "lost":
            return None, None
        return 200, [{"postId": "post-example", "integration": "channel-a"}]

    with api.tenant(respond) as call:
        plugin = api.install(call, bundle, "wormation/plugin-postiz" if args.marketplace else None)
        assert plugin["package"] == "postiz" and plugin["version"] == "0.1.0"
        kind, = plugin["kinds"]
        request, = plugin["credentialRequests"]
        recipe = request["id"]
        activation = dict(package="postiz", version=plugin["version"], enabled=True,
                          hosts=[urlsplit(url).netloc for url in (CLOUD, SELF)], approvedTypes=[recipe],
                          installation=plugin["installation"], acknowledgeUnsigned=True)
        call("PluginService/SetPluginActivation", **activation)
        for base in (CLOUD, SELF):
            origin = "https://" + urlsplit(base).netloc
            accounts = []
            for node, credential, fields in [
                ("integration.postiz", "httpHeader", {"origin": origin, "header": "Authorization", "value": TOKEN}),
                (kind, recipe, {"origin": base, "api_key": TOKEN}),
            ]:
                saved = call("CredentialService/CreateCredential", name=f"Fixture {node[:10]} {urlsplit(base).netloc}",
                             type=credential, fields=fields)["credential"]
                assert TOKEN not in json.dumps(saved)
                accounts.append((node, saved["id"]))
            config = dict(accountId="channel-a", settings={"__type": "incorrect", "visibility": "public"})
            if base != CLOUD:
                config["baseUrl"] = base
            if args.migration:
                calls.clear()
                api.migration(call, accounts, config, activation)
                assert not calls
            for mode, extra, items, count in [
                ("approved", {}, [ITEM], 2), ("rejected", {}, [ITEM], 0),
                ("unknown", {"accountId": "other"}, [ITEM], 1),
                ("disabled", {}, [ITEM], 1), ("oversize", {}, [ITEM], 1),
                ("past", {}, [dict(ITEM, scheduledAt="2000-01-01T00:00:00Z")], 0),
                ("multiple", {}, [ITEM, ITEM], 0),
                ("too long", {}, [dict(ITEM, text="é" * 8193)], 0),
                ("lost", {}, [ITEM], 2),
            ]:
                observed = []
                for node, account in accounts:
                    calls.clear()
                    result = api.run(call, node, dict(config | extra, credential=account), items,
                                     approval={"approved": True, "rejected": False}.get(mode))
                    assert TOKEN not in json.dumps(result)
                    assert len(calls) == count, (node, mode, result.get("error"), len(calls))
                    status = result.get("status")
                    expected = {"approved": "succeeded", "rejected": "skipped"}.get(mode, "failed")
                    assert status == expected, (node, mode, status, result.get("error"))
                    if mode == "lost":
                        assert "check the Postiz calendar" in result["error"]
                    observed.append((list(calls), status, json.loads(result.get("itemsJson") or "[]")))
                assert observed[0] == observed[1], (base, mode, "different requests or output")
                print(base, mode, count, "requests per implementation")
        print(kind, recipe, "bundle sha256:", hashlib.sha256(bundle.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wormation", type=Path, default=Path("../../wormation"))
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--migration", action="store_true")
    parser.add_argument("--marketplace", action="store_true")
    args = parser.parse_args()
    sys.path.insert(0, str(args.wormation.resolve() / "crates/plugin-host/fixtures"))
    import integration
    with tempfile.TemporaryDirectory() as tmp:
        bundle = args.bundle or Path(tmp) / "postiz.wormation-plugin"
        if not args.bundle:
            subprocess.run([integration.SERVER, "plugin", "pack", "--manifest", "manifest.toml",
                            "--component", "plugin.wasm", "--output", bundle], check=True)
        compare(integration, bundle, args)
