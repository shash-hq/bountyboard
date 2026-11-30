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
  `accepted_claim_id`, which has a unique index, is a key update and conflicts with foreign-key checks.
  The anomaly matrix shows it: with the row locks removed, REPEATABLE READ aborts a claim whose
  foreign-key check meets that update.

## Evidence

- Tests: `apps.bounties.tests_revocation_deadlocks`
- Mutations: `mutation: bounty lock strength`, `mutation: user lock strength in accept_claim`,
  `mutation: user lock strength in revoke_verification`, `mutation: claim-only lock in cancel`
- [Design: lock strength](../design.md)
