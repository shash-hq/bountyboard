# Scheduling `/internal/tick`

The tick closes overdue bounties and lapsed verifications, sends queued email and, by being a
request, keeps the free web instance awake. It also purges abandoned signups.

## Why not only GitHub Actions

`.github/workflows/tick.yml` asks for every 10 minutes. The scheduled runs observed on 26 Nov 2026
were at 02:31, 11:29 and 20:29 UTC: about 9 hours apart. Render spins a free service down after 15
idle minutes, and email retries wait for a tick. Keep the workflow as a backup, not as the clock.

## Choice: Supabase `pg_cron` + `pg_net`

| | Supabase | cron-job.org |
|---|---|---|
| Cost / new account | none / none | none / one more |
| Request timeout | set per call (we use 120 s) | 30 s, shorter than a ~1 min cold start |
| Secret held by | the database (Vault) | a third party |
| Fails when | the database is down or paused | independent of the database |

## Set up

1. Make sure `TICK_SECRET` is set on the web service: random, at least 32 characters (for example
   `python -c "import secrets; print(secrets.token_urlsafe(48))"`).
2. Fill the two placeholders in `tick-scheduler.sql` **in the SQL editor** and run it. Do not save
   the filled-in file in the repository.
3. After 10-20 minutes, check both halves:

   ```sql
   select status, return_message, start_time from cron.job_run_details order by start_time desc limit 5;
   select status_code, timed_out, error_msg, created from net._http_response order by created desc limit 5;
   ```

   `cron.job_run_details` only says the request was queued, because `pg_net` is asynchronous. The
   second query says what the app answered: expect `200`. `403` means the secrets differ, `404`
   means the app has no `TICK_SECRET`, and `500` means part of the tick failed (see the app log).
4. `pg_net` keeps responses for about 6 hours.

To stop it: `select cron.unschedule('bountyboard-tick');`
To rotate the secret, update all three places, in this order:

1. `TICK_SECRET` on the web service.
2. The Vault copy, in the SQL editor. `update_secret` takes the secret's id, not its name:

   ```sql
   select vault.update_secret(
       (select id from vault.secrets where name = 'bountyboard_tick_secret'),
       '<new value>'
   );
   ```

3. The GitHub repository secret `TICK_SECRET`, used by the backup workflow.

Ticks answer `403` between the first step and the others; the next one catches up.

## How often it really runs

Each authenticated call is recorded, best effort (`TickRun`, read-only in the admin, kept for 30
days): a call whose process dies, or whose row cannot be written, shows up only as a longer gap. The
row carries the caller's `X-Tick-Source`: the two schedulers send `pg_cron` and `github-actions`, and a
missing or malformed value is stored as `unknown`. A row lists a task under `errors` only when the
whole task failed; single emails that failed appear in its counts, and single bounties that could not
be expired only in the app log. To summarise the gaps
and durations of the last days into `docs/report/data/ops/tick_cadence.json`, run this on your own
machine with `DATABASE_URL` set to the deployed database. It only reads from the database.

```bash
python manage.py tick_cadence --days 3
```

## Limits and things to verify

- The SQL was run against the deployed project on 30 Nov 2026, and the first `pg_cron` calls were
  answered with `200` and recorded as `TickRun` rows. Over the 72 hours to 5 Dec 2026 there
  were 432 `pg_cron` runs, none with errors, at most 600.5 s apart
  (`docs/report/data/ops/tick_cadence.json`). One window says nothing about the longer term.
- Free projects pause after a week of inactivity, and Supabase does not define "inactivity" or say
  whether a `pg_cron` job counts. The tick makes the app query the database from outside, which is
  the safer assumption, but check the dashboard in week two.
- Any role that can log in to the database can read the secret while a request is queued. Here that
  is the app's own role and the dashboard.
- `pg_net` is documented as beta.
- `cron.unschedule` comes from `pg_cron` itself; the Supabase pages read did not mention it.

Sources: Supabase docs for [pg_net](https://supabase.com/docs/guides/database/extensions/pg_net),
[Cron](https://supabase.com/docs/guides/cron) and [Vault](https://supabase.com/docs/guides/database/vault),
[Supabase pricing](https://supabase.com/pricing), [cron-job.org FAQ](https://cron-job.org/en/faq/),
[Render free tier](https://render.com/docs/free). Read 26 Nov 2026.
