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


def smoke(kind, recipe):
    return {"format": 1, "variables": {}, "flows": [{
        "key": "516c20cc-34e7-48d3-83fd-36e256d37d97", "name": "Postiz · schedule after approval",
        "credentials": [{"type": recipe, "name": "Postiz smoke account"}],
        "settings": {"tags": ["node-smoke-test"]},
        "definition": {
            "edges": [{"from": "start", "to": "approval"},
                      {"from": "approval", "from_port": "approved", "to": "schedule"}],
            "nodes": [
                {"id": "start", "type": "trigger.start", "position": {"x": 0, "y": 0}, "config": {}},
                {"id": "approval", "type": "core.approval", "position": {"x": 240, "y": 0},
                 "config": {"approverEmail": "reviewer@example.test", "prompt": "Schedule this post?", "timeoutSeconds": 120}},
                {"id": "schedule", "type": kind, "position": {"x": 530, "y": 0},
                 "config": {"operation": "schedule", "baseUrl": CLOUD, "accountId": "channel-a",
                            "credential": "rustmation:credential:0", "settings": "{}",
                            "text": "{{ $json.text }}", "scheduledAt": "{{ $json.scheduledAt }}"}},
            ],
        },
    }]}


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
        draft = smoke(kind, recipe)
        if args.marketplace:
            assert json.loads(Path("smoke.json").read_text()) == draft
        flow_id, = call("VersionService/ImportBundle", bundleJson=json.dumps(draft))["flowIds"]
        imported = call("FlowService/GetFlow", id=flow_id)["flow"]
        assert any(edge.get("fromPort") == "approved" and edge["to"] == "schedule" for edge in imported["edges"])
        assert not calls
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
                wrong = call("FlowService/CreateFlow", name="Different service path")["flow"]
                start, = wrong["nodes"]
                wrong.update(nodes=[start, dict(id="step", type=accounts[0][0],
                    configJson=json.dumps(dict(config, baseUrl=base + "/other", credential=accounts[0][1])))],
                    edges=[{"from": start["id"], "to": "step"}])
                saved = call("FlowService/SaveFlow", flow=wrong, expectedDraftVersion=wrong["draftVersion"])["flow"]
                blocked = call("FlowService/ReviewPluginReplacement", flowId=saved["id"], nodeId="step",
                               draftVersion=saved["draftVersion"], credentialId=accounts[1][1])
                assert blocked["blockers"] and not blocked.get("review")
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
        if args.migration:
            api.check_second_version(call, bundle, activation, flow_id)
        print(kind, recipe, "bundle sha256:", hashlib.sha256(bundle.read_bytes()).hexdigest())
        if args.export_smoke:
            args.export_smoke.write_text(json.dumps(draft, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wormation", type=Path, default=Path("../../wormation"))
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--migration", action="store_true")
    parser.add_argument("--marketplace", action="store_true")
    parser.add_argument("--export-smoke", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.wormation.resolve() / "crates/plugin-host/fixtures"))
    import integration
    with tempfile.TemporaryDirectory() as tmp:
        bundle = args.bundle or Path(tmp) / "postiz.wormation-plugin"
        if not args.bundle:
            subprocess.run([integration.SERVER, "plugin", "pack", "--manifest", "manifest.toml",
                            "--component", "plugin.wasm", "--output", bundle], check=True)
        compare(integration, bundle, args)
