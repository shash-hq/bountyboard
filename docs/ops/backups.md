# Backups

Supabase's free plan keeps no backups, so `.github/workflows/backup.yml` makes them: nightly, and on
demand. It dumps the `public` schema with a read-only role over the session pooler, encrypts the dump
with [age](https://age-encryption.org) to a public key, and publishes it as a release in a **private**
repository, keeping the newest backups only (`KEEP` in `scripts/backup_prune.py`). The plain dump is
never written to disk, and the private key is never on GitHub.

Releases rather than commits, because git history would keep every dump for ever.

**Not in a backup:** `REG_NO_HMAC_KEY`, `CARD_NAME_KEYS` and `SECRET_KEY` live only in the host's
environment. Without the first two, a restored database cannot match registration numbers or read card
names, so keep your own copy in a password manager.

## Set up (once)

1. **Private repository.** Create one, e.g. `bountyboard-backups`, with a README so it has a commit.
2. **Token.** A fine-grained personal access token limited to that repository, with
   *Contents: read and write*. Note its expiry date: the backups stop when it lapses.
3. **Key pair**, on your own machine: `brew install age && age-keygen -pq=false -o ~/bountyboard-age.key`
   (outside the repository). Keep the file offline and in a password manager. Losing it loses every backup.
   `-pq=false` matters: newer `age` makes post-quantum keys by default (`age1pq1...`), which the older
   `age` on the GitHub runner cannot encrypt to, so every backup fails. The price is a warning on
   decryption that a future quantum computer could read the file. The flag needs `age` 1.3 or newer; on an
   older install run `brew upgrade age` first.
4. **Role.** Run [backup-role.sql](backup-role.sql) in the Supabase SQL editor.
5. **Secrets** of this (public) repository, each with `gh secret set NAME`:

   | Secret | Value |
   |---|---|
   | `BACKUP_DATABASE_URL` | the session-pooler string with user `backup_reader.<project-ref>` and `?sslmode=require` |
   | `BACKUP_AGE_RECIPIENT` | the public key, `age1...` |
   | `BACKUP_REPO` | `owner/name` of the private repository |
   | `BACKUP_REPO_TOKEN` | the token |

6. `gh workflow run backup.yml`, then check that a release appears in the private repository.

The workflow fails until all four are set, and refuses a repository that is not private.

## Restore drill

A backup that has never been restored is a guess. On your machine, with the newest asset downloaded:

```bash
PG_BIN=$(brew --prefix postgresql@17)/bin \
RESTORE_SERVER_URL=postgres://localhost:5432/postgres \
scripts/restore_drill.sh bountyboard-<time>.dump.age ~/bountyboard-age.key
```

`pg_restore` and the local server must be at least the version that made the dump (production is
PostgreSQL 17), so this needs `brew install postgresql@17 age`. Set the port in `RESTORE_SERVER_URL` to the one
your PostgreSQL 17 listens on; if another version already uses 5432, it needs a different one. The script refuses any server that is
not on this machine, restores into a throwaway database, runs `migrate --check` and
`check_invariants`, writes `docs/report/data/ops/restore_drill.json` and drops the database. CI runs
the same drill against its own data on every change.

## Restoring for real

Create an empty PostgreSQL 17 database, then
`age -d -i ~/bountyboard-age.key FILE | pg_restore --exit-on-error --clean --if-exists --no-owner --no-privileges -d "$URL"`,
set the environment keys to their old values, and run `python manage.py check_invariants`.

## Limits

- Up to a day of data can be lost: there is one dump a night.
- GitHub may delay or skip scheduled runs, and disables them in a repository with no activity for a long
  period. A failed run emails the repository owner; a run that never starts does not.
- The `auth` and other Supabase schemas are not dumped; the application does not use them.
- A deleted account's data stays in backups made before the deletion until they are pruned.
