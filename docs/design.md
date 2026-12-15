# Design

How Bounty Board keeps a small marketplace consistent when requests run concurrently. Test modules,
mutation names and the transition tables in this file are checked against the code by
`config.tests_design_doc`.

The reasons behind the main choices are in [docs/adr/](adr/).

## System model

Students post small paid tasks (**bounties**) and other students ask to do them (**claims**). The
poster accepts one claim; both parties then see each other's contact details and settle payment
outside the system.

| Entity | What it is |
|---|---|
| User | An account with a confirmed email. May additionally hold an active campus verification. |
| CampusVerification | Proof of campus membership, from a campus email address or an in-person ID check. Active while not revoked and within `VERIFICATION_TTL_DAYS`. |
| StudentIdentity | A keyed hash of a registration number, unique, bound to at most one account. |
| Bounty | A task with a reward, a deadline, a status and, once claimed, an `accepted_claim`. |
| Claim | One user's request to do one bounty, with its own status. |
| Notification | The in-app inbox row, and the transactional outbox row for the few kinds that are emailed. |
| AuditEvent | Append-only record of verification and privileged moderator actions. |

The application is a server-rendered Django project on PostgreSQL at the default isolation level,
READ COMMITTED. It runs as one process with several threads; there are no background workers.
All bounty and claim state changes go through `apps/bounties/services.py`.

Two verification tiers:

- **Email-verified:** can browse, post (`OPEN_BOUNTY_CAP_EMAIL_VERIFIED`) and claim.
- **Campus-verified:** required of both parties for a claim to be accepted, and raises the cap to
  `OPEN_BOUNTY_CAP_CAMPUS_VERIFIED`.

Verification is evaluated from timestamps at the moment of use, so a missed tick never extends it.

## Invariants

The wording of each invariant is fixed. "Backstop" is what the database itself rejects, whatever the
application does.

### I1

> ≤ 1 ACCEPTED claim per bounty

- **Enforcement:** `accept_claim` locks the bounty row, then re-reads the bounty and claim status.
- **Backstop:** partial unique index `one_accepted_claim_per_bounty`.
- **Tests:** `apps.bounties.tests_races.TransitionRaceTests`, `apps.bounties.tests_race_anomalies`,
  `apps.bounties.tests_db_constraints.OneAcceptedClaimTests`, `apps.bounties.tests_stateful`.
- **Mutations:** `mutation: bounty row lock`, `mutation: I1 unique index`.

### I2

> bounty in {CLAIMED, DELIVERED, DONE} ⇔ `accepted_claim` set, ACCEPTED, same bounty

DELIVERED is reserved: no such status exists in the code yet.

- **Enforcement:** the services write the bounty and its claim in one transaction.
- **Backstop:** check constraint `accepted_claim_iff_claimed_or_done` (one row), and on PostgreSQL
  the deferred constraint triggers `accepted_claim_matches_bounty` and `accepted_claim_still_matches`
  (two tables, judged at commit). The triggers alone cannot stop two READ COMMITTED transactions that
  each change one side; the bounty row lock does that.
- **Tests:** `apps.bounties.tests_db_constraints`, `apps.bounties.tests_expire_sweep`,
  `apps.bounties.tests_stateful`.
- **Mutations:** `mutation: I2 check constraint`, `mutation: I2 accepted-claim triggers`,
  `mutation: EXPIRED in the I2 no-claim group`, `mutation: I2 no-claim rule for EXPIRED`.

### I3

> no PENDING claim on a non-OPEN bounty

- **Enforcement:** `create_claim` locks the bounty row before reading its status; accept, cancel and
  expiry reject the pending claims in the transaction that moves the bounty.
- **Backstop:** none. It spans two tables and no constraint or trigger checks it.
- **Tests:** `apps.bounties.tests_races.TransitionRaceTests`, `apps.bounties.tests_expire_sweep`,
  `apps.bounties.tests_stateful`.
- **Mutations:** `mutation: bounty row lock`.

### I4

