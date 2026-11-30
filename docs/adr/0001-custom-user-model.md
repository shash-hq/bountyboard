# 1. Custom user model, with one migration reset

## Status

Accepted. Recorded on 30 Nov 2026, after the decision.

## Context

The project began on `auth.User`. Identity rules needed to live in the database: one account per email
and per username regardless of case, and a record of when an address was confirmed. Django makes
changing the user model after data exists very hard. No production data existed.

## Decision

Introduce `accounts.User` now and reset the migrations once. Case-insensitive uniqueness of email and
username is enforced by database constraints, and `email_verified_at` records confirmation.

## Consequences

- A form or a shell cannot create "Arjun" beside "arjun"; the database refuses.
- Migration history before the reset is gone; the reset cannot be repeated once there are users.
- `createsuperuser` and the demo seed had to learn the new fields.

## Evidence

- Tests: `apps.accounts.tests_user_model.CaseInsensitiveIdentityConstraintTests`,
  `apps.accounts.tests_user_model.MigrationDriftTests`
- Mutations: `mutation: constraint accounts_user_email_ci_uniq`,
  `mutation: constraint accounts_user_username_ci_uniq`
- [Plan](../plans/custom-user-and-campus-verification.md)
