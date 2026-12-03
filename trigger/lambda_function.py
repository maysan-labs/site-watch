"""The off-box clock for the site-watch probe.

GitHub's scheduler is best-effort, and for this repo it is far worse than that: the workflow asks for
48 runs/day (`7,37 * * * *`) and got 1-4/day across 3 Nov - 3 Dec 2026 — about 90% of the schedule
events were dropped. A watchdog that samples every 12 hours cannot claim a 30-minute detection window.

So the clock lives out here: EventBridge Scheduler invokes this function every 15 minutes, and it calls
the workflow's own `workflow_dispatch` endpoint. It runs in AWS (ap-south-1), not on the VPS, because the
probe's entire job is to outlive the box — nothing about its trigger may share fate with the box.

A Cloudflare Worker was the smaller option and was tried first; the standing Cloudflare token has no
Workers Scripts permission (403), and this path needs no new account, token or permission from anyone.

Two entry shapes:
  * a schedule tick (no AlarmName)  -> dispatch the workflow, alert Telegram if GitHub says no
  * a CloudWatch alarm (AlarmName)  -> forward the alarm to Telegram (this is how "the trigger itself
    died" gets heard: an alarm on zero invocations cannot run Lambda code that is not running)

Secrets are SSM SecureString parameters, read once per cold start:
  /maysan/site-watch/github-token    PAT with actions:write on maysan-labs/site-watch
  /maysan/site-watch/telegram-token  the alert bot
Never in this repo, never in the stack template.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

import boto3

GH = "https://api.github.com"
METRIC_NS = "Maysan/SiteWatch"
_ssm = None
_secrets: dict[str, str] = {}


def _secret(param: str) -> str:
    if param not in _secrets:
        global _ssm
        if _ssm is None:
            _ssm = boto3.client("ssm")
        _secrets[param] = _ssm.get_parameter(Name=param, WithDecryption=True)["Parameter"]["Value"]
    return _secrets[param]


def _post(url: str, body: dict, headers: dict) -> tuple[int, str]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST")
    for k, v in headers.items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, ""
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")[:300]
    except Exception as e:  # noqa: BLE001 - the network failure shape is not worth enumerating
        return 0, str(e)[:300]


def dispatch() -> tuple[int, str]:
    """Ask GitHub to run the workflow. 204 is the documented success answer."""
    url = f"{GH}/repos/{os.environ['REPO']}/actions/workflows/{os.environ['WORKFLOW']}/dispatches"
    return _post(
        url,
        {"ref": os.environ.get("REF", "main")},
        {
            "Authorization": f"Bearer {_secret(os.environ['GH_TOKEN_PARAM'])}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "maysan-site-watch-dispatch",
            "Content-Type": "application/json",
        },
    )


def alert(text: str) -> None:
    token = _secret(os.environ["TG_TOKEN_PARAM"])
    chat = os.environ["CHAT_ID"]
    _post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        {"chat_id": chat, "text": text[:500]},
        {"Content-Type": "application/json"},
    )


def alarm_from_event(event):  # noqa: ANN001 - SNS delivers a different shape than a raw CloudWatch event
    """The alarm name, whether CloudWatch invoked us directly or through the SNS subscription.

    SNS wraps the payload in {"Records":[{"Sns":{"Message":"<json>"}}]}, so a top-level
    event["AlarmName"] check silently falls through to a DISPATCH - which is how the deploy itself
    produced two extra probe runs. Both shapes are unwrapped here.
    """
    if not isinstance(event, dict):
        return None
    if event.get("AlarmName"):
        return event["AlarmName"], event.get("NewStateValue", "?")
    for record in event.get("Records") or []:
        raw = ((record or {}).get("Sns") or {}).get("Message") or "{}"
        try:
            message = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if message.get("AlarmName"):
            return message["AlarmName"], message.get("NewStateValue", "?")
    return None


def publish_tick() -> None:
    """A metric only the SCHEDULE path emits.

    The alarm must not watch Lambda's own Invocations: the alarm's SNS subscription invokes this same
    function, so an alarm-driven call would keep the "schedule is alive" metric green while the
    schedule was dead - a monitor whose signal its own alerting feeds.
    """
    try:
        boto3.client("cloudwatch").put_metric_data(
            Namespace=METRIC_NS,
            MetricData=[{
                "MetricName": "DispatchTicks",
                "Value": 1,
                "Unit": "Count",
                "Dimensions": [
                    {"Name": "Function", "Value": os.environ.get("AWS_LAMBDA_FUNCTION_NAME", "site-watch-dispatch")},
                ],
            }],
        )
    except Exception as e:  # noqa: BLE001 - a metric failure must not fail the dispatch
        print("metric publish failed:", e)


def handler(event, context):  # noqa: ANN001 - Lambda contract
    alarm = alarm_from_event(event)
    if alarm:
        name, state = alarm
        icon = "\U0001F7E2" if state == "OK" else "\U0001F534"
        alert(f"{icon} site-watch trigger: {name} is {state}")
        return {"alarm": name, "state": state}

    status, body = dispatch()
    ok = status == 204
    print(json.dumps({"ok": ok, "status": status, "ref": os.environ.get("REF", "main")}))
    if not ok:
        alert(f"\U0001F534 site-watch dispatch failed: HTTP {status or 'network'} {body}".strip())
        # Raising marks the invocation as an error, which the Errors alarm and CloudWatch both see.
        raise RuntimeError(f"dispatch failed: HTTP {status} {body}")
    publish_tick()
    return {"ok": ok, "status": status}