> ≤ 5 live OPEN bounties per user (hidden ones COUNT)

Five is the campus-verified cap; an email-verified user's cap is `OPEN_BOUNTY_CAP_EMAIL_VERIFIED`.
"Live" means the deadline has not passed. Losing verification does not close bounties, so a user can
be above the lower cap afterwards; the cap is applied when a bounty is created.

- **Enforcement:** `create_bounty` locks the poster's user row before counting. `update_bounty_details`
  takes the same lock, so an edit cannot extend a deadline that a concurrent create counted as expired.
- **Backstop:** none. A count over rows cannot be written as a constraint.
- **Tests:** `apps.bounties.tests_races.CreateBountyCapRaceTests`, `apps.bounties.tests_expiry`,
  `apps.bounties.tests_open_cap`, `apps.bounties.tests_gating_policies`, `apps.bounties.tests_stateful`.
- **Mutations:** `mutation: poster lock in create_bounty`, `mutation: poster lock in update_bounty_details`.

### I5

> status changes only via transition tables, on every path incl. admin

- **Enforcement:** each service checks the current status under the bounty lock before writing. The
  admin shows `status`, `accepted_claim`, `deadline` and ownership fields read-only, cannot add
  bounties or claims, and saves only the columns it edited. There is no single `transition()`
  function: the tables below describe what the services allow.
- **Backstop:** none for the order of moves.
- **Tests:** `apps.bounties.tests_admin_readonly`, `apps.bounties.tests_admin_actions`,
  `apps.bounties.tests_race_anomalies`, `apps.bounties.tests_transition_guards`, `apps.bounties.tests_stateful`.
- **Mutations:** `mutation: bounty status read-only in admin`, `mutation: claim status read-only in admin`,
  `mutation: accept: bounty must be OPEN`, `mutation: accept: claim must be PENDING`,
  `mutation: reject: claim must be PENDING`, `mutation: withdraw: claim must be PENDING`,
  `mutation: done: bounty must be CLAIMED`, `mutation: cancel: bounty must be OPEN`,
  `mutation: expire: bounty must be OPEN`.

### I6

> contact visible per decision 3 only

The rule: nothing is revealed before acceptance. Acceptance requires both parties to be
campus-verified; afterwards the poster and the accepted claimant see each other's profile email and
contact handle. Contact already shown stays visible after a later revocation. Moderators see contact
only through a separate, audited action.

- **Enforcement:** one policy function, `policies.can_view_contact`, used by views and templates.
- **Backstop:** none.
- **Tests:** `apps.bounties.tests_contact_policy`, `apps.accounts.tests_moderation_reveal`,
  `apps.bounties.tests_stateful`.
- **Mutations:** `mutation: no contact before acceptance`, `mutation: contact only between the two parties`.

### I7

> every transition writes exactly one outbox row, atomically

"One" is per transition and recipient: accepting a claim also rejects the others, and each affected
user gets one row. A poster cancelling a bounty with no pending claims has nobody to tell.

- **Enforcement:** `inbox.notify` refuses to run outside a transaction, so the row commits or rolls
  back with the change.
- **Backstop:** `Notification.idempotency_key` is unique (at most one; nothing forces at least one).
- **Tests:** `apps.bounties.tests_outbox_transitions`, `apps.bounties.tests_inbox`,
  `apps.bounties.tests_stateful`.
- **Mutations:** `mutation: constraint unique idempotency_key`,
  `mutation: outbox row refused outside a transaction`,
  `mutation: batched outbox rows refused outside a transaction`,
  `mutation: transition and its row in one transaction` (shown on `reject_claim`),
  `mutation: outbox row: claim received`, `mutation: outbox row: claim accepted`,
  `mutation: outbox row: others rejected by an accept`, `mutation: outbox row: claim rejected`,
  `mutation: outbox row: claim withdrawn`, `mutation: outbox row: bounty done`,
  `mutation: outbox row: bounty cancelled`, `mutation: outbox row: cancel after revocation`,
  `mutation: outbox row: bounty expired, to the poster`,
  `mutation: outbox row: bounty expired, to claimants`.

