# Demo walkthrough

Open http://localhost:8080 in two browsers, or one normal and one private window. Sign in as `operator@opspilot.example` in the first and `approver@opspilot.example` in the second. The password is `opspilot-demo`.

## A. The orders API returns HTTP 500

1. In the first window press **Start scenario** under "Orders API returning HTTP 500 errors". The lab replays ten minutes in which release 2.14.0 leaks database connections, a ticket is opened in a customer's words, and the agents start. They are not told which fault is active.
2. The investigation opens. The timeline fills as steps finish. Triage picks the service and severity, then three agents work at the same time.
3. Select a mark on the timeline, for example a `query metrics` call, to see what was asked and what came back.
4. Under **Possible causes** the leaking release comes first. The database itself has evidence against it. Select an evidence number to jump to it, and from there to the result it quotes.
5. The page says that someone else has to approve the rollback, because you started the investigation.
6. In the second window open **Approvals** and press **Approve and run**.
7. Back in the first window, without reloading: the rollback runs, four health checks follow, and **Result of the fix** compares error rate, latency and connections before and after. **Read the report** opens the summary.

## B. Users cannot sign in

Start "Users are being logged out and cannot sign back in". The identity provider has changed its signing key, but the auth service keeps the old one for a week. The proposed fix shortens the cache lifetime. The knowledge agent finds the runbook on signing keys and an older incident with the same symptom and another cause.

## C. The catalogue is slow

Start "Catalogue pages are very slow". Traffic has tripled while autoscaling is off. The proposed fix adds replicas. Turning autoscaling on again is left as a manual step.

This page describes the built-in rule engine, which always answers the same way. A real model may word things differently or choose another valid fix. In the recorded video, Gemini turns autoscaling back on.

## D. A tester reports a bug

1. Sign in as `tester@opspilot.example`, open **Bug tickets**, press **Report a bug** and fill in "No discount on an order of exactly 100.00".
2. The existing tests run first, then a test written from the ticket. It fails, and **Cause** marks the line `amount > BULK_DISCOUNT_FROM`.
3. **Before and after** shows the new test failing and then passing, and the ten existing tests passing both times. Every number has a link to the container run it comes from.
4. As `approver@opspilot.example`, read the change under **Approvals** and approve it. The sample project has no repository, so the fix ends as a patch file.

The other examples: a crash, a wrong report that ends as "not reproduced", and a mistake that the built-in rule engine reproduces but cannot fix. Gemini fixes that one.

The rule engine needs the `>>>` lines in the examples. A language model also reads tickets in plain words.

## Other things to show

- **Reject** a fix with a comment. Nothing changes, and the incident is escalated.
- Restart the API while a run waits: `docker compose restart api`. The approval still works afterwards.
- Sign in as `viewer@opspilot.example`. The buttons are gone, and the API refuses the same calls.
- Open the **Audit log** and filter by `approval`.
- Upload a runbook to the **Knowledge base** and search for it.

**Reset the lab** on the overview makes all services healthy again. Starting a scenario also resets the lab, so finish one before starting the next.

From a terminal: `python3 scripts/demo.py --url http://localhost:8080` runs all three and prints each step.

To record the video again: `node scripts/record_demo.mjs`. It drives a real browser through the steps above and needs ffmpeg.
