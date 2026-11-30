# 7. Two verification tiers: email, then campus

## Status

Accepted. Recorded on 30 Nov 2026, after the decision.

## Context

Students and staff both hold campus-domain addresses, so the domain says nothing about role, and many
students sign up with a personal address. Requiring campus proof at signup would stop people before they
see anything; requiring nothing lets one person make many accounts and collect contacts.

## Decision

Any confirmed email can browse, claim and post a little. Campus verification (a campus address, or an
in-person ID card check) is required at the moment of value: before contact is exchanged, and for the
higher cap. A registration number is stored only as a keyed hash with its last digits, unique, so one
number binds one account; a collision is flagged for review, not blocked. No ID images are stored.

## Consequences

- Browsing and posting are cheap to try; disclosure is not.
- "One account per registration number" means one bound account: duplicates are reviewed, not prevented.
- A typed registration number is not proof until a card is checked.
- In-person checks need volunteers, and their accounts need rate limits and audit.
- Losing the HMAC key orphans the bindings; leaking it with the database exposes the numbers.

## Evidence

- Tests: `apps.accounts.tests_campus_email`, `apps.accounts.tests_desk`,
  `apps.accounts.tests_moderation_review`, `apps.bounties.tests_gating_policies`, `apps.accounts.tests_verification_block`
- Mutations: `mutation: constraint unique reg_no_hmac`, `mutation: block at the verification desk`
- [Plan](../plans/custom-user-and-campus-verification.md)