### I8

> no self-claim; ≤ 1 claim per (bounty, claimant); double-submit is idempotent

- **Enforcement:** `create_claim` checks both under the bounty lock, so a second submit is refused
  with a message rather than failing.
- **Backstop:** unique constraint `unique_bounty_claimant`. Self-claim has no database check.
- **Tests:** `apps.bounties.tests_db_claim_unique`, `apps.bounties.tests_races.TransitionRaceTests`,
  `apps.bounties.tests_stateful`.
- **Mutations:** `mutation: constraint unique_bounty_claimant`.

### I9

> contact is exchanged only between two campus-verified users (verified at the time of acceptance,
> checked under the lock); at most one *bound* account per registration number, with duplicates
> flagged for moderator review, not blocked

- **Enforcement:** `accept_claim` locks both user rows and checks verification on the locked rows.
  Revocation locks the same rows, so it either commits first (the accept fails) or waits.
- **Backstop:** `StudentIdentity.reg_no_hmac` is unique. A collision is caught inside a savepoint:
  the verification succeeds without a binding and an `IdentityReview` is opened.
- **Tests:** `apps.bounties.tests_accept_gating`, `apps.accounts.tests_campus_email`,
  `apps.accounts.tests_desk.IdentityCaseTests`, `apps.accounts.tests_moderation_review`.
- **Mutations:** `mutation: user locks in accept_claim`, `mutation: constraint unique reg_no_hmac`.

### I10

> only the two people on an accepted pitch can report each other, and the reported one is told nothing

While the task is CLAIMED, and for `REPORT_WINDOW_DAYS` after it closed as DONE, or as CANCELLED after
acceptance. A moderator who is one of the two neither sees nor decides the report.

- **Enforcement:** `policies.report_target`, applied by the view and again by `reports.file_report`
  under the bounty and claim locks. `reports.py` is the only writer.
- **Backstop:** unique constraint `one_report_per_claim_and_reporter`, check constraints
  `report_not_about_yourself` and `report_resolved_has_outcome`. Who the two people are has none.
- **Tests:** `apps.bounties.tests_party_reports`.
- **Mutations:** `mutation: report: only the two parties`, `mutation: report: thirty days after closing`,
  `mutation: report: moderators decide`, `mutation: report: not by a moderator who is part of it`,
  `mutation: report: own ones hidden from the queue`, `mutation: report: decided once`,
  `mutation: party report rate limit`, `mutation: report mail: not to the people it names`,
  `mutation: report mail: harassment is urgent`, `mutation: constraint one_report_per_claim_and_reporter`,
  `mutation: constraint report_not_about_yourself`, `mutation: constraint report_resolved_has_outcome`.

## How each invariant is checked

`apps/bounties/invariants.py` reads one snapshot of a database and lists violations. It is run by
`manage.py check_invariants` (for CI, restored backups and the live database), by the stateful test and
by the stress harness (`make stress`). `--state-only` runs just the state checks, for data that was not written through
the services, such as the demo seed.

History checks read the notification rows. They are written in the same transaction as the move they
report and the application never deletes them, so they record what happened.

| Invariant | From the current rows | From history rows | What is not seen |
|---|---|---|---|
| I1 | at most one ACCEPTED claim per bounty | | |
| I2 | status, pointer, claim status and claim's bounty agree; no ACCEPTED claim the bounty does not point at | | |
| I3 | no PENDING claim on a non-OPEN bounty | | |
| I4 | for each live OPEN bounty, the live ones posted no later are within the cap that applied when it was posted (from `CampusVerification` timestamps) | | an excess whose bounties have since closed; the caps and `VERIFICATION_TTL_DAYS` of today are applied to the past |
| I5 | | no record of a move that the current status rules out | the order of moves that leave the same records |
| I6 | `can_view_contact` answers yes for exactly the accepted pair, tried for the poster, claimants and moderators | | what a view or template shows without asking the policy |
| I7 | | every status that a move produced has its record, at most once per claim | a poster cancelling a bounty with no pending claims leaves no row; atomicity itself is only visible as a state without its row or the reverse |
| I8 | no self-claim, one claim per person and bounty | | |
| I9 | no registration number bound twice; no verification bound to another user's identity | both parties held an active verification when the acceptance was recorded | a later change of `VERIFICATION_TTL_DAYS` is applied to the past |
| I10 | every report is between the poster and the pitcher of a once-accepted pitch | | the window and what a page shows |

