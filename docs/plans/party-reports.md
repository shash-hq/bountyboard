# Party reports, and the slow login

Phase 0 plan. Nothing here is built.

## A. Slow login

Measured 11 Dec 2026 from Jalandhar against bountys.in, except where dated.

| What | Time |
| :--- | :--- |
| First request after 21 minutes without traffic from us (`/healthz`) | 1.15 s: the instance was awake |
| Login page, no password check | about 0.17 s (single spikes of 0.9 and 1.2 s) |
| Failed login, one password check (5 tries) | 2.0 to 2.9 s |
| Successful login by email, 15 tries on 8 Dec | p50 4.32 s, 4.08 s of it in the server |
| Real cold start on 8 Dec, before the 10-minute tick was relied on | 32.7 s |

Locally, `check_password` (PBKDF2, 1,000,000 iterations) takes 123 ms. A login by username runs one
hash and 11 queries; by email, two hashes and 13 queries.

**Causes**

1. **Hashing cost, the main one.** One check is about 1.9 s on the 0.1 CPU instance. This is the failed
   login minus the plain page, so it also holds 6 small queries; it is not a timing of the hasher alone.
2. **Two hashes for an email login.** `LoginForm.clean` calls `authenticate` with the email as a
   username (which hashes a dummy to hide that it does not exist), then again with the real username.
   Two hashes are about 3.8 of the 4.08 s.
3. **Database round trips: minor.** What is left after the hashes is about 0.2 to 0.3 s for the whole
   request.
4. **Cold start: not happening now.** The tick keeps the instance awake. It returns if the tick stops.

**Proposed**

1. Find the account first (username, then email), then call `authenticate` once. No setting changes.
   Email logins drop to about 2.2 s. An unknown identifier still costs one hash, so timing does not
   reveal accounts.
