"""Rehearse scheduling with the isolated Wormation integration fixture."""
import argparse
import base64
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
RECEIPT = {"postId": "post-example", "integrationId": "channel-a", "status": "scheduled",
           "scheduledAt": "2099-12-13T10:00:00.000Z"}
RELEASE_SHA = "07a3d583bdd806afadd75f017bf01c03aa867bb841014796ddd578c91109fe93"


def smoke(kind, recipe):
    return {"format": 1, "variables": {}, "flows": [{
        "key": "516c20cc-34e7-48d3-83fd-36e256d37d97", "name": "Postiz · schedule after approval",
        "credentials": [{"type": recipe, "name": "Postiz smoke account"}],
        "settings": {"tags": ["node-smoke-test"]},
        "definition": {
            "edges": [{"from": "start", "to": "approval"},
                      {"from": "approval", "from_port": "approved", "to": "schedule"},
                      {"from": "schedule", "to": "receipt"}],
            "nodes": [
                {"id": "start", "type": "trigger.start", "position": {"x": 0, "y": 0}, "config": {}},
                {"id": "approval", "type": "core.approval", "position": {"x": 240, "y": 0},
                 "config": {"approverEmail": "reviewer@example.test", "prompt": "Schedule this post?", "timeoutSeconds": 120}},
                {"id": "schedule", "type": kind, "position": {"x": 530, "y": 0},
                 "config": {"operation": "schedule", "baseUrl": CLOUD, "accountId": "channel-a",
                            "credential": "rustmation:credential:0", "settings": "{}",
                            "text": "{{ $json.text }}", "scheduledAt": "{{ $json.scheduledAt }}"}},
                {"id": "receipt", "type": "core.set", "position": {"x": 820, "y": 0},
                 "config": {"keepOnlySet": True, "assignments": [
                     {"name": "id", "value": "{{ $json.postId }}"},
                     {"name": "utc", "value": "{{ $json.scheduledAt }}"}]}},
            ],
        },
    }]}


def install(api, call, bundle, marketplace=False):
    data = json.loads(bundle.read_bytes())
    version = data["manifest"]["version"]
    if version == "0.1.0":
        assert hashlib.sha256(bundle.read_bytes()).hexdigest() == RELEASE_SHA
    else:
        assert version == "0.1.1"
    digest = hashlib.sha256(base64.b64decode(data["component"], validate=True)).hexdigest()
    plugin = api.install(call, bundle, "wormation/plugin-postiz" if marketplace else None)
    assert plugin["package"] == "postiz" and plugin["version"] == version
    kind, = plugin["kinds"]
    assert kind == f"tenantpkg.postiz.postiz.schedule@{version}:{digest}"
    request, = plugin["credentialRequests"]
    recipe = request["id"]
    activation = dict(package="postiz", version=version, enabled=True,
                      hosts=[urlsplit(url).netloc for url in (CLOUD, SELF)], approvedTypes=[recipe],
                      installation=plugin["installation"], acknowledgeUnsigned=True)
    call("PluginService/SetPluginActivation", **activation)
    return kind, recipe, activation


def save_and_reopen(call, flow):
    saved = call("FlowService/SaveFlow", flow=flow, expectedDraftVersion=flow["draftVersion"])["flow"]
    reopened = call("FlowService/GetFlow", id=flow["id"])["flow"]
    assert saved["draftVersion"] == reopened["draftVersion"] and saved["nodes"] == reopened["nodes"]
    return reopened


def import_smoke(api, call, draft):
    flow_id, = call("VersionService/ImportBundle", bundleJson=json.dumps(draft))["flowIds"]
    flow = call("FlowService/GetFlow", id=flow_id)["flow"]
    assert any(edge.get("fromPort") == "approved" and edge["to"] == "schedule" for edge in flow["edges"])
    approval = next(n for n in flow["nodes"] if n["id"] == "approval")
    approval["configJson"] = json.dumps(dict(json.loads(approval["configJson"]), approverEmail=api.cutover.EMAIL))
    return save_and_reopen(call, flow)


def run_smoke(api, call, flow, calls):
    for approved in (False, True):
        calls.clear()
        run = call("RunService/StartRun", flowId=flow["id"], draft=flow, inputJson=json.dumps([ITEM]))["runId"]

        def pending():
            return call("RunService/ListApprovals", runId=run).get("approvals")

        api.cutover.ready(pending)
        review, = pending()
        assert not calls
        call("RunService/DecideApproval", approvalId=review["id"],
             decision="APPROVAL_DECISION_APPROVE" if approved else "APPROVAL_DECISION_REJECT")
        call("RunService/WatchRun", runId=run)
        assert [c[0] for c in calls] == (["GET", "POST"] if approved else [])
        mapped = {"id": RECEIPT["postId"], "utc": RECEIPT["scheduledAt"]}
        for node, expected in [("schedule", RECEIPT), ("receipt", mapped)]:
            result = call("RunService/GetNodeData", runId=run, nodeId=node, side="DATA_SIDE_OUTPUT")
            assert TOKEN not in json.dumps(result)
            assert result["status"] == ("succeeded" if approved else "skipped"), result.get("error")
            assert json.loads(result.get("itemsJson") or "[]") == ([expected] if approved else [])
    print("Reopened Approval smoke: rejection skipped both nodes; approval emitted one UTC receipt")