Why I4 can be judged from the state: a bounty never returns to OPEN and an expired one cannot be
revived, so every bounty that is live now was also live when each newer one was posted.

The I9 history check compares timestamps, so revocations are dated after their row locks are taken.
Dated before, a revocation that waited behind an acceptance would appear to precede it.

Tests: `apps.bounties.tests_invariants`, `apps.accounts.tests_revocation_timestamp`.

## Locking

### Order

**bounty → claims → users in ascending id.** A transaction may skip a level but never goes back up.

| Service | Locks, in order |
|---|---|
| `create_bounty` | poster |
| `create_claim` | bounty |
| `update_bounty_details` | bounty, poster |
| `accept_claim` | bounty, the claim, the other pending claims, both users |
| `reject_claim`, `withdraw_claim` | bounty, claim |
| `mark_bounty_done` | bounty |
| `reports.file_report` | bounty, claim |
| `reports.resolve_report` | the moderator and both people, then the report |
| `cancel_bounty`, `expire_bounty` | bounty, pending claims |
| `cancel_after_counterparty_revocation` | bounty, accepted claim, both users |
| Revocation and other moderator actions on a user | the moderator and the subject |

`accept_claim`, `reject_claim` and `withdraw_claim` find which bounty to lock with an unlocked read of
`claim.bounty_id`, which never changes; everything else is re-read after the lock. Account deletion
runs the bounty services first, each in its own transaction, and locks the user row only afterwards.
Revocation reads bounties without locking them, so it never holds a user lock while waiting for a
bounty.

Hiding a bounty and resolving a report write `is_hidden` without a row lock. They change no status.

Three advisory locks cover things that have no row to lock: signup for one email address, the daily
email budget (a try-lock) and the daily renewal-reminder budget.

### Strength

Bounty rows, and user rows in acceptance, editing, revocation, the verification desk, renewal and
the sweepers, are locked `FOR NO KEY UPDATE`. Inserting or updating a row with a foreign key makes PostgreSQL take
`FOR KEY SHARE` on the referenced row. `FOR UPDATE` conflicts with that; `FOR NO KEY UPDATE` does not,
while still excluding other writers.

It matters because a revocation holds the subject's user row and inserts notifications that reference
the other party and the bounty. If another transaction held one of those `FOR UPDATE` while waiting
for the subject, the two would deadlock. `apps.bounties.tests_revocation_deadlocks` reproduces each
case, and `mutation: bounty lock strength`, `mutation: user lock strength in accept_claim` and
`mutation: user lock strength in revoke_verification` show the tests fail when a lock is strengthened.
`mutation: claim-only lock in cancel` covers the related trap: `select_related` with a plain
`select_for_update` would also lock the claimants' user rows.

Claim rows, the poster's row in `create_bounty` and a few account paths (sending the verification
email, email confirmation, signup, the unverified-account purge, deletion, the moderator's lookup by
registration number) use `FOR UPDATE`.

### Other lock mutations

| Mutation | Protects |
|---|---|
| `mutation: user locks in cancel_after_counterparty_revocation` | a re-verification racing the cancel |
| `mutation: verifier lock at the desk` | the per-verifier rate limit |
| `mutation: user lock in confirm_email`, `mutation: holder lock in signup` | concurrent confirm and signup |
| `mutation: bounty row lock, as the terms guard relies on it` | terms cannot change under a new claim |
| `mutation: outbox SKIP LOCKED`, `mutation: purge SKIP LOCKED` | queue workers do not block each other |
| `mutation: daily cap lock`, `mutation: reminder budget lock` | the email and reminder budgets |

