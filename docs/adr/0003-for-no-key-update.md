# 3. Lock bounty and user rows FOR NO KEY UPDATE

## Status

Accepted. Recorded on 30 Nov 2026, after the decision.

## Context

Writing a row with a foreign key makes PostgreSQL lock the referenced row FOR KEY SHARE. FOR UPDATE
conflicts with that. A revocation holds user rows while inserting notifications that reference other
users and bounties, so a transaction holding one of those FOR UPDATE while waiting for the revocation's
row deadlocks with it.

## Decision

Lock bounty rows, and user rows wherever a revocation can cross them, with `FOR NO KEY UPDATE`: still
exclusive against other writers, compatible with foreign-key checks. Claim rows keep `FOR UPDATE`. With
`select_related`, lock `of=("self",)` so that joined user rows are not locked.

## Consequences

- The deadlocks the tests reproduce cannot happen, and a mutation shows each strengthening brings
  them back.
- Lock strength is a detail that looks harmless to change.
- The lock a statement takes can still be stronger than the one asked for: writing
  `accepted_claim_id`, which has a unique index, is a key update, which PostgreSQL documents as
  conflicting with foreign-key checks. With the row locks removed, the anomaly matrix records
  REPEATABLE READ aborting claim vs accept in one order; we attribute that to this conflict, though no
  test isolates it.

## Evidence

- Tests: `apps.bounties.tests_revocation_deadlocks`
- Mutations: `mutation: bounty lock strength`, `mutation: user lock strength in accept_claim`,
  `mutation: user lock strength in revoke_verification`, `mutation: claim-only lock in cancel`
- [Design: lock strength](../design.md), [anomaly matrix](../report/data/anomaly_matrix.md)
