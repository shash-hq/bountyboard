# Changes to the experiments after their first run

The predictions (`../expected.md`) and the configuration grid are committed before the first full run.
After that, a change is made only to fix a bug, and is listed here.

## Stress harness

Before the first full run: the first CI quick run raised an unhandled `ValidationError` under
`rc_locks` (a deadline passing between `create_claim`'s check and the model's second check). That was
an application bug, fixed in `create_claim`; the harness and grid are unchanged.

First full run (`stress_first_run/`, at the commit named in its `meta.json`): it failed its own check, because
`ser_nolocks` broke I3 in one run, against the prediction. Cause, reproduced in `ssi_autocommit.json`:
Django's `isolation_level` option applies to transactions only, and `hide_bounty` saves in autocommit,
so that write ran at READ COMMITTED, where SERIALIZABLE's conflict tracking does not see it. So
`ser_nolocks` (and `rr_nolocks`) as run means "every `transaction.atomic()` block at that level", not
"every statement".

Fix, then a second full run: the stress harness now raises the session's default isolation level around
every application call, so statements outside transactions run at the configured level as well; its own
target-choosing queries stay at READ COMMITTED, as before. Grid, seeds, weights and predictions are
unchanged. The first run is kept in `stress_first_run/`; `stress/` holds the second complete run.

A run in between aborted partway and produced no results: with the level applied to autocommit
statements, the sweeper's listing query can itself fail with a serialization failure, which killed the
harness's sweeper process. It now records that failure and carries on, as the tick does.

Found in review after both complete runs, with no change to any run:

- The operation-log check did not treat `done` and `cancel_after_revocation` on one bounty as
  exclusive. The raw logs contain that pair under `rc_nolocks` only, so the `log_violations` counts
  there are too low in both runs; no other configuration is affected. Fixed in the script.
- The harness's `reverify` operation gives a user a new verification even after a revocation that blocks
  re-verification, where production would need a moderator to lift the block first. The workload
  therefore visits states that take an extra step in production. The anomaly matrix is
not affected: none of its scenarios writes outside a transaction.

`make report-data` later regenerated `stress/` with the same grid, seeds and harness behaviour, at
the commit in `manifest.json`; the earlier second run is in the git history. Two things differ from it:
the operation-log check now counts `done` with `cancel_after_revocation` (so the undercount above
applies to `stress_first_run/` only), and the application's expiry sweep makes fewer queries per bounty.

`runner_pg17/` is one run of the report-data workflow ([run 46473272918](https://github.com/shash-hq/bountyboard/actions/runs/46473272918)) on a GitHub runner with
PostgreSQL 17, kept because workflow artifacts expire. Its commit is in its own `manifest.json`. Nothing
about the experiments differs from the laptop run.

## Anomaly matrix

- 2026-11-29: the `isolation` field recorded `read committed` for every configuration. It was read
  outside a transaction, where psycopg's isolation level does not apply. The scenarios themselves ran
  at the configured level (the serialization failures show it); no outcome changed. It is now read
  inside a transaction, and the run fails if it differs from the configuration.
- 2026-11-29, review fixes with no effect on any scenario: the run now aborts if an actor does not
  finish (before, the next cell could have started beside it), and a cell with no prediction is marked
  like any other difference.

## Commit IDs

In December 2026 the messages of earlier commits in this repository were edited, so every commit after
`5d2f3ea` has a new ID. Their files, authors, dates and order did not change, and no measurement was
touched. The IDs recorded here and in `../EVIDENCE.md` were updated to match. GitHub pages from before
the edit show the original IDs: the run linked above names `33bfdc3`, which is now `68f1b24`.