## Transitions

Anything not listed is refused. DONE, CANCELLED and EXPIRED bounties are final.

### Bounty

| From | To | By |
|---|---|---|
| OPEN | CLAIMED | `accept_claim` |
| OPEN | CANCELLED | `cancel_bounty` |
| OPEN | EXPIRED | `expire_bounty`, from the tick |
| CLAIMED | DONE | `mark_bounty_done` |
| CLAIMED | CANCELLED | `cancel_after_counterparty_revocation` |

### Claim

| From | To | By |
|---|---|---|
| PENDING | ACCEPTED | `accept_claim` |
| PENDING | REJECTED | `reject_claim`; also by accept, cancel and expiry of the bounty |
| PENDING | WITHDRAWN | `withdraw_claim` |
| ACCEPTED | CANCELLED | `cancel_after_counterparty_revocation` |

Once any claim exists on an OPEN bounty, its title, description and category are frozen, the reward
can only go up and the deadline can only be extended.

## Outbox

`inbox.notify` writes a `Notification` row in the same transaction as the change it describes. Only
the kinds worth an email are marked PENDING.

Delivery has two entry points and one code path: an attempt right after commit (for latency) and a
drain from the tick (for retries and anything missed).

- **At-least-once.** If the process dies after the SMTP server accepts a message and before the commit,
  the row is still PENDING and is sent again. `idempotency_key` stops a retried or double-submitted
  transition from creating a second row; it does not make SMTP delivery exactly-once.
- **No double sending between workers.** Each row is delivered in its own transaction under
  `SELECT … FOR UPDATE SKIP LOCKED`.
- **Retries.** Exponential backoff with a ceiling; after `OUTBOX_MAX_ATTEMPTS` the row is DEAD.
- **Daily budget.** At most `OUTBOX_EMAIL_DAILY_CAP` sends per rolling day, kept below the provider's
  limit so verification and password-reset mail has room. Counting and sending are serialized by an
  advisory try-lock; a worker that cannot take it leaves its row for later.
- **Stale events.** A row whose event no longer holds is not sent.

Tests: `apps.bounties.tests_outbox`, `apps.bounties.tests_outbox_safety`. Mutations:
`mutation: claim state check before emailing`, `mutation: reminder still true before emailing`.

## The tick

`POST /internal/tick/` is the only scheduled entry point, called by an external scheduler
(`docs/ops/tick-scheduler.md`). It is authenticated by a shared secret in `X-Tick-Secret`, compared in
constant time, and does not exist (404) if no secret is configured. In order, it:

1. expires overdue OPEN bounties, one transaction each, rejecting their pending claims;
2. records lapsed campus verifications and queues renewal reminders;
3. drains the email outbox within a time budget;
4. deletes a batch of abandoned unverified accounts;
5. once a day, deletes reports resolved more than `REPORT_RETENTION_DAYS` ago.

A failure in one step does not skip the others, and the response is an error if any step failed. Each
authenticated call is then recorded, best effort, in a `TickRun` row (start, duration, per-task counts,
tasks that failed as a whole, the caller's `X-Tick-Source`), and rows past their retention are pruned. `manage.py
tick_cadence` summarises them. Every
step is safe to run twice or concurrently. Correctness does not depend on the tick being on time: an
overdue bounty cannot be claimed or accepted, and a lapsed verification does not count, before the
tick records either.

Tests: `apps.bounties.tests_tick`, `apps.bounties.tests_tick_runs`, `apps.bounties.tests_expire_sweep`,
`apps.accounts.tests_expiry`, `apps.accounts.tests_purge_tick`.

## Verification block

A revocation for an invalid verification or a policy violation blocks the account from verifying again
by any path until a moderator lifts it. Tests: `apps.accounts.tests_verification_block`,
`apps.accounts.tests_lapsed_revocation`. Mutations: `mutation: block at campus-email verification`,
`mutation: block at the verification desk`, `mutation: block on renewal`,
`mutation: revoking an expired verification`.
