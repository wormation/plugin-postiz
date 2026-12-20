use chrono::{DateTime, SecondsFormat};
use host::{HttpRequest, HttpResponse};
use serde_json::{Map, Value, json};
use wormation_plugin_sdk::guest_v3::{self as api, *};

const KIND: &str = "postiz.schedule";
const BASE: &str = "https://api.postiz.com/public/v1";
const UNCERTAIN: &str =
    "Postiz did not confirm scheduling; check the Postiz calendar before resubmitting";
struct Postiz;

impl api::exports::wormation::node::node::Guest for Postiz {
    fn descriptors() -> Vec<Descriptor> {
        vec![Descriptor{
            kind:KIND.into(),display_name:"Postiz".into(),category:"Integrations".into(),
            description:"Schedule a text post on one connected Postiz account.".into(),
            icon:"calendar-plus".into(),inputs:vec!["main".into()],outputs:vec!["main".into()],
            dynamic_outputs:false,automatic_retry:false,
            requires:vec![Capability::Expressions,Capability::Clock,Capability::Http],
            config_schema:json!({"fields":[
                {"name":"operation","label":"Operation","type":"select","options":[{"value":"schedule","label":"Schedule Post"}],"default":"schedule"},
                {"name":"baseUrl","label":"Public API base URL","type":"string","default":BASE,"runtimeExpression":false,"description":"Match the service URL in the selected credential, including any base path."},
                {"name":"accountId","label":"Integration ID","type":"string","required":true,"runtimeExpression":false},
                {"name":"text","label":"Post text","type":"text","expression":true,"default":"{{ $json.text }}"},
                {"name":"scheduledAt","label":"Scheduled at","type":"string","expression":true,"default":"{{ $json.scheduledAt }}"},
                {"name":"settings","label":"Provider settings (JSON)","type":"code","default":"{}","runtimeExpression":false}
            ]}).to_string()
        }]
    }

    fn output_ports(_: String, _: String) -> Vec<String> {
        vec!["main".into()]
    }

    fn execute(kind: String, ctx: Context) -> Result<NodeResult, NodeError> {
        if kind != KIND || ctx.resumed {
            return Err(NodeError::Config(
                "Expected a fresh Postiz invocation".into(),
            ));
        }
        let config: Value = serde_json::from_str(&ctx.config)
            .map_err(|_| NodeError::Config("Invalid configuration".into()))?;
        let count = ctx
            .inputs
            .iter()
            .filter(|p| p.port == "main")
            .try_fold(0, |n, port| {
                serde_json::from_str::<Vec<Value>>(&port.items).map(|items| n + items.len())
            })
            .map_err(|_| NodeError::Execution("Invalid input".into()))?;
        let render = |name: &str, origin: &Source| {
            let raw = host::render(name, origin)?;
            match serde_json::from_str::<Value>(&raw).map_err(|_| "Invalid rendered value")? {
                Value::Null => Ok(String::new()),
                Value::String(s) => Ok(s),
                other => Ok(other.to_string()),
            }
        };
        let result = schedule(&config, count, render, host::now_ms, |req| {
            host::http_fetch(&req)
        })?;
        Ok(NodeResult::Output(vec![Outcome::Item(result)]))
    }
}
api::export_v3!(Postiz with_types_in api);

