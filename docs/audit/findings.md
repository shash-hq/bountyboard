# Audit findings (22 Nov 2026)

The audit examined commit `a514467`. Evidence is given as `path:line` at that commit. Measured values are
not repeated here: they are in [repro_before.json](../report/data/repro_before.json), written by
`make repro-before`, and cited by key.

"Reproduced by" names a test in [test_audit_repro.py](test_audit_repro.py), a key of that JSON file,
or says "by hand" where no script reproduces it. The audit's notes counted one more reproduction than
the file contains; only what the script measures is reported as reproduced, and the rest is by hand.
`config.tests_audit_doc` checks the line references, tests and keys below.

PR numbers are pull requests of this repository.

## P0: security and deployment

### P0-1
The WSGI and ASGI entry points defaulted to development settings, and the Procfile did not set
`DJANGO_SETTINGS_MODULE`. The README and CHANGELOG cited a `render.yaml` that did not exist.
- **Evidence:** `config/wsgi.py:4`, `config/asgi.py:4`, `Procfile:1`, `CHANGELOG.md:14`, `README.md:148`
- **Reproduced by:** by hand
- **Fixed in:** PR #4 (settings), PR #10 (`render.yaml`)
- **Regression tests:** `config.tests_settings.ProdSettingsFailClosedTests`, `config.tests_render.RenderBlueprintTests`

### P0-2
A `SECRET_KEY` default was committed and production settings did not override it, so the deploy check
passed with no key set.
- **Evidence:** `config/settings/base.py:11`
- **Reproduced by:** `deploy_check_without_secret_key`
- **Fixed in:** PR #4
- **Regression tests:** `config.tests_settings.ProdSettingsFailClosedTests`

### P0-3
`seed_demo` deleted every bounty, set a published password and made an account staff, and the README
said to run it on the production deployment.
- **Evidence:** `apps/bounties/management/commands/seed_demo.py:17`, `apps/bounties/management/commands/seed_demo.py:39`, `apps/bounties/management/commands/seed_demo.py:43`
- **Reproduced by:** by hand
- **Fixed in:** PR #5
- **Regression tests:** `apps.bounties.tests_seed_demo.SeedDemoGuardTests`, `apps.bounties.tests_seed_demo.SeedDemoScopeTests`

### P0-4
The campus check was a suffix match, so a look-alike domain passed, and signup logged the user in
without verifying the address.
- **Evidence:** `apps/accounts/forms.py:59`, `apps/accounts/views.py:28`
- **Reproduced by:** by hand
- **Fixed in:** PR #2 (exact domain), PR #13 (email verification)
- **Regression tests:** `apps.accounts.tests_campus_email.CampusEmailDomainTests`, `apps.accounts.tests_email_verification.ConfirmPageTests`

### P0-5
Every claimant's contact handle and email were shown to the poster and to moderators before anything
was accepted, against the privacy page.
- **Evidence:** `templates/bounties/detail.html:117`, `apps/bounties/views.py:122`, `templates/pages/privacy.html:17`
- **Reproduced by:** by hand
- **Fixed in:** PR #6
- **Regression tests:** `apps.bounties.tests_contact_policy.ContactDisclosureTests`

### P0-6
Two views redirected to the raw `Referer`; one of them only checked for a substring.
- **Evidence:** `apps/pages/views.py:60`, `apps/bounties/views.py:372`
- **Reproduced by:** by hand
- **Fixed in:** PR #7
- **Regression tests:** `apps.bounties.tests_redirects.RefererRedirectTests`, `config.tests_http.SafeRefererTests`

### P0-7
Rate-limit counters were per process while two workers ran; limits keyed on the proxy's address, so a
campus NAT shared one bucket; password reset had no limit; refusals answered 403, not 429.
- **Evidence:** `config/settings/base.py:153`, `Procfile:1`, `apps/accounts/views.py:15`
- **Reproduced by:** by hand
- **Fixed in:** PR #8
- **Regression tests:** `apps.accounts.tests_ratelimits.Response429Tests`, `apps.accounts.tests_ratelimits.ProxyBucketTests`, `config.tests_render.SingleWorkerTests`

