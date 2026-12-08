# Email delivery

Students sign up with personal addresses, so verification mail has to reach ordinary inboxes. This is
how to set up the sending domain with Brevo and check where messages land. Results are recorded in
`docs/report/data/ops/email.json` by `manage.py send_test_email`; nothing in it is typed into a file by
hand.

## Domain records

In Brevo, add and authenticate your domain. Brevo then lists the exact DNS records: add them at your
registrar, copying each name and value as shown (they change, so they are not repeated here). What
they do:

| Record | What it tells a receiving server |
|---|---|
| Brevo's verification record (TXT) | you control the domain |
| DKIM | how to check the signature Brevo puts on each message |
| SPF (TXT, if Brevo asks for it) | which servers may send for the domain. A domain has one SPF record: add to it, do not add a second |
| DMARC (TXT at `_dmarc.<domain>`) | what to do with mail that fails the checks, and where to send reports |

Start DMARC at `v=DMARC1; p=none; rua=mailto:<an address you read>`, which only observes and asks
receivers to send reports there (Brevo may suggest its own reporting address). Tighten the policy only
after the reports look clean.

DNS changes can take up to two days. Wait until Brevo shows the domain as authenticated.

## As set up

On 6 Dec 2026, at the registrar (GoDaddy, which also hosts the DNS). Values that are secret or private
are not written here.

| Type | Name | Points to | Why |
|---|---|---|---|
| A | `@` | Render's load balancer | the site; replaced the registrar's parking record |
| CNAME | `www` | the `onrender.com` host | the site |
| TXT | `@` | Brevo's ownership code | proves the domain is ours to Brevo |
| CNAME | `brevo1._domainkey`, `brevo2._domainkey` | Brevo's DKIM hosts | DKIM signing |
| TXT | `_dmarc` | `v=DMARC1; p=none; rua=mailto:` an address the operator reads | observe only |

There is no SPF record: Brevo did not ask for one. DMARC passes when DKIM passes and is aligned with the
From domain, so for this domain DKIM is the check that matters. The registrar's default `_dmarc` record
(a quarantine policy reporting to the registrar) was replaced. Brevo's branded link subdomain was
skipped: the emails link straight to `SITE_URL`.

## Settings

On Render set `EMAIL_URL` (`smtp+tls://<brevo-login>:<smtp-key>@smtp-relay.brevo.com:2525`, with `@`
in the login written `%40`) and `DEFAULT_FROM_EMAIL` (`Bounty Board <no-reply@bountys.in>`). Port 2525,
because Render's free tier blocks 25, 465 and 587.

## Checks

The test messages check delivery only: their links are made up and neither confirms nor resets anything.

Run these on your own machine, with the same two values and the deployed address:

```bash
export EMAIL_URL='smtp+tls://...:...@smtp-relay.brevo.com:2525'
export DEFAULT_FROM_EMAIL='Bounty Board <no-reply@bountys.in>'
export SITE_URL='https://bountys.in'
```

1. **mail-tester.** Open <https://www.mail-tester.com>, copy the address it shows, then
   `python manage.py send_test_email --to <that address>`, reload the page for the score and record it:
   `python manage.py send_test_email --mail-tester-score <score>`.
2. **Inboxes.** `python manage.py send_test_email --to <gmail>,<outlook>,<name@lpu.co.in>`.
3. **Placement.** Look in each mailbox and record where the messages landed
   (`inbox`, `spam`, `promotions` or `missing`):

   ```bash
   python manage.py send_test_email --placement gmail.com=inbox --placement outlook.com=inbox \
       --placement lpu.co.in=inbox
   ```

Only recipients' domains are written to the file, never addresses. Brevo's own log (Transactional →
Logs) shows whether each message was delivered, deferred or bounced.

Also open one received message in Gmail (More, then "Show original") and read the line
`Authentication-Results`: it should say `dkim=pass` and `dmarc=pass` with `header.from=bountys.in`. That
single message tells you more than the score does.

Then fill in the table below and commit it (the same answers as recorded above):

| Mailbox | Where it landed (inbox, spam, promotions, missing) | Date checked |
|---|---|---|
| Gmail | inbox | 8 Dec 2026 |
| Outlook | inbox | 8 Dec 2026 |
| @lpu.co.in | inbox | 8 Dec 2026 |

`email.json` also records a batch to an `lpu.in` address. That is not the campus domain tested here
(`lpu.co.in`), and no placement was recorded for it. All of these were sent from the operator's machine,
not by the deployed service.

The same day: mail-tester gave 6.4 out of 10 (the reasons have not been reviewed), and one message read in
Gmail showed `dkim=pass` (`bountys.in`), `dmarc=pass` and `spf=pass` for Brevo's bounce domain.

**Brevo changes the message.** The application sends plain text; the message received in Gmail was HTML
only, with an open-tracking image from a Brevo host and a `List-Unsubscribe` header. The link in it still
pointed at `SITE_URL`. The only setting found in Brevo unlinks opens and clicks from contacts
("Anonymous email tracking"); it does not remove the tracking, so the privacy page says that the
provider tracks the mail. On 8 Dec the deployed site's own verification message also arrived.

## Tightening DMARC

`p=none` only observes. Move to `p=quarantine` once receivers' reports show that everything they saw
claiming to be `bountys.in` was ours and passed. Reports are aggregate XML files, one per receiver per
day, sent to the `rua` address; they only exist once mail has been sent, and a receiver sends one only
for mail it received. A free report reader is easier than the raw files (for example Postmark's free
DMARC digests; check their current terms).

**Clean means**, over at least 14 days that include real sending:

1. Every source with volume is Brevo, and DMARC passes for 100% of its messages.
2. No other source sends as `bountys.in`. A source you do not recognise is a spoofer or a forgotten
   system; find out which before tightening.
3. Failures are only forwarded mail (a student forwarding `@lpu.co.in` to Gmail), and they are a small
   share. Forwarding breaks SPF, not DKIM, so a failure here that is not forwarding is a real problem.
4. Gmail and Outlook are both in the reports. A pilot sends little, so a few messages a day is a thin
   sample: if the reports hold under about 100 messages in total, wait longer instead of tightening.

**When:** the first check is about two weeks after the first real emails, not before. **How:** raise it in
steps, `p=quarantine; pct=25`, then 100 a week apart, and only then think about `p=reject`. Watch the
Brevo logs and ask a few students whether their mail arrived. To undo, put `p=none` back; DNS changes
can take hours to reach receivers.