2. **Needs approval:** change the hasher. PBKDF2 at 600,000 iterations (OWASP's floor for SHA-256)
   would be about 1.2 s. Argon2id (19 MiB, 2 passes) is OWASP's first choice; its time on this
   instance is unmeasured and it adds `argon2-cffi`. Either way old hashes upgrade at next login.
   Recommended: do fix 1 now, then measure Argon2id before choosing.
3. Nothing for the database or cold start.

**Not measured:** `check_password` alone on the instance. The free plan has no shell, and the build
machine is not the web instance. To get it, add one log line timing `authenticate` in `LoginForm`;
it takes effect when this PR is merged, and the figure is read from Render's logs.

## B. Reports between the two people on a task

### Model

`PartyReport` in `apps/bounties`:

| Field | Notes |
| :--- | :--- |
| `claim` | FK, `PROTECT`: a reported pitch cannot be deleted by accident |
| `reporter`, `reported` | FK to the user |
| `reason` | `NO_SHOW`, `NOT_PAID`, `NOT_AS_AGREED`, `HARASSMENT`, `CONTACT_MISUSE`, `OTHER` |
| `note` | required, 10 to 1,000 characters; registration numbers redacted as moderator notes are |
| `status` | `OPEN`, `RESOLVED` |
| `outcome` | `DISMISSED`, `WARNED`, `REVOKED`; empty while open |
| `resolution_note`, `resolved_by`, `created_at`, `resolved_at` | |

Database constraints: unique (`claim`, `reporter`); `reporter != reported`; `outcome`, `resolved_at`
set exactly when `RESOLVED`. `resolved_by` is left out of that check so it can be `SET_NULL`.
Indexes: (`status`, `created_at`) for the queue, (`reported`, `created_at`) for history; the unique
index already serves (`claim`).

`Bounty.done_at` (nullable) is new. Nothing records when a task became DONE: `updated_at` moves when a
moderator hides or unhides, which would extend the 30 days. Rows finished before this ship use
`updated_at`.

### Who can report, and when

`policies.report_target(user, claim)` returns the other party or nothing. It is true only if the claim
is `ACCEPTED` and the user is its poster or claimant, and the task is `CLAIMED`, or `DONE` within
`REPORT_WINDOW_DAYS` (30). Everything else, GET or POST, is a 404. A signed-out visitor is sent to
log in, as everywhere.

`services.file_report` locks the task, then the pitch (the usual order), re-checks under the lock,
and inserts. A double submit hits the unique constraint and becomes "You have already reported this."
5 an hour per user.

### Notices

- Reported person: nothing.
- Reporter, on filing: "Your report on “T” was received. A moderator will review it."
- Reporter, on outcome: "...was reviewed and action was taken" or "...was reviewed and closed without
  action".
- Warning to the reported person: "A moderator is warning you about your conduct on Bounty Board.
  Please read the guidelines." No task, no link, no reason.

With two parties, a warned or revoked person can usually guess who reported them. The app can avoid
saying so, but cannot prevent the guess.

### Moderation

"Reports about people" on `/bounties/mod/`, for `bounties.moderate` only: task, both people (full
name and @username), reason, note, each person's earlier reports filed and received.

- **A moderator never sees or resolves a report they are a party to.**
- `services.resolve_report` locks the moderator and both users in id order, re-reads the report under
  its own lock (as identity reviews do), then writes the outcome, one `REPORT_RESOLVED` audit row and
  the notices in one transaction.
- Revoke reuses `moderation._revoke_locked` with `POLICY_VIOLATION`, so the block, the `REVOKED`
  audit row and the counterparty notices behave as they do today. If the person has nothing to revoke,
  the action is refused and the report stays open.

Those existing counterparty notices go to everyone on a CLAIMED task with the revoked person,
including possibly the reporter, and say the verification was revoked.

### Screens

`/claims/<pk>/report/` (GET and POST). The task page has "Report a problem with {name}" as a
`<details>` posting there; Me links to the page from each accepted task; errors re-render it. No
JavaScript needed. A hidden task still allows it. Choosing harassment is not detected without JS, so
the safety line is always shown beside the reasons: "If you are in danger right now, contact campus
security or the police."

### Migrations

- `bounties/0014`: the table, `done_at`, and the new notification kinds.
- `accounts/0010`: the new audit action. Django records choice changes; `sqlmigrate` is empty.

Both are backward compatible. Old code ignores the table, omits the nullable `done_at` on insert, and
prints unknown kinds as raw values. The one catch: after a rollback, deleting a reported pitch from
the old admin fails on the foreign key, which is the safe direction. `seed_demo` deletes seed tasks, so
it must delete their reports first.

### Docs

`docs/adr/0009-party-reports.md`; `docs/design.md` gets invariant I10 (only the two parties report,
only about each other, only in the window) with its tests and mutations; privacy page; CHANGELOG.

### Tests

Your list, plus: the self-report and unique constraints directly in the database; a moderator who is
a party; report racing with mark-done and with revocation; new mutations (party check, window, lock,
moderator check, both constraints, rate limit); the copy test and `verify_ui.py` extended to the new
pages.

### Files

Create: `apps/bounties/reports.py` (services and queries), `apps/bounties/tests_party_reports.py`,
the two migrations, `templates/bounties/report_form.html`, `templates/partials/report_party.html`,
the ADR.

Change: `bounties/{models,policies,services,views,urls,forms,ui}.py`, `accounts/{models,views}.py`,
`config/settings/base.py`, `templates/bounties/{detail,mod_queue}.html`, `templates/accounts/me.html`,
`templates/pages/privacy.html`, `static/css/pages.css`, `seed_demo.py`, `scripts/{verify_ui,
verify_app,mutation_check,capture_screenshots}.py`, `apps/pages/tests_copy.py`, `docs/design.md`,
`CHANGELOG.md`.

## Decisions needed

1. **Two migration files, not one.** The audit action lives in `accounts`. The second file runs no SQL.
2. **Retention.** Proposed: resolved reports are deleted 12 months after resolution by the tick; audit
   rows are kept. Open reports are kept until resolved.
3. **Cancelled after acceptance.** As specified, neither side can report once the task is CANCELLED,
   including after a revocation cancel. Proposed: also allow it for 30 days then.
4. **Login fix in this PR?** Proposed: yes, fix 1 and the log line, as their own commit.