fn schedule(
    config: &Value,
    count: usize,
    render: impl Fn(&str, &Source) -> Result<String, String>,
    now: impl FnOnce() -> Result<i64, String>,
    mut send: impl FnMut(HttpRequest) -> Result<HttpResponse, String>,
) -> Result<OutputItem, NodeError> {
    use NodeError::{Config, Execution};
    if config["operation"].as_str().unwrap_or("schedule") != "schedule" {
        return Err(Config("Select Schedule Post".into()));
    }
    let account = config["accountId"].as_str().unwrap_or_default().trim();
    if account.is_empty()
        || account.len() > 128
        || !account
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.'))
    {
        return Err(Config("Enter the fixed Postiz integration ID".into()));
    }
    let mut settings: Map<String, Value> = match &config["settings"] {
        Value::Null => Map::new(),
        Value::String(raw) if raw.len() <= 8192 => serde_json::from_str(raw)
            .map_err(|_| Config("Settings must be a JSON object".into()))?,
        Value::Object(map) if config["settings"].to_string().len() <= 8192 => map.clone(),
        _ => return Err(Config("Provide a settings object of at most 8 KiB".into())),
    };
    if count != 1 {
        return Err(Execution(
            "Postiz scheduling requires one input item".into(),
        ));
    }
    let origin = Source {
        port: "main".into(),
        index: 0,
    };
    let text = render("text", &origin).map_err(Execution)?;
    if text.trim().is_empty() || text.len() > 16384 {
        return Err(Execution(
            "Enter non-empty post text of at most 16 KiB".into(),
        ));
    }
    let instant = DateTime::parse_from_rfc3339(&render("scheduledAt", &origin).map_err(Execution)?)
        .map_err(|_| Execution("Enter an ISO 8601 time with a UTC offset".into()))?
        .to_utc();
    if instant.timestamp_millis() <= now().map_err(Execution)? {
        return Err(Execution("Scheduled time must be in the future".into()));
    }
    let base = config["credential"]["url"]
        .as_str()
        .ok_or_else(|| Config("Select a Postiz credential".into()))?
        .trim_end_matches('/');
    let base = if base == "https://api.postiz.com" {
        BASE
    } else {
        base
    };
    if config["baseUrl"]
        .as_str()
        .is_some_and(|url| url.trim_end_matches('/') != base)
    {
        return Err(Config(
            "Select a credential matching the configured API base URL".into(),
        ));
    }
    let request = |path: &str, body: Option<Value>| HttpRequest {
        method: if body.is_some() { "POST" } else { "GET" }.into(),
        url: format!("{base}/{path}"),
        headers: if body.is_some() {
            vec![("Content-Type".into(), "application/json".into())]
        } else {
            vec![]
        },
        body: body.map(|b| b.to_string().into_bytes()),
        timeout_ms: 30_000,
        max_response_bytes: 256 * 1024,
    };
    let lookup = send(request("integrations", None))
        .map_err(|_| Execution("Postiz account lookup failed".into()))?;
    if !(200..300).contains(&lookup.status) {
        return Err(Execution(format!(
            "Postiz account lookup returned HTTP {}",
            lookup.status
        )));
    }
    let accounts: Vec<Value> = serde_json::from_slice(&lookup.body)
        .map_err(|_| Execution("Postiz returned an invalid account list".into()))?;
    let provider = accounts
        .iter()
        .find(|a| a["id"] == account)
        .filter(|a| a["disabled"] != true)
        .and_then(|a| a["identifier"].as_str())
        .filter(|s| !s.is_empty() && s.len() <= 128)
        .ok_or_else(|| {
            Execution(
                "The selected Postiz account is disconnected, disabled, or unavailable".into(),
            )
        })?;
    settings.insert("__type".into(), json!(provider));
    let date = instant.to_rfc3339_opts(SecondsFormat::Millis, true);
    let payload = json!({"type":"schedule","date":date,"shortLink":false,"tags":[],
        "posts":[{"integration":{"id":account},"value":[{"content":text,"image":[]}],"settings":settings}]});
    let uncertain = || Execution(UNCERTAIN.into());
    let reply = send(request("posts", Some(payload))).map_err(|_| uncertain())?;
    if reply.status == 408 || reply.status >= 500 {
        return Err(uncertain());
    }
    if !(200..300).contains(&reply.status) {
        return Err(Execution(format!(
            "Postiz scheduling returned HTTP {}",
            reply.status
        )));
    }
    let posts: Vec<Value> = serde_json::from_slice(&reply.body).map_err(|_| uncertain())?;
    let [post] = posts.as_slice() else {
        return Err(uncertain());
    };
    let id = post["postId"]
        .as_str()
        .filter(|id| !id.is_empty() && id.len() <= 128 && post["integration"] == account)
        .ok_or_else(uncertain)?;
    Ok(OutputItem {
        port: "main".into(),
        origin: Some(origin),
        item: json!({"postId":id,"integrationId":account,"status":"scheduled","scheduledAt":date})
            .to_string(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    fn config() -> Value {
        json!({"accountId":"channel-a","credential":{"url":"https://postiz.example:9443/team/api"},
            "settings":{"__type":"ignored","visibility":"public"}})
    }
    fn reply(body: Value) -> HttpResponse {
        HttpResponse {
            status: 200,
            headers: vec![],
            body: body.to_string().into_bytes(),
        }
    }
    fn render(name: &str, source: &Source) -> Result<String, String> {
        assert_eq!((source.port.as_str(), source.index), ("main", 0));
        Ok(if name == "text" {
            "Hello 🌍"
        } else {
            "2099-12-13T11:00:00+01:00"
        }
        .into())
    }
    #[test]
    fn no_requests_for_invalid_input() {
        let never = |_| panic!("unexpected HTTP");
        for count in [0, 2, 15, 16] {
            assert!(schedule(&config(), count, render, || Ok(0), never).is_err());
        }
        for (text, instant) in [
            ("ok", "1970-01-01T01:00:00+01:00"),
            ("ok", "1969-12-31T23:59:59Z"),
            ("ok", "2099-01-01"),
            (&"é".repeat(8193), "2099-01-01T00:00:00Z"),
        ] {
            assert!(
                schedule(
                    &config(),
                    1,
                    |name, _| Ok(if name == "text" { text } else { instant }.into()),
                    || Ok(0),
                    never
                )
                .is_err()
            );
        }
        for invalid in [json!({"key":"x".repeat(8192)}), json!("[1]")] {
            let mut cfg = config();
            cfg["settings"] = invalid;
            assert!(schedule(&cfg, 1, render, || Ok(0), never).is_err());
        }
    }

    #[test]
    fn account_and_receipt_must_match_without_replaying() {
        for mode in [
            "unknown",
            "disabled",
            "timeout",
            "wrong receipt",
            "ambiguous",
            "success",
        ] {
            let mut count = 0;
            let result = schedule(
                &config(),
                1,
                render,
                || Ok(0),
                |req| {
                    count += 1;
                    assert_eq!(req.max_response_bytes, 256 * 1024);
                    assert!(
                        !req.headers
                            .iter()
                            .any(|(name, _)| name.eq_ignore_ascii_case("authorization"))
                    );
                    if count == 1 {
                        assert_eq!(req.method, "GET");
                        assert_eq!(req.url, "https://postiz.example:9443/team/api/integrations");
                        return Ok(reply(
                            json!([{"id":if mode=="unknown"{"other"}else{"channel-a"},"disabled":mode=="disabled","identifier":"test"}]),
                        ));
                    }
                    assert_eq!(req.method, "POST");
                    assert_eq!(req.url, "https://postiz.example:9443/team/api/posts");
                    assert_eq!(
                        serde_json::from_slice::<Value>(&req.body.unwrap()).unwrap(),
                        json!({
                            "type":"schedule","date":"2099-12-13T10:00:00.000Z","shortLink":false,"tags":[],
                            "posts":[{"integration":{"id":"channel-a"},"value":[{"content":"Hello 🌍","image":[]}],
                                "settings":{"__type":"test","visibility":"public"}}]
                        })
                    );
                    if mode == "timeout" {
                        return Err("lost reply".into());
                    }
                    if mode == "ambiguous" {
                        return Ok(reply(json!([
                            {"postId":"first","integration":"channel-a"},
                            {"postId":"second","integration":"channel-a"}
                        ])));
                    }
                    Ok(reply(
                        json!([{"postId":"post-example","integration":if mode=="success"{"channel-a"}else{"other"}}]),
                    ))
                },
            );
            match mode {
                "unknown" | "disabled" => {
                    assert_eq!(count, 1);
                    assert!(result.is_err())
                }
                "success" => {
                    assert_eq!(count, 2);
                    let output = result.unwrap();
                    assert_eq!(output.port, "main");
                    let origin = output.origin.unwrap();
                    assert_eq!((origin.port.as_str(), origin.index), ("main", 0));
                    assert_eq!(
                        serde_json::from_str::<Value>(&output.item).unwrap(),
                        json!({"postId":"post-example","integrationId":"channel-a","status":"scheduled","scheduledAt":"2099-12-13T10:00:00.000Z"})
                    )
                }
                _ => {
                    assert_eq!(count, 2);
                    assert!(matches!(result,Err(NodeError::Execution(e)) if e==UNCERTAIN))
                }
            }
        }
    }

    #[test]
    fn scheduling_requires_host_time_and_disables_retries() {
        use api::exports::wormation::node::node::Guest;
        let descriptor = Postiz::descriptors().pop().unwrap();
        assert!(!descriptor.automatic_retry);
        assert!(descriptor.requires.contains(&Capability::Clock));
        let result = schedule(
            &config(),
            1,
            render,
            || Err("Clock unavailable".into()),
            |_| panic!("unexpected HTTP"),
        );
        assert!(matches!(result, Err(NodeError::Execution(e)) if e == "Clock unavailable"));
    }
}
