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

## Stress harness

Written before the first run of the harness, including any quick run.

Workload decisions these depend on (the grid itself is `scripts/stress_grid.json`):

- The "hot set" is the H oldest bounties that are OPEN or CLAIMED. Every operation targets it, and a
  new bounty is created whenever fewer than H exist.
- Revocations use only the two reasons that block (`POLICY_VIOLATION`, `VERIFICATION_INVALID`). The
  history check for I9 compares timestamps; under SERIALIZABLE a revocation for another reason could
  legitimately be serialised after an acceptance it was dated before.

Predictions:

1. `rc_locks`: no violation, nothing caught by the database, no retry and no deadlock, at every P and H.
2. `rc_nolocks`: violations or constraint rejections whenever P >= 2 and H = 1, more as P grows and H
   shrinks. None at P = 1, where there is no concurrency; that is not a broken control.
3. `rr_nolocks`: fewer violations than `rc_nolocks`, none of the lost updates (I5), but some write
   skews (I3, I4 or I9) under contention.
4. `ser_nolocks`: no violation. Retries rise with P and fall with H. Some operations may use up all
   their attempts at H = 1 with the highest P.
5. Throughput at P = 1: the four configurations are within noise of each other.
6. Throughput under contention (H = 1, P >= 4): `rc_locks` commits at least as many operations per
   second as `ser_nolocks`.
7. Throughput at low contention (H = 64): `ser_nolocks` is close to `rc_locks`; it may beat it.
8. Latency: at H = 1, p99 grows with P for `rc_locks` (queueing on the row) and more for `ser_nolocks`
   (retries and backoff).

I9 violations under `rc_nolocks` and `rr_nolocks` may include timestamp artefacts, as in the anomaly
matrix.
