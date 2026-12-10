# DELIVERED and disputes: a proposal

Nothing here is built. It extends the model notes from the redesign, and assumes party reports
(pull request #71) are merged first.

## Why

Only the poster can finish a task. A pitcher who has done the work cannot say so, and a poster who
never presses "Mark as done" leaves the task CLAIMED for good. When the two disagree there is nothing
to record and no one to ask. Payment stays offline: the app holds no money and can only record what
people say and limit what an account may do.

## States

DELIVERED is one new task status. A dispute is a separate row, so the status machine stays small.

| From | To | Who | Notes |
| :--- | :--- | :--- | :--- |
| CLAIMED | DELIVERED | the accepted pitcher | sets `delivered_at` |
| DELIVERED | DONE | the poster | as "Mark as done" today |
| DELIVERED | CLAIMED | the poster, once | "Ask for changes", with a note; clears `delivered_at` |
| DELIVERED | DONE | the tick | after 7 days with no answer and no open dispute |
| CLAIMED | DONE | the poster | unchanged: delivery can happen in person |
| CLAIMED or DELIVERED | CANCELLED | the other person, after a revocation | the existing path |

The pitch stays ACCEPTED through DELIVERED.

## Timeouts

- Day 0: the poster gets an inbox notice and one email.
- Day 5: one reminder.
- Day 7: the tick moves the task to DONE and tells both. The notice says it closed because there was
  no answer; it does not say the work was approved.
- An open dispute stops the clock. Resolving it restarts a full 7 days if the task is still DELIVERED.
- Whether a task is overdue is computed from `delivered_at` when read, as expiry is, so a missed tick
  delays the change and never shortens anyone's time.

## Disputes

`Dispute(task, claim, opened_by, reason, note, status OPEN or RESOLVED, resolution, resolution_note,
resolved_by, created_at, resolved_at)`

- Either of the two may open one while the task is CLAIMED or DELIVERED, or within 7 days of DONE.
- At most one open dispute per task.
- Reasons: work not delivered, work not as agreed, not paid, other.
- Unlike a report, the other person is told, and may add one reply. A dispute asks for both sides; a
  report is private.
- Withdrawable by whoever opened it while open.

## Moderator actions

| Resolution | Effect |
| :--- | :--- |
| Close as done | task to DONE |
| Reopen the work | DELIVERED back to CLAIMED, with a new deadline for delivery |
| Cancel the task | task and pitch to CANCELLED, no finding against either |
| No change | the dispute closes; the clock restarts |

Warnings and revocation stay with party reports: a dispute decides what happens to a task, a report
what happens to a person. A moderator who is one of the two neither sees nor decides it. Every
resolution writes an audit row with ids and the outcome, never the text.

## Invariants

Each needs a database backstop where one can be written, a test and a mutation.

- I2 already names DELIVERED: the check constraint and both triggers must include it.
- I11: only the accepted pitcher moves CLAIMED to DELIVERED.
- I12: at most one open dispute per task (partial unique index).
- I13: no automatic DONE while a dispute is open, or before 7 days have passed.
- I7 applies to every move above.
- Lock order is unchanged: task, then pitch, then users, then the dispute row.

## What else must change

- `report_target` treats DELIVERED like CLAIMED, and the 30 days still count from `closed_at`.
- Account deletion treats DELIVERED as work in progress.
- Revocation notices cover DELIVERED tasks.
- A sixth status stamp. `docs/ui.md` allows five, so this needs a design decision.
- The landing page's "How it works" and the FAQ.

## Migration and rollback

Adding a status is not as safe as adding a table. Code from before this change does not know
DELIVERED: it would show no stamp and offer no action, and the old constraint cannot be restored while
such rows exist. Ship it in two releases: first code that reads DELIVERED everywhere and the widened
constraint, then the button that creates it. Rolling back the second release is then safe.

## Questions to settle

1. Is 7 days right, and should it be shorter for tasks due within a day?
2. Should the automatic close be called DONE, or something that says nobody confirmed it?
3. May a poster ask for changes more than once?
4. Is a dispute needed at all for the pilot, given reports? DELIVERED alone is much smaller.
