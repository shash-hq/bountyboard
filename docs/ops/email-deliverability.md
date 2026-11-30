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

## Settings

On Render set `EMAIL_URL` (`smtp+tls://<brevo-login>:<smtp-key>@smtp-relay.brevo.com:2525`, with `@`
in the login written `%40`) and `DEFAULT_FROM_EMAIL` (`Bounty Board <no-reply@yourdomain>`). Port 2525,
because Render's free tier blocks 25, 465 and 587.

## Checks

The test messages check delivery only: their links are made up and neither confirms nor resets anything.

Run these on your own machine, with the same two values and the deployed address:

```bash
export EMAIL_URL='smtp+tls://...:...@smtp-relay.brevo.com:2525'
export DEFAULT_FROM_EMAIL='Bounty Board <no-reply@yourdomain>'
export SITE_URL='https://<your-host>'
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

Then fill in the table below and commit it (the same answers as recorded above):

| Mailbox | Where it landed (inbox, spam, promotions, missing) | Date checked |
|---|---|---|
| Gmail |  |  |
| Outlook |  |  |
| @lpu.co.in |  |  |
