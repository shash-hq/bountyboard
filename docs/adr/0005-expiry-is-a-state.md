# 5. Expiry is a state, set by the tick, and never relied upon for correctness

## Status

Accepted. Recorded on 30 Nov 2026, after the decision.

## Context

Overdue bounties stayed OPEN: they counted against the poster's cap and sorted first under "deadline
soon". The host sleeps when idle and has no cron, so no timer can be trusted to run on time.

## Decision

Add the EXPIRED status, set by `expire_bounty` from `/internal/tick`, which also rejects pending claims
and notifies. Separately, every check of whether a bounty is live compares the deadline with the clock,
so nothing depends on the sweep having run. An external scheduler calls the tick.

## Consequences

- A missed or late tick cannot keep an overdue bounty claimable or let a lapsed verification count.
- The status lags the deadline until a tick runs, and notifications are late by the same amount.
- The sweep is one transaction and one lock per bounty, so its query count grows with the number swept.
- The scheduler's regularity on the deployed instance was measured over one 72-hour window only
  (`docs/report/data/ops/tick_cadence.json`, 5 Dec 2026).

## Evidence

- Tests: `apps.bounties.tests_expiry`, `apps.bounties.tests_expire_sweep`, `apps.bounties.tests_tick`,
  `apps.bounties.tests_tick_runs`
- [numbers.md](../report/data/numbers.md), "Benchmarks": the sweep before and after its queries were cut
- [Scheduling the tick](../ops/tick-scheduler.md)
