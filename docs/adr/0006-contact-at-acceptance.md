# 6. Contact is disclosed only at acceptance, between campus-verified users

## Status

Accepted. Recorded on 30 Nov 2026, after the decision.

## Context

Claimants typed a contact handle with each pitch, and it was shown to the poster and to moderators
before anything was accepted, against the privacy page.

## Decision

Collect no contact at pitch time. Nothing is revealed before acceptance. Acceptance requires both
parties to be campus-verified, checked under their row locks; then each sees the other's profile contact.
One policy function decides what users see of each other. A moderator's reveal is a separate service
with its own permission check, a required reason and an audit record.

## Consequences

- A claimant's contact is not exposed to a poster who never picks them.
- Posters cannot talk to claimants before choosing.
- Contact already exchanged stays visible after a later revocation.
- Application code is the only guard (the policy function, and the audited moderator path): there is no
  database backstop.

## Evidence

- Tests: `apps.bounties.tests_contact_policy`, `apps.bounties.tests_accept_gating`,
  `apps.accounts.tests_moderation_reveal`
- Mutations: `mutation: no contact before acceptance`, `mutation: contact only between the two parties`,
  `mutation: user locks in accept_claim`
