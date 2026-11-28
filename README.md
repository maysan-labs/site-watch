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

Why a separate public repo: the equivalent checks in the private site repo died when the org's included
GitHub Actions minutes ran out (Free plan, private repo). Public repos are not metered, so this backstop keeps
working at zero cost — and because it runs outside the VPS, it is the only check that still fires when the
box itself is down.

Alerts go to Telegram on a **transition only** (failing → alerted; still failing → quiet), so a sustained
outage does not spam. The alert names the failing URLs from `probe.json`, so it says which site broke.

No business code, no credentials in the repo — the bot token lives in Actions secrets.
