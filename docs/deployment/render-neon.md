# Hosted deployment: Render + Neon

The hosted Sidwell service runs as **one Render web service** (API + scheduler +
close-run worker) against **one Neon Postgres database**.

Render's free tier has two limits that are not the same kind of problem. One is
now fixed by moving the database to Neon. The other is still live and shapes
what the product may honestly claim on this host.

| Limit | Status |
|---|---|
| Free Postgres **expires 30 days after creation**, then a 14-day grace period, then Render deletes it with all its data | **Fixed** — the database is on Neon, whose free plan has no expiry |
| Free web service **sleeps after 15 min idle**, and the scheduler lives in that process | **Still live** — see §3 |

> Checked against Render's and Neon's own documentation on 2026-11-30. An
> earlier version of this file said 90 days, which was the figure in Render's
> original free-tier launch post; the current docs say 30. If you have a Render
> free database today, it has less time than that number implied.

---

## 1. Neon

Only you can do this part; it needs an account.

1. Create a project at <https://neon.tech>, region closest to your users.
2. Copy the **direct** connection string — the one *without* `-pooler` in the
   host:
   `postgresql://USER:PASSWORD@ep-xxx-yyy.region.aws.neon.tech/neondb?sslmode=require`

   **Direct, not pooled — and this goes against Neon's general advice**, so
   here is the reasoning. Neon's docs recommend the pooled (`-pooler`) string
   for application traffic and the direct string for schema migrations,
   `pg_dump`, and anything using session state. That split assumes two
   variables and a serverless, connection-per-request app. This app is
   neither:

   - It is **one long-lived uvicorn process**, not a function per request.
     SQLAlchemy already pools (`DB_POOL_SIZE=10` + `DB_MAX_OVERFLOW=20` =
     30 connections, `app/core/config.py:50`), against a direct-connection
     limit of ~104 on Neon's 0.25 CU free compute. There is no connection
     exhaustion problem for PgBouncer to solve.
   - The start command is `alembic upgrade head && uvicorn …`, so **the same
     URL runs migrations on every boot** — the exact case Neon says to use the
     direct string for. One variable that is direct is correct; one variable
     that is pooled would be wrong.

   If this ever moves to a serverless runtime, or runs many replicas, revisit
   this and add a second pooled variable for query traffic.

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

### Neon's free limits, and the one that interacts with sync cadence

Per Neon's plans page: **1 GB storage per project** (20 GB across the account),
**100 CU-hours per project per month**, 10 branches, 5 GB egress. Scale-to-zero
is fixed at 5 minutes on this plan and cannot be turned off.

The CU-hour budget is the one worth doing arithmetic on, because **sync
frequency spends it**. The free compute floor is 0.25 CU, so 100 CU-hours is
roughly **400 hours of awake database** a month, against ~730 hours in a month:

| Sync cadence | Roughly how long the compute stays awake | CU-hours/month |
|---|---|---|
| Hourly | ~6 min per hour (the pull, then the 5-min idle timeout) | ~18 |
| Every 15 min | ~45% of the time | ~80 — close to the cap |
| Every 5 min | never suspends at all | ~180 — **over the cap** |

Past 100 CU-hours Neon suspends the project's compute until the next billing
period. So a 5-minute schedule would not merely be skipped by a sleeping web
service: in a month where it did run, it would exhaust the database budget and
take the app down with it. That is a second, independent reason for the
sub-hourly gate in §3 — and unlike the sleep problem, **it does not go away by
paying Render.**

One consequence worth keeping: the keep-awake ping in §3 must stay on
`/api/health/live`, which touches no database. Pinging `/api/health` or
`/api/health/ready` instead would hold the Neon compute awake around the clock
and spend the entire CU-hour budget on health checks.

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
| `QBO_REDIRECT_URI` | `https://sidwell-backend-hjfr.onrender.com/api/sources/quickbooks/callback`, and the identical URL must also be registered in the Intuit Developer dashboard |

### Check the AI key works, not just that it is set

`GET /api/health` reports `llm.configured`, which only means a non-empty
string is present. A revoked OpenRouter key is well-formed and reads as
configured right up until a user asks a question and the provider answers
`401 {"message": "User not found."}`.

```sh
curl -s 'https://sidwell-backend-hjfr.onrender.com/api/health?verify_ai=true' | python -m json.tool
```

`llm.verified.status` is the answer: `ok`, `unauthorized` (the key is set but
refused -- replace it and redeploy), `model_unavailable` (the provider does not
offer `LLM_PLANNER_MODEL` / `LLM_EXPLAINER_MODEL`), `rate_limited` (throttled or
out of credit), `unreachable`, `disabled`, or `unverified` if no check has run
yet. An `unauthorized` or `unreachable` verdict also makes the overall `status`
`degraded`, so a dead key is visible without reading the detail.

The service also runs one check a moment after boot and logs the result, so a
bad key appears in the Render log rather than waiting for a user to find it.

**That call costs a request, so it is cached and throttled**: at most one
provider call per `LLM_VERIFY_TTL_SECONDS` (default 300) however often the
endpoint is polled. This matters because `/api/health` needs no authentication
-- without the throttle it would be a way for anyone to spend the deployment's
credits. Without `?verify_ai=true` the endpoint reports the last known verdict
and calls nothing, so a monitoring poll stays free.

Rotating the key is two places, not one: `OPENROUTER_API_KEY` in the Render
dashboard **and** `backend/.env` for local development. `.env` is read once at
import, so a local `uvicorn --reload` will not pick up a new key -- restart it.

---

## 2a. The frontend's backend address

The app is a static build on Firebase Hosting, so **the backend URL is baked
into the bundle at build time** -- there is no runtime setting to change
afterwards. It comes from `REACT_APP_API_BASE_URL`, read in
`frontend/src/config/api.js` and `frontend/src/auth/oidc.js`.

Both files fall back to `https://sidwell-backend-hjfr.onrender.com` when the
variable is unset, so a fresh checkout builds against the right service with no
configuration. **The trap is a local `frontend/.env`**, which is gitignored and
therefore invisible in a diff or a review:

```sh
# frontend/.env -- not in git, overrides the fallback for `npm run build`
REACT_APP_API_BASE_URL=https://sidwell-backend-hjfr.onrender.com
```

An env var wins over the fallback, so a stale `.env` silently points a
production build at the wrong backend while every source file reads correctly.
This happened: after the service moved to `sidwell-backend-hjfr`, `.env` still
named the old dead host, and the built bundle called it even though both source
files had been updated.

**Check the built bundle, not the source**, before deploying:

```sh
grep -o 'sidwell-backend[a-z-]*\.onrender\.com' frontend/build/static/js/main.*.js | sort -u
```

`frontend/.env.development.local` does the same for `npm start` only
(`http://localhost:8000`); CRA does not load `.development.local` files during a
build, so it cannot affect a deploy.

One other build-time flag: `REACT_APP_DEMO_DATA=true` restores the "Create demo
group" button, which writes fictional entities into the signed-in org. Leave it
unset for anything a customer touches -- unset, CRA eliminates the branch
entirely, so the demo path is not even shipped.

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