### P0-8
The login redirect did not resolve, a security setting had been a no-op for several Django releases,
CSRF trusted a wildcard of a hosting provider, and emails hard-coded a host.
- **Evidence:** `config/settings/base.py:133`, `config/settings/prod.py:13`, `config/settings/prod.py:7`, `apps/bounties/notifications.py:21`
- **Reproduced by:** by hand
- **Fixed in:** PR #4 (CSRF), PR #9
- **Regression tests:** `config.tests_settings.AuthRedirectSettingsTests`, `config.tests_settings.ProdSettingsFailClosedTests`, `apps.bounties.tests_email_links.EmailLinkTests`

### P0-9
Fonts were loaded from a third party with a CSS `@import`.
- **Evidence:** `static/css/tokens.css:6`
- **Reproduced by:** by hand
- **Fixed in:** PR #9
- **Regression tests:** `config.tests_static`

## P1: correctness

The classification follows Berenson et al. (1995): a lost update overwrites a write made since the row
was read; a write skew is two transactions each reading what the other changes and writing elsewhere,
so that together they break a rule neither broke alone.

### P1-1
Withdraw vs accept: the bounty ends CLAIMED pointing at a claim that is WITHDRAWN.
- **Class:** lost update (withdraw overwrites the claim status that accept wrote after withdraw read it).
- **Evidence:** `apps/bounties/services.py:89`
- **Reproduced by:** `RaceRepro.test_withdraw_overwrites_accept`
- **Fixed in:** PR #2
- **Regression tests:** `apps.bounties.tests_races.TransitionRaceTests`, `apps.bounties.tests_race_anomalies.BountyLockAnomalyTests`

### P1-2
Cancel vs accept: the bounty ends CANCELLED with an ACCEPTED claim, after the poster's email was revealed.
- **Class:** lost update (cancel overwrites the bounty status that accept wrote after cancel read it).
- **Evidence:** `apps/bounties/services.py:119`
- **Reproduced by:** `RaceRepro.test_cancel_overwrites_accept`
- **Fixed in:** PR #2
- **Regression tests:** `apps.bounties.tests_races.TransitionRaceTests`, `apps.bounties.tests_race_anomalies.BountyLockAnomalyTests`

### P1-3
Claim vs accept: a PENDING claim lands on a CLAIMED bounty and is never resolved.
- **Class:** write skew (the claim reads the bounty as OPEN and inserts a row that accept did not see).
- **Evidence:** `apps/bounties/models.py:201`
- **Reproduced by:** `RaceRepro.test_claim_lands_on_claimed_bounty`
- **Fixed in:** PR #2
- **Regression tests:** `apps.bounties.tests_races.TransitionRaceTests`

### P1-4
Two concurrent creates at one below the cap both succeed. SQLite's single writer hid it.
- **Class:** write skew (each counts the rows, then inserts one the other did not count).
- **Evidence:** `apps/bounties/models.py:115`
- **Reproduced by:** `RaceRepro.test_open_cap_overflow`
- **Fixed in:** PR #3
- **Regression tests:** `apps.bounties.tests_races.CreateBountyCapRaceTests`

### P1-5
A double submit slipped past model validation and surfaced the database's `IntegrityError` as a server error.
- **Evidence:** `apps/bounties/models.py:190`
- **Reproduced by:** `RaceRepro.test_double_submit_claim_500`
- **Fixed in:** PR #2
- **Regression tests:** `apps.bounties.tests_races.TransitionRaceTests`, `apps.bounties.tests_db_claim_unique.OneClaimPerPersonTests`

### P1-6
The admin's bulk action marked OPEN bounties DONE with a queryset update.
- **Evidence:** `apps/bounties/admin.py:19`
- **Reproduced by:** by hand
- **Fixed in:** PR #22
- **Regression tests:** `apps.bounties.tests_admin_actions.AdminActionTests`

### P1-7
Expired bounties stayed OPEN, counted against the cap and sorted first under "Deadline soon".
- **Evidence:** `apps/bounties/models.py:115`
- **Reproduced by:** `LogicRepro.test_deadline_sort_surfaces_expired_first`
- **Fixed in:** PR #28 (EXPIRED state and sweeper), PR #31
- **Regression tests:** `apps.bounties.tests_expiry.BoardExpiryTests`, `apps.bounties.tests_expiry.CapIgnoresExpiredTests`, `apps.bounties.tests_expire_sweep.SweepTests`

