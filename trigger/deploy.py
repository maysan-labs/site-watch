#!/usr/bin/env python3
"""Deploy the off-box dispatch trigger for site-watch (Lambda + EventBridge Scheduler).

    python3 trigger/deploy.py              # create or update the stack
    python3 trigger/deploy.py --dry-run    # render + validate, change nothing

Order matters: the two tokens are written to SSM as SecureString parameters FIRST, then the stack is
deployed with only their NAMES as parameters. That keeps the secrets out of the CloudFormation stack,
off the command line, and out of this repo.

    GITHUB_TOKEN        -> /maysan/site-watch/github-token     (PAT, actions:write on site-watch)
    TELEGRAM_BOT_TOKEN  -> /maysan/site-watch/telegram-token   (the alert bot)
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile

import boto3

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "template.yaml")
LAMBDA_SRC = os.path.join(HERE, "lambda_function.py")
ENV_FILE = "/opt/data/.env"
STACK = "site-watch-dispatch"
REGION = os.environ.get("AWS_DEFAULT_REGION") or "ap-south-1"
PROFILE = os.environ.get("AWS_PROFILE") or "maysan-admin"
PARAMS = {
    "GITHUB_TOKEN": "/maysan/site-watch/github-token",
    "TELEGRAM_BOT_TOKEN": "/maysan/site-watch/telegram-token",
}


def env_value(name: str) -> str:
    v = os.environ.get(name)
    if v:
        return v.strip()
    try:
        with open(ENV_FILE) as fh:
            for line in fh:
                if line.startswith(f"{name}="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def put_secrets(session) -> None:
    ssm = session.client("ssm", region_name=REGION)
    for env_name, param in PARAMS.items():
        value = env_value(env_name)
        if not value:
            raise SystemExit(f"deploy: {env_name} is not set in the environment or {ENV_FILE}")
        ssm.put_parameter(Name=param, Value=value, Type="SecureString", Overwrite=True)
        # Prove it decrypts, without printing it.
        got = ssm.get_parameter(Name=param, WithDecryption=True)["Parameter"]["Value"]
        print(f"ssm: {param} stored (securestring, decrypts to {len(got)} chars)")


def render() -> str:
    with open(TEMPLATE) as fh:
        template = fh.read()
    with open(LAMBDA_SRC) as fh:
        code = fh.read()
    if "__LAMBDA_CODE__" not in template:
        raise SystemExit("deploy: template.yaml lost its __LAMBDA_CODE__ placeholder")
    # json.dumps produces a valid YAML double-quoted scalar, escapes and all.
    return template.replace("__LAMBDA_CODE__", json.dumps(code))


def deploy(template_body: str) -> None:
    fd, path = tempfile.mkstemp(prefix="site-watch-trigger-", suffix=".yaml")
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(template_body)
        os.chmod(path, 0o600)
        cmd = [
            "aws", "cloudformation", "deploy",
            "--stack-name", STACK,
            "--template-file", path,
            "--capabilities", "CAPABILITY_IAM",
            "--region", REGION,
            "--profile", PROFILE,
            "--no-fail-on-empty-changeset",
        ]
        print("deploying:", STACK, "in", REGION)
        subprocess.run(cmd, check=True)
    finally:
        os.unlink(path)


ALARMS = ("site-watch-trigger-dead", "site-watch-dispatch-errors")


def alarm_actions(enable: bool) -> None:
    """Mute the alarms across a stack update.

    Replacing an alarm creates a new one with no datapoints, and `TreatMissingData: breaching` makes a
    no-data alarm ALARM on its first evaluation - so without this, every deploy pages "the trigger is
    dead" before the trigger has had a chance to tick once.
    """
    verb = "enable-alarm-actions" if enable else "disable-alarm-actions"
    for name in ALARMS:
        subprocess.run(
            ["aws", "cloudwatch", verb, "--alarm-names", name, "--region", REGION, "--profile", PROFILE],
            capture_output=True, text=True,
        )


def settle_alarms() -> None:
    """A brand-new no-data alarm is ALARM by design; clear that startup state so the first message a
    human sees is a real one. No OKActions are configured, so this cannot send anything."""
    subprocess.run(
        ["aws", "cloudwatch", "set-alarm-state", "--alarm-name", "site-watch-trigger-dead",
         "--state-value", "OK", "--state-reason", "initialised by deploy.py", "--region", REGION,
         "--profile", PROFILE],
        capture_output=True, text=True,
    )


def outputs() -> None:
    cf = boto3.Session(profile_name=PROFILE, region_name=REGION).client("cloudformation")
    res = cf.describe_stacks(StackName=STACK)["Stacks"][0]
    print("stack status:", res["StackStatus"])
    for o in res.get("Outputs", []):
        print(f"  {o['OutputKey']}: {o['OutputValue']}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    body = render()
    print(f"template rendered: {len(body)} bytes (inline Lambda code included)")

    if args.dry_run:
        fd, path = tempfile.mkstemp(suffix=".yaml")
        with os.fdopen(fd, "w") as fh:
            fh.write(body)
        r = subprocess.run(
            ["aws", "cloudformation", "validate-template", "--template-body", f"file://{path}",
             "--region", REGION, "--profile", PROFILE],
            capture_output=True, text=True,
        )
        os.unlink(path)
        print("validate-template:", "OK" if r.returncode == 0 else r.stderr.strip()[:500])
        return r.returncode

    session = boto3.Session(profile_name=PROFILE, region_name=REGION)
    put_secrets(session)
    alarm_actions(False)
    deploy(body)
    settle_alarms()
    alarm_actions(True)
    outputs()
    return 0


if __name__ == "__main__":
    sys.exit(main())
