# Launch runbook

The steps that need a person: accounts, secrets, a domain, and anything that touches the deployed
instance or its database. Each says what to do and how to tell it worked. Commands are for zsh on the
operator's machine, run from the repository with the virtualenv active:

```bash
cd ~/bountyboard && git switch main && git pull && source .venv/bin/activate
```

Never paste a password, key or connection string into a chat, an issue or a commit. Files written under
`docs/report/data/` hold timings and verdicts, not secrets; commit them through a pull request.

Production is served at `https://bountys.in` and at its `onrender.com` address. Where a step says
`<host>`, use `bountys.in` unless the step names the other address. Status on 9 Dec 2026:

- Steps 1 to 8 are done; step 6's login limit is waived for the report and still open for the pilot. For step 4, the live site's own verification message arrived; Brevo's
  tracking is now stated on the privacy page.
- Step 5 was measured on both addresses (5 and 6 Dec). On 9 Dec the operator confirmed that Render
  shows `TRUSTED_PROXY_COUNT=3` and that `LOG_PROXY_CHAIN` is gone.

## 1. Production database version (done)

PostgreSQL 17. CI and `compose.yaml` use it.

*Confirm:* `select version();` in the Supabase SQL editor starts with `PostgreSQL 17`.

## 2. Deploy (done)

Render Blueprint from `render.yaml`, with every `sync: false` value set. **Supabase's Data API must stay
off:** the application does not use it, and it can expose the tables.

*Confirm:* `curl -si https://<host>/healthz` returns `200`; the response of `https://<host>/` has a
`strict-transport-security` header.

## 3. Scheduler (done)

[tick-scheduler.sql](tick-scheduler.sql) run in Supabase; repository secrets `TICK_URL` and `TICK_SECRET`.

*Confirm*, in the Supabase SQL editor: `status_code` is `200`, and a `pg_cron` row exists.

```sql
select status_code, created from net._http_response order by created desc limit 3;
select source, count(*), max(started_at) from bounties_tickrun group by source;
```

## 4. Domain and email (done)

1. Buy the domain. Then follow [email-deliverability.md](email-deliverability.md): authenticate it in
   Brevo, set `EMAIL_URL` and `DEFAULT_FROM_EMAIL` on Render, run mail-tester, send the test messages,
   record where they landed.

