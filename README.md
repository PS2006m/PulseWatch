# PulseWatch

An uptime monitor built as a small set of independently deployable services. Sign in with a Gmail address, add up to
20 web addresses, and PulseWatch checks each one every minute. You get one email when a site goes down and one when it
recovers, plus uptime and response-time history.

The interesting part is not the monitor itself but how it is built: services with their own data, their own
database logins and their own secrets, so that the part of the system that touches untrusted websites can reach
nothing else.

## Architecture

```mermaid
flowchart LR
    B[Browser] --> W[web<br/>React + gateway]
    W -->|/api/auth, /api/me| I[identity]
    W -->|/api/monitors| M[monitors]
    S[Scheduler<br/>every minute] -->|/api/cron/tick| C[checker]
    M -. signed call: who is this session? .-> I
    I -. signed call: send link .-> N[notifier]
    I -. signed call: erase account .-> M
    C -. signed call: deliver queued alerts .-> N
    N -. signed call: address of user id .-> I
    I --- IDB[(identity DB<br/>users, sessions)]
    M --- MDB[(monitoring DB)]
    C --- MDB
    N --- MDB
    C -->|HTTP GET, public IPs only| T[(monitored sites)]
    N -->|HTTPS API| R[Email provider]
```

| Service | Owns | Notable property |
|---|---|---|
| `identity` | Accounts, one-time sign-in links, sessions | The only service that stores email addresses |
| `monitors` | Your sites, history, per-user limits | Every query runs under Postgres row-level security |
| `checker` | The scheduler: vetting and checking sites, alert decisions | The only service that contacts untrusted sites. No mail key, no access to accounts |
| `notifier` | Delivery of email | The only service holding the mail key. Looks up addresses at send time and never stores them |
| `web` | The React app and the routing table | Static files plus rewrites |

Services never share code paths at runtime. They share one small library (`libs/pulsewatch_common`) and talk over
HTTPS with signed requests.

### Isolation, in layers

1. **Process and secrets.** Deployed as two projects: the `checker` alone, and everything else
   (`identity`, `monitors`, `notifier` as isolated functions plus the web app). A compromised checker holds only its own
   database login and its reputation-service keys.
2. **Database.** Two databases (identity, monitoring) and four login roles with the minimum grants. The checker can
   record results but cannot change a site's owner, name or address, and cannot read queued alert text. The notifier can
   only touch the outbox. Each role is tested for what it must *not* be able to do.
3. **Row-level security.** The monitors service pins every transaction to the signed-in user; Postgres itself then hides
   everyone else's rows, even if application code forgot a filter.
4. **Signed service calls.** Each pair of services shares its own key. A request carries an HMAC over method, path,
   timestamp and body hash; replays older than 60 seconds are refused, and a service cannot use another pair's key.
5. **Untrusted URLs.** Only public addresses are fetched; the connection is pinned to the validated IP (defeating DNS
   rebinding), every redirect hop is re-validated, bodies are never kept, and the lookup runs in its own bounded pool.
   New sites are quarantined until a reputation check passes, and fail closed when the check cannot run.
6. **No code execution.** The code base never runs commands, evaluates strings or deserialises untrusted data. A test
   scans every source file for that.

### Reliability

* Alerts are written to a transactional outbox in the same transaction as the state change, then delivered with
  retries and back-off, so a crash or a mail outage cannot lose an alert.
* A failed check is retried twice before a site counts as down; flapping sites and per-user daily caps limit noise.
* One scheduler tick is guarded by a database lock and a time budget that fits a 60 second serverless limit.

## Repository layout

```
apps/web/                 React + Vite front end (also the gateway's routing table)
services/
  identity/  monitors/  checker/  notifier/      one package per service (src/, tests/)
libs/pulsewatch_common/   shared building blocks: settings, db, rate limiting, signed calls, URL safety
db/
  identity/  monitoring/  Alembic migrations and least-privilege role grants per database
  provision.py            creates the roles and applies grants / row-level security
deploy/                   the two Vercel projects (main, checker): config and entry points
scripts/                  dev CLI, assemble/verify/deploy helpers
tests/                    cross-service integration and security tests
```

## Getting started

Requirements: Python 3.12+, Node 20+, PostgreSQL 16 (`make db-up` starts one with Docker).

```bash
make install
make db-up
make init        # creates the databases and local .env.* files with random secrets (git-ignored)
make migrate     # migrations + per-service database roles
python scripts/dev.py run identity    # then monitors, checker, notifier, each in its own terminal
cd apps/web && npm run dev            # http://localhost:6173
python scripts/dev.py tick            # run a scheduler tick (the scheduler does this every minute in production)
```

In local mode sign-in links and alert emails are printed in the notifier's terminal.

## Tests

```bash
make test        # unit, service, integration and security tests against a real PostgreSQL
make lint
```

The suite creates both databases' schemas, provisions the real service roles and runs every service in-process, so
the isolation guarantees (row-level security, role privileges, signed calls) are exercised, not mocked.

## Deployment

Two Vercel projects: `main` (web + identity + monitors + notifier) and `checker`. `scripts/assemble.py` builds a
self-contained folder for each and `scripts/verify_assembled.py` proves it loads without the rest of the repository.
Secrets live only in each project's settings and the databases; nothing secret is stored in this repository.
An external scheduler calls the checker's tick endpoint once a minute.

## Design notes and trade-offs

* **Why services at all?** Mostly to make the trust boundaries real. The component that fetches arbitrary websites is
  the riskiest part of the system, so it is the one with the least access.
* **Shared database server, separate databases.** True database-per-service is respected (identity data is only
  reachable through the identity service). The monitoring services share one database, each through its own role, and
  communicate through a transactional outbox: a deliberate, documented compromise for a project this size.
* **Vercel specifics.** Functions in one Vercel project all receive that project's environment variables, which is why
  the checker is its own project and why the three main services are described honestly as sharing a secret scope.
* **Gmail only.** Dots and `+tags` are normalised so one person cannot hold many accounts.

## Limitations

A "not flagged" result from a reputation service only means "not known to be bad". The strongest protection is that
the checker never executes or renders what it fetches and cannot reach anything private.
