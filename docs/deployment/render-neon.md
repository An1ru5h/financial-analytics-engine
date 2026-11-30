# Hosted deployment: Render + Neon

The hosted Sidwell service runs as **one Render web service** (API + scheduler +
close-run worker) against **one Neon Postgres database**.

Render's free tier has two limits that are not the same kind of problem. One is
now fixed by moving the database to Neon. The other is still live and shapes
what the product may honestly claim on this host.

| Limit | Status |
|---|---|
| Free Postgres **expires after 90 days** and is deleted, not downgraded | **Fixed** — the database is on Neon, whose free plan has no expiry |
| Free web service **sleeps after ~15 min idle**, and the scheduler lives in that process | **Still live** — see §3 |

---

## 1. Neon

Only you can do this part; it needs an account.

1. Create a project at <https://neon.tech>, region closest to your users.
2. Copy the **direct** connection string — the one *without* `-pooler` in the
   host:
   `postgresql://USER:PASSWORD@ep-xxx-yyy.region.aws.neon.tech/neondb?sslmode=require`

   Direct, not pooled: SQLAlchemy already maintains its own pool
   (`DB_POOL_SIZE=10`, `DB_MAX_OVERFLOW=20` — `app/core/config.py:50`), so
   PgBouncer underneath stacks two poolers for no benefit and adds
   transaction-mode restrictions Alembic does not need to deal with.

3. In the Render dashboard, set `APP_DATABASE_URL` to that string.
   `render.yaml` now declares it `sync: false`, so it is dashboard-only and
   never committed.

**Do not paste that string into a chat or a file in this repository** — it
contains the database password.

Nothing else needs changing. The app is already correct for Neon's autosuspend:
the engine is built with `pool_pre_ping=True` and `pool_recycle=300`
(`app/db/session.py`), so a connection that died while the compute was
suspended is detected and replaced rather than handed to a request.
`postgres://` URLs are normalised to `postgresql://` automatically.

### Moving existing data

If the Render database still holds data you need:

```sh
pg_dump --no-owner --no-privileges "$RENDER_EXTERNAL_URL" > sidwell.sql
psql "$NEON_URL" < sidwell.sql
```

Keep `APP_SECRET_KEY` **identical** when you do. It encrypts stored connector
credentials, and a new key leaves those rows undecryptable — which surfaces
later as a connector that cannot authenticate, not as a startup error.

If there is no pilot data yet, skip this: the start command runs
`alembic upgrade head`, so an empty Neon database is built to the current
schema (head `c3a81d6b4f70`) on the first deploy.

Only delete the old Render database once you have confirmed the new one works.

---

## 2. Settings to check on every deploy

| Variable | Value |
|---|---|
| `AUTH_OPTIONAL` | **`false`.** `.env.example` ships it as `true`, and `true` lets anyone in without signing in. `check_settings` refuses a strict deploy with it on, but check it anyway. |
| `APP_SECRET_KEY` | same value as before if you migrated data; otherwise `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` |
| `OPENROUTER_API_KEY` | **rotate it first** — it was committed earlier in this project's history |
| `QBO_REDIRECT_URI` | `https://sidwell-backend.onrender.com/api/sources/quickbooks/callback`, and the identical URL must also be registered in the Intuit Developer dashboard |

---

## 3. The sleep problem, and what to do about it

A free Render web service spins down after ~15 minutes without traffic.
`render.yaml` runs the in-process APScheduler on that same service
(`app/main.py:150`), so **while it is asleep no scheduled pull runs at all.**

This is not a slow-sync problem, it is a no-sync problem, and it directly
undercuts the 5- and 15-minute sync options:

- On wake, APScheduler coalesces missed runs and `misfire_grace_time` is
  capped at half the interval, so you get **at most one catch-up run** — by
  design, so a restart cannot fire a burst of full-table replaces.
- A 15-minute schedule on a service that sleeps overnight therefore does not
  sync overnight. It syncs once, shortly after someone next opens the app.

The product does not *lie* about this — every answer carries `data_as_of` from
the last recorded pull, so a reader sees the real age of the data. The thing
that overpromises is the frequency dropdown, which implies a cadence this host
will not keep.

Three options, in the order I would take them:

1. **Keep it awake with an external ping (free).** A free uptime checker
   (cron-job.org, UptimeRobot) hitting `GET /api/health/live` every 10 minutes
   prevents the spin-down. Render's free tier allows 750 instance-hours a
   month, and one service awake continuously is ~744 — so this fits, but it
   consumes essentially the whole free allowance, leaving none for a second
   free service. `/api/health/live` is the right endpoint: it answers without
   touching the database, so the ping does not keep a Neon compute awake too.
2. **Label the dropdown honestly.** Hide or caveat the sub-hourly options on
   this host, so nobody selects a 5-minute sync that cannot happen. This is a
   code change and is not done yet — it is a decision, not an oversight.
3. **Pay for Render Starter ($7/month).** No sleeping, nothing to work
   around. This is the only option that makes the cadence true without a
   caveat.

Option 1 plus option 2 keeps the hosting bill at zero and keeps the UI honest.

---

## What is still true regardless of host

- **One instance only.** The scheduler and the close-run `ThreadPoolExecutor`
  both live in the API process. Two replicas would each run the scheduler, so
  every pull would fire twice against the customer's accounting API, and
  `GET /api/close/runs/{id}` would poll a row whose worker lives in the other
  container. Scaling out means splitting the worker off first
  (`SCHEDULER_ENABLED=false` on the API plus one worker container) — the shape
  `backend/Dockerfile` and `private-deployment.md` already describe.
- **A deploy mid-close-run orphans it.** The run is reported `abandoned` past
  `CLOSE_RUN_STALE_SECONDS`; it is not resumed.
- **Neon autosuspends after 5 minutes idle on the free plan.** The resume is
  sub-second and `pool_pre_ping` handles the dead connection, so this is
  latency on one request, not an outage — and not the same thing as the web
  service sleeping.
