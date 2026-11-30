# 4. A transactional outbox instead of a task queue

## Status

Accepted. Recorded on 30 Nov 2026, after the decision.

## Context

Acceptance must send an email, and a state change and its notification must not disagree. The host's
free tier runs no workers and no cron, a broker would be a second paid service, and the mail provider
allows few messages a day.

## Decision

Write a `Notification` row in the same transaction as the change. Try delivery once after commit, and
let a scheduled HTTP call drain and retry with `SELECT … FOR UPDATE SKIP LOCKED`, backoff, a retry
limit and a daily budget. Only the few kinds worth an email are emailed.

## Consequences

- Each notification commits or rolls back with the change it reports. (A change with nobody to tell,
  such as cancelling a bounty with no pending claims, writes none.)
- Delivery is at-least-once: a crash between the mail server accepting a message and the commit
  resends it. The unique idempotency key stops duplicate rows, not duplicate deliveries.
- Retries are only as prompt as the scheduler.
- A send happens inside the request that committed the change, so it adds to that request's latency.

## Evidence

- Tests: `apps.bounties.tests_outbox`, `apps.bounties.tests_outbox_safety`,
  `apps.bounties.tests_outbox_transitions`, `apps.bounties.tests_inbox`
- Mutations: `mutation: outbox SKIP LOCKED`, `mutation: daily cap lock`,
  `mutation: outbox row refused outside a transaction`
