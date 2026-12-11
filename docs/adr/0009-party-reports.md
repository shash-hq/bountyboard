# 9. The two people on an accepted task can report each other

## Status

Accepted, 11 Dec 2026.

## Context

A task could be flagged, a person could not. After acceptance the two have each other's contact and
may meet; the poster had no way to say anything about the other person.

## Decision

Only the poster and the accepted pitcher may report, about each other, while the task is CLAIMED and
for 30 days after it closes: DONE, or CANCELLED after acceptance. `Bounty.closed_at` records when it
closed. The reported person is told nothing. A moderator who is not one of the two dismisses the
report, sends a warning that mentions no report, or revokes campus verification through the existing
revocation, whose block applies. The notice to the other party on an open task no longer says that a
verification was revoked.

Resolved reports are deleted after 365 days by the tick. The audit row for a decision holds the
action, the ids, the outcome and the time, and none of what was written.

## Consequences

- With two people, someone warned or revoked can usually guess who reported. The form says so.
- Tasks closed before `closed_at` existed were backfilled from `updated_at`. That is an
  approximation: hiding or unhiding a closed task also moved `updated_at`, so some old windows are
  longer than 30 days.
- A build rolled back to before this one leaves the table in place and does not set `closed_at`; the
  window then falls back to `updated_at`. Deleting a reported pitch from the old admin fails on the
  foreign key.
- Two migrations, both additive: one nullable column and one table; the other records a choice and
  runs no SQL.
- Nothing stops a person filing a false report except the moderator reading it and the rate limit.
- Moderators are emailed that a report is waiting: its number and category only, "Urgent:" for
  harassment, never the note, names or task, and not to a moderator the report names. Mail is not
  kept in the outbox, so a failure is logged and nothing retries it.
- A report's note outlives its writer's account for the retention period; only the link to them
  (`reporter`) is removed.
- Someone whose campus check a moderator removes is told so in the inbox and on Me, with a support
  address (`SUPPORT_EMAIL`), without a mention of a report.

## Evidence

- Tests: `apps.bounties.tests_party_reports`
- Mutations: `mutation: report: only the two parties`, `mutation: report: not by a moderator who is part of it`
