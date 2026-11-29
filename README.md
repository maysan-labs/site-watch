# site-watch

Off-box watchdog for the Maysan sites served from the VPS: **maysanlabs.com** and **Edu Maysan**
(`edumaysan.maysanlabs.com`, added 2026-11-28 when the school ERP moved off Vercel). Twice an hour it
fetches the public pages from GitHub's infrastructure and asserts the things an outage actually breaks.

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

Why a separate public repo: the equivalent checks in the private site repo died when the org's included
GitHub Actions minutes ran out (Free plan, private repo). Public repos are not metered, so this backstop keeps
working at zero cost — and because it runs outside the VPS, it is the only check that still fires when the
box itself is down.

Alerts go to Telegram on a **transition only** (failing → alerted; still failing → quiet), so a sustained
outage does not spam. The alert names the failing URLs from `probe.json`, so it says which site broke.

No business code, no credentials in the repo — the bot token lives in Actions secrets.