### P1-8
A poster could cut the reward after people had pitched.
- **Evidence:** `apps/bounties/views.py:189`
- **Reproduced by:** `LogicRepro.test_edit_after_claims_bait_and_switch`
- **Fixed in:** PR #30
- **Regression tests:** `apps.bounties.tests_edit_terms.EditTermsTests`

### P1-9
Hidden bounties did not count toward the cap.
- **Evidence:** `apps/bounties/models.py:115`
- **Reproduced by:** by hand
- **Fixed in:** PR #19
- **Regression tests:** `apps.bounties.tests_open_cap.CapTests`

### P1-10
Flash messages showed the representation of a `ValidationError` list.
- **Evidence:** `apps/bounties/views.py:212`
- **Reproduced by:** `LogicRepro.test_validation_error_repr_in_flash`
- **Fixed in:** PR #12
- **Regression tests:** `apps.bounties.tests_exceptions.ServiceErrorsReachUsersAsPlainTextTests`

### P1-11
Each anonymous detail view inserted a session row.
- **Evidence:** `apps/bounties/views.py:113`
- **Reproduced by:** `LogicRepro.test_anonymous_detail_view_creates_session_row`
- **Fixed in:** PR #13
- **Regression tests:** `apps.pages.tests_access.AnonymousAccessTests`

## P2: verification

### P2-1
The rate-limit test checked for `__wrapped__`, which other decorators also set: it passed with every
rate-limit decorator removed.
- **Evidence:** `apps/bounties/tests.py:780`
- **Reproduced by:** `tests_that_could_not_fail.rate_limit_test`; the current tree: `same_mutations_on_current_tree.rate limits`
- **Fixed in:** PR #24
- **Regression tests:** `apps.bounties.tests_ratelimits.BountyViewRateLimitTests`, `apps.accounts.tests_ratelimits.LoginFailureLimitTests`, `apps.accounts.tests_ratelimits.SignupLimitTests`
- **Gap:** the old test named the login view too. Its limit has tests but no mutation (`not_covered_by_a_mutation`).

### P2-2
The double-accept test passed with `select_for_update` removed from `accept_claim`.
- **Evidence:** `apps/bounties/tests.py:518`
- **Reproduced by:** `tests_that_could_not_fail.double_accept_test`; the current tree: `same_mutations_on_current_tree.row lock accept_claim takes first`
- **Fixed in:** PR #24
- **Regression tests:** `apps.bounties.tests_race_anomalies.BountyLockAnomalyTests`

### P2-3
On PostgreSQL that test leaked its threads' connections, so the test database could not be dropped.
- **Evidence:** `apps/bounties/tests.py:518`
- **Reproduced by:** `tests_that_could_not_fail.double_accept_test.teardown_could_not_drop_database`
- **Fixed in:** PR #24 (the test was replaced)
- **Regression tests:** `apps.bounties.tests_races.TransitionRaceTests` (its workers close their connections)

### P2-4
The coverage badge counted tests and migrations; application code alone was lower. The audit's figure
for branch coverage was the tool's combined line-and-branch percentage.
- **Evidence:** `README.md:10`, `.github/workflows/ci.yml:41`
- **Reproduced by:** `coverage_counting_tests_and_migrations`, `coverage_app_code_only`
- **Fixed in:** PR #2 (branch coverage of app code in CI), PR #40 (badge removed)
- **Regression tests:** `config.tests_postgres_guards.MakefileGuardTests` (CI and `make coverage` share `.coveragerc`)

### P2-5
The suite's run time was dominated by password hashing.
- **Evidence:** `.github/workflows/ci.yml:40`
- **Reproduced by:** `suite_default_hasher`, `suite_md5_hasher`
- **Fixed in:** PR #21
- **Regression tests:** `config.tests_settings.ProdSettingsFailClosedTests` (production never gets the fast hasher)

### P2-6
No lockfile, no container, no pinned Python and no PostgreSQL in CI.
- **Evidence:** `.github/workflows/ci.yml:41`
- **Reproduced by:** by hand
- **Fixed in:** PR #2 (PostgreSQL in CI), PR #24 (lockfiles, Python pin), PR #43 (container)
- **Regression tests:** the `test` and `container` CI jobs; `config.tests_postgres_guards.RequiresPostgresDecoratorTests`
