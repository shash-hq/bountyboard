# 2. Row locks at READ COMMITTED, not SERIALIZABLE

## Status

Accepted. Recorded on 30 Nov 2026, after the decision.

## Context

Several rules span rows or tables: at most one accepted claim, no pending claim on a closed bounty, a
per-user cap on open bounties, contact only between verified parties. PostgreSQL's default isolation
level protects none of them by itself. The two candidates were explicit row locks in a fixed order, and
SERIALIZABLE with whole-transaction retry. REPEATABLE READ alone does not prevent write skew.

## Decision

Stay at READ COMMITTED. Every change of a bounty's or claim's state, and every change the invariants
depend on, locks the rows it decides on, in the order bounty, claims, users, and re-reads them under the
lock. (Hiding a bounty and resolving a report change no state and take no lock.) Database constraints and triggers back the rules that one
transaction can check.

## Consequences

- Callers wait instead of failing and retrying; the bounty and claim write paths have no retry loop
  (signup retries when it loses a race for an address or username).
- Every new write path must take the locks. For the rules with no database backstop (I3, I4, I6) the
  database will not object to a forgotten one: tests have to catch it beforehand, and
  `check_invariants` can find the damage afterwards.
- Choosing SERIALIZABLE would need a retry loop around every service call, and every write inside a
  transaction. The experiments show how easily the second is missed: one autocommit write voided the
  guarantee under Django's `isolation_level` option.
- The measurements are from one laptop and one synthetic workload. They support the choice for this
  application; they are not a general ranking of the two techniques. SERIALIZABLE was also run without
  any ordering of writes, so deadlocks weigh on its figures.

## Evidence

- [Anomaly matrix](../report/data/anomaly_matrix.md): which scenarios each configuration lets through
- [numbers.md](../report/data/numbers.md), "Stress harness": throughput, latency, retries, violations
- `docs/report/data/ssi_autocommit.json`: the autocommit write under SERIALIZABLE
- [Predictions](../report/expected.md), including those the results contradicted
- Tests: `apps.bounties.tests_races`, `apps.bounties.tests_race_anomalies`; mutations:
  `mutation: bounty row lock`, `mutation: poster lock in create_bounty`
