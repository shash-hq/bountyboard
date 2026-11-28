# Changes to the experiments after their first run

The predictions (`../expected.md`) and the configuration grid are committed before the first full run.
After that, a change is made only to fix a bug, and is listed here.

## Anomaly matrix

- 2026-11-29: the `isolation` field recorded `read committed` for every configuration. It was read
  outside a transaction, where psycopg's isolation level does not apply. The scenarios themselves ran
  at the configured level (the serialization failures show it); no outcome changed. It is now read
  inside a transaction, and the run fails if it differs from the configuration.