def compare(api, bundle, args):
    calls = []
    base, origin, mode = CLOUD, "https://" + urlsplit(CLOUD).netloc, "approved"
    legacy = json.loads(bundle.read_bytes())["manifest"]["version"] == "0.1.0"
    if args.migration and not legacy:
        raise ValueError("--migration requires the catalog's released 0.1.0 bundle")
    if legacy and (args.previous or args.export_smoke):
        raise ValueError("Use the candidate for --previous or --export-smoke")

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
        payload = calls[-1][2]
        assert payload["type"] == "schedule" and payload["date"] == RECEIPT["scheduledAt"]
        post, = payload["posts"]
        assert post["integration"] == {"id": "channel-a"} and post["settings"]["__type"] == "mastodon"
        assert post["value"] == [{"content": ITEM["text"], "image": []}]
        if mode == "lost":
            return None, None
        receipt = {"postId": "post-example", "integration": "channel-a"}
        if mode == "ambiguous":
            return 200, [receipt, dict(receipt, postId="second")]
        return 200, [receipt]

    with api.tenant(respond) as call:
        def smoke_account(recipe, name):
            return call("CredentialService/CreateCredential", name=name, type=recipe,
                        fields=dict(origin=CLOUD, api_key=TOKEN))["credential"]["id"]

        if args.previous:
            assert hashlib.sha256(args.previous.read_bytes()).hexdigest() == RELEASE_SHA
            old, old_recipe, _ = install(api, call, args.previous)
            smoke_account(old_recipe, "Postiz smoke account")
            pinned = import_smoke(api, call, smoke(old, old_recipe))
            call("VersionService/PublishFlow", flowId=pinned["id"], expectedDraftVersion=pinned["draftVersion"],
                 expectedPublishedVersion=pinned.get("publishedVersion", "0"))
            run_smoke(api, call, pinned, calls)
            calls.clear()
        kind, recipe, activation = install(api, call, bundle, args.marketplace)
        draft = smoke(kind, recipe)
        if not legacy and not args.export_smoke:
            checked_in = json.loads(Path("smoke.json").read_text())
            if not args.bundle:
                # Local builds may embed different toolchain paths. Only substitute
                # their pins in memory; explicit release bundles must match exactly.
                flow, = checked_in["flows"]
                flow["credentials"][0]["type"] = recipe
                next(n for n in flow["definition"]["nodes"] if n["id"] == "schedule")["type"] = kind
            assert checked_in == draft
            draft = checked_in
        if args.previous:
            flow = call("FlowService/GetFlow", id=pinned["id"])["flow"]
            assert flow["nodes"] == pinned["nodes"] and flow["draftVersion"] == pinned["draftVersion"]
            step = next(n for n in flow["nodes"] if n["id"] == "schedule")
            config = dict(json.loads(step["configJson"]), credential=smoke_account(recipe, "Candidate"))
            selection = dict(nodeId="schedule", source=old, target=kind, configJson=json.dumps(config))
            review = call("FlowService/ReviewPluginUpgrade", flow=flow, selection=[selection])
            assert review["diagnostics"][0]["status"] == "Ready", review["diagnostics"]
            patch, = review["patch"]
            step.update(type=patch["target"], configJson=patch.get("configJson") or selection["configJson"])
            imported = save_and_reopen(call, flow)
            assert imported["publishedVersion"] == pinned["draftVersion"]
        else:
            smoke_account(recipe, "Postiz smoke account")
            imported = import_smoke(api, call, draft)
        assert next(n for n in imported["nodes"] if n["id"] == "schedule")["type"] == kind
        assert not calls
        run_smoke(api, call, imported, calls)
        calls.clear()
        if args.previous:
            restored = call("VersionService/RestoreVersion", flowId=imported["id"], version=pinned["draftVersion"],
                            expectedDraftVersion=imported["draftVersion"])["flow"]
            assert restored["nodes"] == pinned["nodes"] and not calls
            print("0.1.0 pin, reviewed draft upgrade and rollback without replay passed")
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
                ("ambiguous", {}, [ITEM], 2), ("lost", {}, [ITEM], 2),
            ]:
                observed = []
                for node, account in accounts:
                    calls.clear()
                    result = api.run(call, node, dict(config | extra, credential=account), items,
                                     approval={"approved": True, "rejected": False}.get(mode))
                    assert TOKEN not in json.dumps(result)
                    assert [c[0] for c in calls] == ["GET", "POST"][:count], (node, mode, result.get("error"))
                    status = result.get("status")
                    expected = {"approved": "succeeded", "rejected": "skipped"}.get(mode, "failed")
                    assert status == expected, (node, mode, status, result.get("error"))
                    if mode in ("ambiguous", "lost"):
                        assert "check the Postiz calendar" in result["error"]
                    rows = json.loads(result.get("itemsJson") or "[]")
                    assert rows == ([RECEIPT] if mode == "approved" else []), (node, mode)
                    observed.append((list(calls), status, rows))
                assert observed[0] == observed[1], (base, mode, "different requests or output")
                print(base, mode, count, "requests per implementation")
        api.check_second_version(call, bundle, activation, imported["id"])
        print(kind, recipe, "bundle sha256:", hashlib.sha256(bundle.read_bytes()).hexdigest())
        if args.export_smoke:
            args.export_smoke.write_text(json.dumps(draft, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wormation", type=Path, default=Path("../../wormation"))
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--previous", type=Path, help="Released 0.1.0 bundle for upgrade and rollback")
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
