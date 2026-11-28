# Predictions

Written before the first run of each experiment and not edited to match results. Where an observation
differs, the result files say so.

## Anomaly matrix

From theory:

- `rc_nolocks` shows the lost updates and write skews, unless a constraint or trigger rejects the end
  state. The I2 constraint and triggers may now catch withdraw vs accept and cancel vs accept.
- `rr_nolocks` turns the lost updates into serialization failures (SQLSTATE 40001). It lets the write
  skews through (claim vs accept, the open-bounty cap), because snapshot isolation does not prevent
  write skew.
- `ser_nolocks` aborts or serialises all of them.
- `rc_locks` prevents all of them by blocking.
- A double submit is handled by the unique constraint in every configuration.

Per cell, worked out from those statements and from the code before running. "paused first" is the
actor that reads first and writes last.

| scenario | paused first | rc_locks | rc_nolocks | rr_nolocks | ser_nolocks |
|---|---|---|---|---|---|
| withdraw_vs_accept | withdraw | blocked_then_ok | caught_by_db | aborted_then_retried_ok | aborted_then_retried_ok |
| withdraw_vs_accept | accept | blocked_then_ok | anomaly | aborted_then_retried_ok | aborted_then_retried_ok |
| cancel_vs_accept | cancel | blocked_then_ok | caught_by_db | aborted_then_retried_ok | aborted_then_retried_ok |
| cancel_vs_accept | accept | blocked_then_ok | anomaly | aborted_then_retried_ok | aborted_then_retried_ok |
| claim_vs_accept | claim | blocked_then_ok | anomaly | aborted_then_retried_ok | aborted_then_retried_ok |
| claim_vs_accept | accept | blocked_then_ok | anomaly | anomaly | aborted_then_retried_ok |
| two_creates_at_cap | create | blocked_then_ok | anomaly | anomaly | aborted_then_retried_ok |
| double_submit | submit | blocked_then_ok | caught_by_db | caught_by_db | aborted_then_retried_ok |
| edit_vs_cancel | edit | blocked_then_ok | both_committed_no_violation | aborted_then_retried_ok | aborted_then_retried_ok |
| edit_vs_cancel | cancel | blocked_then_ok | both_committed_no_violation | aborted_then_retried_ok | aborted_then_retried_ok |
| revoke_vs_accept | accept | blocked_then_ok | anomaly | anomaly | aborted_then_retried_ok |
| revoke_vs_accept | revoke | blocked_then_ok | anomaly | anomaly | aborted_then_retried_ok |

Where the per-cell table is more specific than, or departs from, the statements above:

- **claim_vs_accept, claim paused, `rr_nolocks`:** expected to abort although it is a write skew.
  `accept_claim` writes `accepted_claim_id`, which has a unique index, so PostgreSQL treats the update
  as a key update and the claim's foreign-key check on the bounty row cannot ignore it. The other order
  is expected to go through.
- **double_submit, `ser_nolocks`:** under SERIALIZABLE a unique conflict on a key the transaction
  first looked for is expected to surface as a serialization failure, not a unique violation.
- **edit_vs_cancel, `rc_nolocks`:** no invariant is expected to break, because each side writes only
  its own columns. The edit can still land on a bounty that was just cancelled, which the invariants
  do not forbid.
- **revoke_vs_accept, revoke paused, `rc_nolocks`:** the acceptance commits first, so by commit order
  this is a legitimate outcome. The I9 check compares timestamps, and without locks the revocation is
  dated before the acceptance it did not wait for. It is expected to be reported as an anomaly, and is
  one only in the sense that the record contradicts the rule.
