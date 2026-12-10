# site-watch

Off-box watchdog for the Maysan sites served from the VPS: **maysanlabs.com** and **Edu Maysan**
(`edumaysan.maysanlabs.com`, added 2026-11-28 when the school ERP moved off Vercel). Every 15 minutes it
fetches the public pages from GitHub's infrastructure and asserts the things an outage actually breaks.
(The cadence comes from an off-box AWS dispatcher, not from GitHub's `schedule` — see below.)

- maysanlabs.com: HTTP status, a real `<title>`, exactly one `<h1>`, a self-referencing canonical, a
  visible-word floor (catches a skeleton or error shell), `/api/health` build age, sitemap shape.
- Edu Maysan: `/login` returns 200 **and names Edu Maysan**, and `/verify/CERT-59950` resolves that known
  certificate. The second one matters: `/login` is client-side and answers 200 with the database gone,
  while `/verify` renders server-side from Supabase — it is the only public path that proves
  app → database in one request.
- **Scheduler heartbeat** (`heartbeat` branch, added 2026-11-29): the box pushes a timestamp every 10
  minutes with `/opt/data/scripts/ticker_heartbeat_push.py` (cron `ticker-heartbeat-push`). This job fails
  when that file is missing or its `tick` is more than 35 minutes old, and also when the payload says the
  cron ticker's own heartbeat was already stale (`ticker_age_s >= 900`) at push time. That is the one
  failure no on-box check can report: every local monitor is silent when healthy and its alerts are sent
  BY the box, so "no message" otherwise means both "nothing wrong" and "the scheduler is dead".

**The `heartbeat` branch is a write-only mailbox, never a merge target.** `check.mjs` reads
`heartbeat.json` from `raw.githubusercontent.com/maysan-labs/site-watch/heartbeat/heartbeat.json` — the
branch, never `main`. The branch takes a commit every 10 minutes, so a PR from it into `main` conflicts
forever and every push to that PR head fires a CodeQL run (~144 wasted runs/day). Do not open one; do not
merge one. `heartbeat.json` is no longer tracked on `main` and is in `.gitignore` (removed 2026-12-03;
PR #4 had merged a stale copy, which is what re-seeded the conflict).

If one is opened anyway, `ticker_heartbeat_push.py` closes it on its next run (≤10 minutes) and posts the
reason (added 2026-12-10, after PR #8 was opened by hand and sat red on CodeQL — every push to its head
re-fires that check because the branch snapshot is 6 commits behind `main` and predates `trigger/`, so the
Python extractor finds no code). The guard deliberately lives in the push script, not in this repo's
workflows: a `pull_request` job runs the workflow file *from the PR head*, and this branch, written one file
at a time by the Contents API, will never carry one; and GitHub refuses `pull_request_target` on public
repositories by default (the run dies at startup with "GitHub restricts `pull_request_target` on public
repositories", no job, no log — proven here on 2026-12-10). Closes are logged to
`/opt/data/logs/ticker-heartbeat-guard.log` on the VPS. Nothing about such a PR needs fixing: merge
nothing, delete nothing.

## Why the workflow is dispatched from off-box

GitHub's scheduler is best-effort and, measured over 3 Nov – 3 Dec 2026, this repo got **1–4 scheduled
runs per day against the 48/day the cron asks for** — about 90% of the events were dropped. A watchdog
sampling every 12 hours cannot claim a 30-minute window.

So the clock lives in `trigger/`: EventBridge Scheduler invokes a small Lambda every 15 minutes, and that
function POSTs the workflow's `workflow_dispatch` endpoint. It runs in AWS (ap-south-1), off the VPS, on
purpose — the probe's job is to outlive the box, so nothing about its trigger may share fate with it.
A Cloudflare Worker was the smaller option and was tried first; the standing Cloudflare token has no
Workers Scripts permission, and this path needs no new account or permission from anyone.

- Files: `trigger/lambda_function.py` (the handler), `trigger/template.yaml` (CloudFormation stack
  `site-watch-dispatch`: Lambda + schedule + IAM + SNS + two alarms), `trigger/deploy.py` (deploy).
- Secrets live in SSM as SecureString — `/maysan/site-watch/github-token` and
  `/maysan/site-watch/telegram-token` — never in the stack, the repo or the command line.
  `python3 trigger/deploy.py` reads them from `/opt/data/.env` and writes them, then deploys the stack.
- Prove it: `aws lambda invoke --function-name site-watch-dispatch --payload '{}' /tmp/o.json` returns
  `{"ok": true, "status": 204}` and a `workflow_dispatch` run appears in Actions within ~20 s.
- Two alarms feed the same Lambda, which forwards them to Telegram: `site-watch-trigger-dead` (a custom
  `Maysan/SiteWatch DispatchTicks` metric has had no datapoint for an hour — the schedule stopped) and
  `site-watch-dispatch-errors` (GitHub refused or the network failed). The custom metric exists because
  the alarm's SNS subscription also invokes this function: an alarm on Lambda's own `Invocations` would
  be kept green by its own alerting.
- The `7,37 * * * *` schedule stays as a redundant trigger; it costs nothing on a public repo.

Why a separate public repo: the equivalent checks in the private site repo died when the org's included
GitHub Actions minutes ran out (Free plan, private repo). Public repos are not metered, so this backstop keeps
working at zero cost — and because it runs outside the VPS, it is the only check that still fires when the
box itself is down.

Alerts go to Telegram on a **transition only** (failing → alerted; still failing → quiet), so a sustained
outage does not spam. The alert names the failing URLs from `probe.json`, so it says which site broke.

No business code, no credentials in the repo — the bot token lives in Actions secrets.
