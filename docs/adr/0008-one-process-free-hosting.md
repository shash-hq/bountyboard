# 8. One gunicorn process with threads, in-memory rate limits, free hosting

## Status

Accepted. Recorded on 30 Nov 2026, after the decision.

## Context

The pilot has no budget beyond a domain. The free web instance is small and sleeps when idle, there is
no shared cache service, and rate-limit counters kept per process are wrong if there are several.

## Decision

Run one gunicorn worker with several threads on the free web tier, with the free database in the same
region, and keep request rate-limit counters in process memory. (The caps on in-person verifications are
counted from audit rows instead.)

## Consequences

- The in-memory counters are correct for one process, and reset on every restart or deploy. The
  verifier caps, counted in the database, do not.
- Scaling to a second process or instance needs a shared cache first.
- A sleeping instance makes the first request slow, and password hashing on a small CPU may be slow;
  neither has been measured yet.
- The free database has no automatic backups.

## Evidence

- Tests: `config.tests_render.SingleWorkerTests`, `apps.accounts.tests_ratelimits`
- `render.yaml`