Done on 6 Dec 2026: `bountys.in` bought and pointed at Render, both hosts serving over HTTPS; Render's
`ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` and `SITE_URL` updated; the domain authenticated in Brevo;
`EMAIL_URL` and `DEFAULT_FROM_EMAIL` set. Done on 8 Dec: the mail tests; Gmail, Outlook and `lpu.co.in`
all delivered to the inbox. The records are listed in
[email-deliverability.md](email-deliverability.md#as-set-up).

*Confirm:* Brevo shows the domain authenticated; `docs/report/data/ops/email.json` has sends with
`"sent": true` and a placement for Gmail, Outlook and `lpu.co.in`. The test command sends from your
machine, so also sign up on the live site and receive its verification message: that is what shows
Render's `EMAIL_URL` and `DEFAULT_FROM_EMAIL` work. First check that `EMAIL_URL`
is set on Render (unset, the link is printed into its logs), and use a throwaway test account.

## 5. Proxy chain (done)

1. On Render, add the environment variable `LOG_PROXY_CHAIN=1` and wait for the redeploy.
2. From your machine: `curl -s https://<host>/healthz`
3. In the Render logs, search for `proxy chain`. Find the line from your own request (the platform's
   health checks appear too).
4. Replace your own public IP address with `<client>`, then send the line.
5. **Delete `LOG_PROXY_CHAIN`.**

*Confirm:* one line with `remote_addr=` and `x_forwarded_for=`. It decides `TRUSTED_PROXY_COUNT`, which
then goes into `render.yaml` with a test of the observed shape.

After that is deployed, check that Render's environment shows `TRUSTED_PROXY_COUNT` with the value in
`render.yaml`. Do this step again once the custom domain from step 4 serves the site: count the
entries from your own address to the right end, inclusive: that number is the count. Entries left of
your address are client-supplied and must not be counted.

## 6. Measure the instance (done)

Measured on 9 Dec 2026, India time (`docs/report/data/instance/2026-12-08.json`, dated in UTC). The login
POST had a p50 of 4.3 s, over the 1 s limit below. The login was by email, which hashes the password
twice. **Waived for the report by the operator (9 Dec):** the limit is not met and nothing was changed. It is to
be dealt with before the pilot opens.

Do the cold measurement **after step 8**: it needs the scheduler paused.

1. On the site, sign up a measurement account (an email you read). Do this **after step 4**: without
   `EMAIL_URL` the confirmation link, which is enough to finish the signup with the password, is printed
   into the Render logs, where anyone with access to them can read it. With the account, post one bounty
   with a far deadline, so there is a detail page.
2. On Render, add `SERVER_TIMING=1`.
3. Warm:

   ```bash
   export MEASURE_USERNAME=<account>
   read -rs "MEASURE_PASSWORD?Password: " && export MEASURE_PASSWORD
   make measure URL=https://<host> LOCATION="<city>, India" NETWORK=broadband
   ```

4. Cold. Pause both schedulers:

   ```sql
   select cron.alter_job((select jobid from cron.job where jobname = 'bountyboard-tick'), active := false);
   ```
   ```bash
   gh workflow disable tick.yml
   ```

   **From here on, step 5 below is owed whatever happens**: if you stop, or the measurement fails, still
   resume both schedulers and delete `SERVER_TIMING`. Until you do, nothing expires and no email is
   retried.

   Wait at least 20 minutes without visiting the site, then:

   ```bash
   make measure URL=https://<host> LOCATION="<city>, India" NETWORK=broadband COLD=1
   ```

5. **Resume both** (always), and delete `SERVER_TIMING` on Render:

   ```sql
   select cron.alter_job((select jobid from cron.job where jobname = 'bountyboard-tick'), active := true);
   ```
   ```bash
   gh workflow enable tick.yml
   unset MEASURE_PASSWORD
   ```

*Confirm:* `docs/report/data/instance/<date>.json` has `warm` and `cold`, with `"was_cold": true`; a new
`pg_cron` row appears within 10 minutes of resuming. If the login p50 is over 1 s, stop and ask: changing
the password hasher is a decision to take, not a fix to apply.

## 7. Backups and the restore drill (done)

1. Follow [backups.md](backups.md): private repository, token, `age` key pair (keep the private key
   offline), the read-only role, four secrets.
2. `gh workflow run backup.yml`, then `gh run watch`.
3. Drill, with a throwaway PostgreSQL 17 of its own (production is 17):

   ```bash
   brew install postgresql@17 age
   PG17=$(brew --prefix postgresql@17)/bin
   work=$(mktemp -d)   # the cluster, its log and the download go in here, and only this is removed
   $PG17/initdb -D $work/cluster && $PG17/pg_ctl -D $work/cluster -o "-p 5434" -l $work/server.log start
   gh release download --repo <owner>/<backup-repo> --pattern '*.age' --dir $work/dump
   PG_BIN=$PG17 RESTORE_SERVER_URL=postgres://localhost:5434/postgres \
       scripts/restore_drill.sh $work/dump/*.age <path-to-private-key>
   $PG17/pg_ctl -D $work/cluster stop
   rm -r "$work"
   ```

   The last line removes the throwaway cluster and the downloaded copy of production data.

*Confirm:* a release in the private repository; the drill prints `restore drill: ok` and writes
`docs/report/data/ops/restore_drill.json`.

## 8. Scheduler cadence (done)

After `pg_cron` has run for at least 72 hours (it started on 30 Nov 2026, Indian time, so from the
morning of 3 Dec). This reads the production database and writes only a local file.

```bash
read -rs "DATABASE_URL?Session-pooler string: " && export DATABASE_URL
python manage.py tick_cadence --days 3 --settings=config.settings.dev
unset DATABASE_URL
```

*Confirm:* `docs/report/data/ops/tick_cadence.json` has a `pg_cron` entry with a count of runs close to
six an hour.

## 9. Demo instance

**Decided 9 Dec 2026: no hosted demo.** The application is shown running locally with demo data
(`python manage.py seed_demo` on a development database), with the screenshots in
`docs/screenshots/demo/` (retaken 10 Dec in the new design with `scripts/capture_screenshots.py`). A recorded walkthrough is optional: no evidence row needs one.

Why: a second free Render service would share the monthly instance hours with the live site, which uses
nearly all of them when kept awake, and demo accounts do not belong in the production database. A demo
on another host can be reconsidered if someone needs a link to click.

## After any step that writes a data file

```bash
python scripts/report_numbers.py     # numbers.md picks the new file up
python scripts/report_evidence.py    # EVIDENCE.md marks the row ready
git switch -c report-ops-<step> && git add docs/report && git commit -m "docs(report): <step> results"
git push -u origin HEAD && gh pr create --fill
```
