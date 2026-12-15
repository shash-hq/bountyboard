# Frontend

State on 11 December 2026. Figures are for the `main` branch unless a line says otherwise.

The redesigned interface (pull request #69) and the login change (#70) are merged and form the
current `main`. The pages are Django server-rendered templates with plain CSS and JavaScript, with
no frontend framework and no build step.

## What was built

| Pull request | Merged | Size | Content |
| :--- | :--- | :--- | :--- |
| #69 | 11 Dec (IST) | 22 commits, 141 files, 6,551 lines added, 2,653 removed | New design system, landing page, board, task page, post form, profile page, restyled account and moderator pages |
| #70 | 11 Dec (IST) | 2 commits, 8 files | One password hash per login, a timed log line, a "Logging in…" button |

The design system uses an off-white ground, near-black ink and one lime accent. Headlines and prices
are set in Eczar and everything else in Anek Latin, both served from the project's own static files.
Phones have a tab bar; from 900px there is a top header. [ui.md](../ui.md) records the tokens,
components and rules.

## Tests

| Measure | Value |
| :--- | :--- |
| Tests on PostgreSQL | 964, all passing |
| Branch coverage of application code | 95% (the gate is 93%) |
| Mutation check | 74 of 74 caught |
| Browser checks | `verify_ui.py` 88, `verify_app.py` 43, `verify_landing.py` 39 |

CI runs seven jobs on each pull request: the tests on two Python and two PostgreSQL versions, a
backup and restore drill, a container build, and the browser checks.

The mutation check removes one lock, constraint or limit at a time and requires a test to fail.

## Screenshots

Taken from the merged design with `scripts/capture_screenshots.py` and demo data.

| | |
| :---: | :---: |
| ![Landing page](../screenshots/demo/01-landing.png) | ![Sign up](../screenshots/demo/02-signup.png) |
| Landing page | Sign up |
| ![Board](../screenshots/demo/03-board.png) | ![Post a task](../screenshots/demo/04-post-a-bounty.png) |
| Board | Post a task |
| ![Pitches](../screenshots/demo/05-poster-sees-pitches.png) | ![Contact after acceptance](../screenshots/demo/06-contact-after-acceptance.png) |
| The poster's view of pitches | Contact shown after acceptance |
| ![Profile](../screenshots/demo/07-my-dashboard.png) | ![Verification desk](../screenshots/demo/08-verification-desk.png) |
| Profile | Verification desk |
| ![Identity tools](../screenshots/demo/09-moderator-tools.png) | ![Report queue](../screenshots/demo/10-report-queue.png) |
| Identity lookup | Moderation queue |

![Board on a phone](../screenshots/demo/11-board-mobile.png)

## The slow login

Logging in on the live site took about four seconds. On 8 December, 15 successful logins by email had
a median of 4.32 s, of which 4.08 s was spent in the server
([data](data/instance/2026-12-08.json)).

Password hashing was the cause. An email login called `authenticate` twice: first with the email as
though it were a username, which makes Django hash a dummy password, and then with the real username.
The timed log line added in #70 read 1,835 ms for one check on the live instance.

The fix finds the account first and authenticates once. Local medians of 11 requests, with the same
hasher settings as production:

| Path | Before: hashes, time | After: hashes, time |
| :--- | :--- | :--- |
| Success, username | 1, 131 ms | 1, 131 ms |
| Success, email | 2, 254 ms | 1, 130 ms |
| Wrong password, username | 1, 131 ms | 1, 131 ms |
| Wrong password, email | 2, 252 ms | 1, 131 ms |
| Unknown username | 1, 131 ms | 1, 131 ms |
| Unknown email | 1, 131 ms | 1, 132 ms |

The same change closed a timing leak. A wrong password for an email that had an account took two
hashes, and an unknown email took one. Someone timing the replies could tell which addresses had
accounts. Every path now costs one hash, and tests count the calls.

A successful login on the live instance has not been timed again since the change.

## Design decisions and why

### Copy changed so that it is true

The design came with sample text that described features the application does not have. These lines
were changed.

| Where | Design text | Built text | Reason |
| :--- | :--- | :--- | :--- |
| How it works, pitches | Ratings shown, "Numbers hidden" | Who has been checked on campus, "Contacts hidden" | There are no ratings. Contact means email and an optional handle |
| How it works, acceptance | "You both get each other's number" | "contact details" | Same |
| How it works, last step | "Pay, then rate" | "Pay, then mark it done" | There are no ratings |
| Safety, the check | An ID check at a desk | A campus email link or a desk check. A second account on one registration number goes to a moderator | That is what the code does |
| Safety, privacy | "Nobody sees your number early" | "Your contact stays hidden" until the poster picks a pitch. Moderator access is logged | Accuracy |
| Safety, third point | "A record that follows them" | "Nobody can flood the board" | No history or ratings are kept. A cap on open tasks exists |
| Reports | "every report and every dispute" | "every report" | There are no disputes |
| Task page | "4 tasks, all paid on time · ★ 5.0" | Number of tasks posted and the month joined | Payment happens offline and is not tracked |
| Profile | On-time percentage and star ratings | Tasks posted and open slots | Not tracked |
| Example tasks | "Open tasks" on invented cards | "Example tasks" | Invented cards must not look live |

### What the landing page may show

The board is for signed-in users. The public page therefore shows only the number of open tasks and,
for each, its category, reward and a rough deadline such as "tonight" or "this week". The query reads
those three columns and no others, so a title, description or name cannot reach the page. The live
board appears only when at least 30 tasks are open. A count that is not real is never shown.

### Reduced motion and the pause control

Under the operating system's reduced-motion setting nothing moves on its own and every animated scene
shows its final state. The header also has a pause button, and the choice is remembered. Moving
content that cannot be stopped is a barrier for some readers (WCAG 2.2.2).

### The pages work without JavaScript

Every link and form is plain HTML first. Scripts add the three-step post form, tabs, animations and
sound. With scripts off, the post form is one page, the tabs are stacked sections, and confirmations
are `<details>` elements. A browser check searches, posts, edits, pitches, reports, withdraws,
rejects, accepts, completes and cancels with JavaScript disabled.

### Sound, with mute

Hover and press sounds are generated in the browser, so there are no audio files to download. Sound
is on by default, which the design called for. A speaker button turns it off and the choice is
remembered. Browsers keep audio silent until the visitor first interacts with the page.

## In review

These are draft pull requests and are not part of the figures above.

| Pull request | Subject |
| :--- | :--- |
| #71 | Reports between the two people on an accepted task |
| #72 | A rule for new usernames |
| #73 | Accessibility fixes and automated accessibility checks |
| #74 | Idle timers removed, matched fallback fonts, less CSS on the landing page |

Party reports (#71) let the poster and the accepted pitcher report each other while the task is in
progress and for 30 days after it closes. The reported person is not told. A moderator dismisses the
report, sends a warning or revokes campus verification.

## Limits

The interface has not been tested on a screen reader. On `main`, the landing page's timers keep
running while hidden, though they change nothing then; #74 removes them.
