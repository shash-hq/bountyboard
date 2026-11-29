# Changes to the experiments after their first run

The predictions (`../expected.md`) and the configuration grid are committed before the first full run.
After that, a change is made only to fix a bug, and is listed here.

## Stress harness

No full run yet. Before it: the first CI quick run raised an unhandled `ValidationError` under
`rc_locks` (a deadline passing between `create_claim`'s check and the model's second check). That was
an application bug, fixed in `create_claim`; the harness and grid are unchanged.

## Anomaly matrix

- 2026-11-29: the `isolation` field recorded `read committed` for every configuration. It was read
  outside a transaction, where psycopg's isolation level does not apply. The scenarios themselves ran
  at the configured level (the serialization failures show it); no outcome changed. It is now read
  inside a transaction, and the run fails if it differs from the configuration.
- 2026-11-29, review fixes with no effect on any scenario: the run now aborts if an actor does not
  finish (before, the next cell could have started beside it), and a cell with no prediction is marked
  like any other difference.
